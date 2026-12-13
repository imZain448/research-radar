import assert from "node:assert/strict";
import test from "node:test";
import esbuild from "esbuild";
import path from "node:path";
import { fileURLToPath } from "node:url";

const __dirname = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(__dirname, "..");

async function loadTsModule(relPath) {
  const result = await esbuild.build({
    entryPoints: [path.join(root, relPath)],
    bundle: true,
    write: false,
    format: "esm",
    platform: "node",
    external: ["obsidian"],
  });
  const code = result.outputFiles[0].text;
  const dataUrl = `data:text/javascript;base64,${Buffer.from(code).toString("base64")}`;
  return import(dataUrl);
}

test("chunkMarkdown strips frontmatter and preserves headings and line numbers", async () => {
  const { chunkMarkdown } = await loadTsModule("src/chunker.ts");
  const md = [
    "---",
    "title: Test Note",
    "---",
    "",
    "# Working Memory",
    "Working memory has limited capacity during complex problem solving.",
    "",
    "## Scaffolding",
    "Worked examples reduce extraneous cognitive load for novice learners.",
  ].join("\n");

  const chunks = chunkMarkdown("Notes/Working Memory.md", md, 500);
  assert.equal(chunks.length, 2);
  assert.equal(chunks[0].heading, "Working Memory");
  assert.equal(chunks[0].lineStart, 4);
  assert.equal(chunks[1].heading, "Scaffolding");
  assert.equal(chunks[1].lineStart, 7);
});

test("Hybrid RRF promotes chunks strong in BOTH dense semantic and BM25 over single-channel hits", async () => {
  const { buildLexicalStats } = await loadTsModule("src/bm25.ts");
  const { runGraphSearch } = await loadTsModule("src/graphSearch.ts");

  const files = {
    "Notes/DenseOnly.md": {
      filePath: "Notes/DenseOnly.md",
      title: "DenseOnly",
      contentHash: "1",
      mtime: 1,
      chunks: [
        {
          chunkId: "dense-only",
          filePath: "Notes/DenseOnly.md",
          heading: "Concept",
          lineStart: 1,
          snippet: "High conceptual overlap without matching keywords.",
          vector: {
            dense: [1.0, 0.0, 0.0],
            lexical: buildLexicalStats("neural plasticity synaptic consolidation replay"),
          },
        },
      ],
    },
    "Notes/HybridWinner.md": {
      filePath: "Notes/HybridWinner.md",
      title: "HybridWinner",
      contentHash: "2",
      mtime: 1,
      chunks: [
        {
          chunkId: "hybrid-win",
          filePath: "Notes/HybridWinner.md",
          heading: "Bottlenecks",
          lineStart: 3,
          snippet: "Working memory bottlenecks during complex cognitive load tasks.",
          vector: {
            // Slightly lower dense sim (#2) than DenseOnly (#1), but #1 in BM25!
            dense: [0.95, 0.31, 0.0],
            lexical: buildLexicalStats("working memory bottlenecks cognitive load tasks"),
          },
        },
      ],
    },
    "Notes/LinkedNeighbor.md": {
      filePath: "Notes/LinkedNeighbor.md",
      title: "LinkedNeighbor",
      contentHash: "3",
      mtime: 1,
      chunks: [
        {
          chunkId: "neighbor",
          filePath: "Notes/LinkedNeighbor.md",
          heading: "Model",
          lineStart: 2,
          snippet: "Variational free energy minimization.",
          vector: {
            dense: [0.0, 1.0, 0.0],
            lexical: buildLexicalStats("variational free energy minimization"),
          },
        },
      ],
    },
    "Notes/TagPeer.md": {
      filePath: "Notes/TagPeer.md",
      title: "TagPeer",
      contentHash: "4",
      mtime: 1,
      chunks: [
        {
          chunkId: "tag-peer",
          filePath: "Notes/TagPeer.md",
          heading: "Instruction",
          lineStart: 1,
          snippet: "Worked examples help build mental schemas.",
          vector: {
            dense: [0.0, 0.0, 1.0],
            lexical: buildLexicalStats("worked examples build mental schemas"),
          },
        },
      ],
    },
  };

  const graph = {
    outgoingLinks: {
      "Notes/HybridWinner.md": ["Notes/LinkedNeighbor.md"],
    },
    backlinks: {
      "Notes/LinkedNeighbor.md": ["Notes/HybridWinner.md"],
    },
    tagsByFile: {
      "Notes/HybridWinner.md": ["#scaffolding"],
      "Notes/TagPeer.md": ["#scaffolding"],
    },
  };

  const queryText = "working memory bottlenecks";
  const queryVec = {
    dense: [1.0, 0.0, 0.0],
    lexical: buildLexicalStats(queryText),
  };

  const res = runGraphSearch(queryText, queryVec, files, graph, {
    maxDirectResults: 2,
    maxGraphResults: 5,
    linkExpansionWeight: 0.7,
    tagExpansionWeight: 0.5,
    seedCount: 1,
    rrfK: 60,
  });

  // HybridWinner (#2 dense + #1 BM25) MUST outrank DenseOnly (#1 dense only) via RRF!
  assert.equal(res.direct.length, 2);
  assert.equal(res.direct[0].title, "HybridWinner");
  assert.equal(res.direct[0].denseRank, 2);
  assert.equal(res.direct[0].bm25Rank, 1);
  assert.equal(res.direct[1].title, "DenseOnly");
  assert.equal(res.direct[1].denseRank, 1);
  assert.equal(res.direct[1].bm25Rank, undefined);

  // Graph expansion surfaces both the linked neighbor and the rare-tag peer + edges for Graph Mode
  const relatedMap = new Map(res.related.map((r) => [r.title, r]));
  assert.ok(relatedMap.has("LinkedNeighbor"));
  assert.deepEqual(relatedMap.get("LinkedNeighbor").viaLinks, ["HybridWinner"]);
  assert.ok(relatedMap.has("TagPeer"));
  assert.deepEqual(relatedMap.get("TagPeer").sharedTags, ["#scaffolding"]);
  assert.ok(
    res.edges.some(
      (e) =>
        e.kind === "link" &&
        e.from === "Notes/HybridWinner.md" &&
        e.to === "Notes/LinkedNeighbor.md"
    )
  );
  assert.ok(
    res.edges.some((e) => e.kind === "tag" && e.label.includes("#scaffolding"))
  );
});

test("resolveIndexPath accepts both directories and explicit .json file paths", async () => {
  const { resolveIndexPath } = await loadTsModule("src/indexStore.ts");
  const fs = await import("node:fs");
  const os = await import("node:os");

  const tmpDir = fs.mkdtempSync(path.join(os.tmpdir(), "gs-idx-"));
  try {
    assert.equal(
      resolveIndexPath(tmpDir, "zain-research"),
      path.join(tmpDir, "graph-search-zain-research.json")
    );
    assert.equal(
      resolveIndexPath(path.join(tmpDir, "custom.json"), "zain-research"),
      path.join(tmpDir, "custom.json")
    );
  } finally {
    fs.rmSync(tmpDir, { recursive: true, force: true });
  }
});

test("linkNeighborDepth expands pure Obsidian link hops (1 -> 2 -> 3) without needing embedding similarity", async () => {
  const { buildLexicalStats } = await loadTsModule("src/bm25.ts");
  const { runGraphSearch } = await loadTsModule("src/graphSearch.ts");

  const files = {
    "Notes/Seed.md": {
      filePath: "Notes/Seed.md",
      title: "Seed",
      contentHash: "1",
      mtime: 1,
      chunks: [
        {
          chunkId: "c1",
          filePath: "Notes/Seed.md",
          heading: "Core",
          lineStart: 1,
          snippet: "Working memory bottlenecks in transformers.",
          vector: {
            dense: [1, 0, 0],
            lexical: buildLexicalStats("working memory bottlenecks transformers"),
          },
        },
      ],
    },
  };

  // Chain of Obsidian links: Seed -> Hop1 -> Hop2 -> Hop3 (none of Hop1..3 are even in the embedding index!)
  const graph = {
    outgoingLinks: {
      "Notes/Seed.md": ["Notes/Hop1.md"],
      "Notes/Hop1.md": ["Notes/Hop2.md"],
      "Notes/Hop2.md": ["Notes/Hop3.md"],
    },
    backlinks: {
      "Notes/Hop1.md": ["Notes/Seed.md"],
      "Notes/Hop2.md": ["Notes/Hop1.md"],
      "Notes/Hop3.md": ["Notes/Hop2.md"],
    },
    tagsByFile: {},
  };

  const queryVec = { dense: [1, 0, 0], lexical: buildLexicalStats("working memory") };

  const d1 = runGraphSearch("working memory", queryVec, files, graph, {
    maxDirectResults: 1,
    maxGraphResults: 5,
    linkNeighborDepth: 1,
    linkExpansionWeight: 0.7,
    tagExpansionWeight: 0.4,
    seedCount: 1,
  });
  assert.deepEqual(
    d1.related.map((r) => [r.title, r.hop]),
    [["Hop1", 1]]
  );

  const d3 = runGraphSearch("working memory", queryVec, files, graph, {
    maxDirectResults: 1,
    maxGraphResults: 5,
    linkNeighborDepth: 3,
    linkExpansionWeight: 0.7,
    tagExpansionWeight: 0.4,
    seedCount: 1,
  });
  assert.deepEqual(
    d3.related.map((r) => [r.title, r.hop]),
    [
      ["Hop1", 1],
      ["Hop2", 2],
      ["Hop3", 3],
    ]
  );
  assert.ok(d3.edges.some((e) => e.from === "Notes/Hop1.md" && e.to === "Notes/Hop2.md"));
  assert.ok(d3.edges.some((e) => e.from === "Notes/Hop2.md" && e.to === "Notes/Hop3.md"));
});
