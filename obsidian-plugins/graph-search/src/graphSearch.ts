/** Hybrid Dense + BM25 Reciprocal Rank Fusion (RRF) + 1-hop Obsidian link/tag graph expansion. */

import { rankBm25, type Bm25Document } from "./bm25";
import { cosineDense, type EmbeddingVector } from "./embeddings";
import type { IndexedChunk, IndexedFileEntry } from "./indexStore";

export interface VaultGraphSnapshot {
  /** filePath -> list of resolved outgoing linked filePaths */
  outgoingLinks: Record<string, string[]>;
  /** filePath -> list of resolved incoming backlink filePaths */
  backlinks: Record<string, string[]>;
  /** filePath -> normalized lowercase tags (e.g. "#working-memory") */
  tagsByFile: Record<string, string[]>;
}

export interface SearchOptions {
  maxDirectResults: number;
  maxGraphResults: number;
  linkExpansionWeight: number;
  tagExpansionWeight: number;
  seedCount: number;
  /** Pure Obsidian link/backlink traversal depth in Graph Mode (1..3, default 1) */
  linkNeighborDepth?: number;
  /** Standard RRF smoothing constant (default 60) */
  rrfK?: number;
  /** Weight of dense semantic channel in RRF (default 1.2) */
  denseRrfWeight?: number;
  /** Weight of Okapi BM25 lexical channel in RRF (default 1.0) */
  bm25RrfWeight?: number;
}

export interface DirectChunkHit {
  kind: "direct";
  filePath: string;
  title: string;
  heading: string;
  lineStart: number;
  snippet: string;
  /** Fused RRF score */
  score: number;
  /** 1-based rank in dense semantic channel (if dense embeddings were used) */
  denseRank?: number;
  /** 1-based rank in Okapi BM25 channel (if lexical terms matched) */
  bm25Rank?: number;
}

export interface GraphDocHit {
  kind: "graph";
  filePath: string;
  title: string;
  snippet: string;
  /** Fused RRF score across link, tag, and weak chunk signals */
  score: number;
  /** Shortest Obsidian link hop distance from a semantic seed (1, 2, 3...) */
  hop: number;
  viaLinks: string[];
  sharedTags: string[];
}

export interface GraphEdge {
  from: string;
  to: string;
  kind: "link" | "tag";
  label: string;
}

export interface GraphSearchResults {
  direct: DirectChunkHit[];
  related: GraphDocHit[];
  edges: GraphEdge[];
}

/** Standard Reciprocal Rank Fusion contribution: weight / (k + rank), 1-based rank. */
export function rrfContribution(rank1Based: number, k = 60, weight = 1.0): number {
  return weight / (k + rank1Based);
}

export function runGraphSearch(
  queryText: string,
  queryVector: EmbeddingVector,
  files: Record<string, IndexedFileEntry>,
  graph: VaultGraphSnapshot,
  options: SearchOptions
): GraphSearchResults {
  const fileList = Object.values(files);
  if (fileList.length === 0) {
    return { direct: [], related: [], edges: [] };
  }

  const rrfK = options.rrfK ?? 60;
  const denseWeight = options.denseRrfWeight ?? 1.2;
  const bm25Weight = options.bm25RrfWeight ?? 1.0;

  // Flatten all chunks with parent title lookup
  const chunkLookup = new Map<string, { chunk: IndexedChunk; title: string }>();
  const bm25Corpus: Bm25Document[] = [];
  const denseRanked: Array<{ id: string; sim: number }> = [];

  for (const entry of fileList) {
    for (const chunk of entry.chunks) {
      chunkLookup.set(chunk.chunkId, { chunk, title: entry.title });

      if (chunk.vector.lexical) {
        bm25Corpus.push({
          id: chunk.chunkId,
          tf: chunk.vector.lexical.tf,
          docLen: chunk.vector.lexical.docLen,
        });
      }

      if (queryVector.dense && chunk.vector.dense) {
        const sim = cosineDense(queryVector.dense, chunk.vector.dense);
        if (sim > 0.15) {
          denseRanked.push({ id: chunk.chunkId, sim });
        }
      }
    }
  }

  // Channel 1: Dense Semantic Ranking
  denseRanked.sort((a, b) => b.sim - a.sim);
  const denseRankMap = new Map<string, number>();
  denseRanked.forEach((item, idx) => {
    denseRankMap.set(item.id, idx + 1);
  });

  // Channel 2: Okapi BM25 Lexical Ranking
  const bm25Ranked = rankBm25(queryText, bm25Corpus);
  const bm25RankMap = new Map<string, number>();
  bm25Ranked.forEach((item, idx) => {
    bm25RankMap.set(item.id, idx + 1);
  });

  // Fuse Channels 1 & 2 via Reciprocal Rank Fusion (RRF)
  const candidateChunkIds = new Set<string>([...denseRankMap.keys(), ...bm25RankMap.keys()]);
  const bestChunkPerFile = new Map<
    string,
    {
      chunk: IndexedChunk;
      title: string;
      rrfScore: number;
      denseRank?: number;
      bm25Rank?: number;
    }
  >();

  for (const cid of candidateChunkIds) {
    const meta = chunkLookup.get(cid);
    if (!meta) continue;
    const dRank = denseRankMap.get(cid);
    const bRank = bm25RankMap.get(cid);

    let rrfScore = 0;
    if (dRank !== undefined) rrfScore += rrfContribution(dRank, rrfK, denseWeight);
    if (bRank !== undefined) rrfScore += rrfContribution(bRank, rrfK, bm25Weight);

    const prev = bestChunkPerFile.get(meta.chunk.filePath);
    if (!prev || rrfScore > prev.rrfScore) {
      bestChunkPerFile.set(meta.chunk.filePath, {
        chunk: meta.chunk,
        title: meta.title,
        rrfScore,
        denseRank: dRank,
        bm25Rank: bRank,
      });
    }
  }

  const allFileHits = Array.from(bestChunkPerFile.values()).sort(
    (a, b) => b.rrfScore - a.rrfScore
  );
  const fileDirectRankMap = new Map<string, number>();
  allFileHits.forEach((item, idx) => {
    fileDirectRankMap.set(item.chunk.filePath, idx + 1);
  });

  const topDirect = allFileHits.slice(0, options.maxDirectResults);
  const direct: DirectChunkHit[] = topDirect.map((hit) => ({
    kind: "direct",
    filePath: hit.chunk.filePath,
    title: hit.title,
    heading: hit.chunk.heading,
    lineStart: hit.chunk.lineStart,
    snippet: hit.chunk.snippet,
    score: Math.round(hit.rrfScore * 10000) / 10000,
    denseRank: hit.denseRank,
    bm25Rank: hit.bm25Rank,
  }));

  if (direct.length === 0 || options.maxGraphResults <= 0) {
    return { direct, related: [], edges: [] };
  }

  // ---------------------------------------------------------------------------
  // Stage B: Multi-Hop Obsidian Link BFS (depth 1..3) + 1-Hop Rare-Tag Expansion
  // ---------------------------------------------------------------------------
  const directPaths = new Set(direct.map((d) => d.filePath));
  const seeds = direct.slice(0, Math.max(1, options.seedCount));
  const maxDepth = Math.max(1, Math.min(3, options.linkNeighborDepth ?? 1));

  const titleForPath = (fp: string): string => {
    if (files[fp]?.title) return files[fp].title;
    const base = fp.split("/").pop() || fp;
    return base.replace(/\.md$/i, "");
  };

  const totalDocs = Math.max(1, fileList.length);
  const tagDocFreq = new Map<string, number>();
  const tagToFiles = new Map<string, string[]>();

  for (const [fp, tags] of Object.entries(graph.tagsByFile)) {
    const uniqueTags = new Set(tags.map((t) => t.toLowerCase()));
    for (const tag of uniqueTags) {
      tagDocFreq.set(tag, (tagDocFreq.get(tag) || 0) + 1);
      const list = tagToFiles.get(tag);
      if (list) list.push(fp);
      else tagToFiles.set(tag, [fp]);
    }
  }

  const linkSignal = new Map<string, { raw: number; hop: number; viaLinks: Set<string> }>();
  const tagSignal = new Map<string, { raw: number; sharedTags: Set<string> }>();

  // Pure Obsidian link/backlink BFS up to `maxDepth` hops (no embedding similarity needed for hops!)
  const bestHop = new Map<string, number>();
  let frontier: Array<{ path: string; weight: number }> = [];

  for (let seedIdx = 0; seedIdx < seeds.length; seedIdx++) {
    const seed = seeds[seedIdx];
    bestHop.set(seed.filePath, 0);
    frontier.push({ path: seed.filePath, weight: 1 / (1 + seedIdx * 0.5) });
  }

  for (let depth = 1; depth <= maxDepth; depth++) {
    const nextFrontierMap = new Map<string, number>();
    const hopDecay = 1 / Math.pow(1.65, depth - 1);

    for (const { path: srcPath, weight: srcWeight } of frontier) {
      const outgoing = graph.outgoingLinks[srcPath] || [];
      const incoming = graph.backlinks[srcPath] || [];
      const adj = new Set([...outgoing, ...incoming]);
      const degPenalty = Math.sqrt(Math.max(1, adj.size));

      for (const neighborPath of adj) {
        if (directPaths.has(neighborPath)) continue;
        const prevHop = bestHop.get(neighborPath);
        if (prevHop !== undefined && prevHop < depth) continue;

        bestHop.set(neighborPath, depth);
        const contribution = (srcWeight * hopDecay) / degPenalty;

        let acc = linkSignal.get(neighborPath);
        if (!acc) {
          acc = { raw: 0, hop: depth, viaLinks: new Set() };
          linkSignal.set(neighborPath, acc);
        }
        acc.hop = Math.min(acc.hop, depth);
        acc.raw += contribution;
        acc.viaLinks.add(titleForPath(srcPath));

        nextFrontierMap.set(
          neighborPath,
          (nextFrontierMap.get(neighborPath) || 0) + contribution
        );
      }
    }

    // Cap frontier expansion so depth 2-3 stays fast and readable on large vaults
    frontier = Array.from(nextFrontierMap.entries())
      .sort((a, b) => b[1] - a[1])
      .slice(0, 12)
      .map(([p, w]) => ({ path: p, weight: w }));
    if (frontier.length === 0) break;
  }

  // 1-hop IDF-weighted rare tag peers from seeds
  for (let seedIdx = 0; seedIdx < seeds.length; seedIdx++) {
    const seed = seeds[seedIdx];
    const seedWeight = 1 / (1 + seedIdx * 0.5);
    const seedTags = graph.tagsByFile[seed.filePath] || [];
    for (const rawTag of seedTags) {
      const tag = rawTag.toLowerCase();
      const df = tagDocFreq.get(tag) || 1;
      if (df / totalDocs > 0.4 && totalDocs >= 5) continue;
      const idf = Math.log(1 + totalDocs / (1 + df));
      for (const peerPath of tagToFiles.get(tag) || []) {
        if (peerPath === seed.filePath || directPaths.has(peerPath) || !files[peerPath]) continue;
        let acc = tagSignal.get(peerPath);
        if (!acc) {
          acc = { raw: 0, sharedTags: new Set() };
          tagSignal.set(peerPath, acc);
        }
        acc.raw += seedWeight * idf;
        acc.sharedTags.add(tag);
      }
    }
  }

  // Convert link & tag signals into ranks and fuse with RRF
  const linkRankMap = new Map<string, number>();
  Array.from(linkSignal.entries())
    .sort((a, b) => a[1].hop - b[1].hop || b[1].raw - a[1].raw)
    .forEach(([fp], idx) => linkRankMap.set(fp, idx + 1));

  const tagRankMap = new Map<string, number>();
  Array.from(tagSignal.entries())
    .sort((a, b) => b[1].raw - a[1].raw)
    .forEach(([fp], idx) => tagRankMap.set(fp, idx + 1));

  const graphCandidatePaths = new Set<string>([...linkRankMap.keys(), ...tagRankMap.keys()]);
  const maxRelated = Math.min(30, options.maxGraphResults * maxDepth);

  const related: GraphDocHit[] = Array.from(graphCandidatePaths)
    .map((fp) => {
      const entry = files[fp];
      let rrfScore = 0;
      const lRank = linkRankMap.get(fp);
      const tRank = tagRankMap.get(fp);
      const dRank = fileDirectRankMap.get(fp);
      const hop = linkSignal.get(fp)?.hop ?? 1;

      if (lRank !== undefined) {
        rrfScore += rrfContribution(lRank, rrfK, options.linkExpansionWeight / Math.sqrt(hop));
      }
      if (tRank !== undefined) {
        rrfScore += rrfContribution(tRank, rrfK, options.tagExpansionWeight);
      }
      if (dRank !== undefined && hop === 1) {
        rrfScore += rrfContribution(dRank, rrfK, 0.35);
      }

      const preview =
        bestChunkPerFile.get(fp)?.chunk.snippet || entry?.chunks[0]?.snippet || "";
      return {
        kind: "graph" as const,
        filePath: fp,
        title: titleForPath(fp),
        snippet: preview,
        score: Math.round(rrfScore * 10000) / 10000,
        hop,
        viaLinks: Array.from(linkSignal.get(fp)?.viaLinks || []),
        sharedTags: Array.from(tagSignal.get(fp)?.sharedTags || []),
      };
    })
    .filter((hit) => hit.score > 0)
    .sort((a, b) => a.hop - b.hop || b.score - a.score)
    .slice(0, maxRelated);

  // Collect deduplicated edges among all returned nodes (direct + related) for Graph Mode
  const visiblePaths = new Set<string>([
    ...direct.map((d) => d.filePath),
    ...related.map((r) => r.filePath),
  ]);
  const edges: GraphEdge[] = [];
  const seenEdges = new Set<string>();

  for (const srcPath of visiblePaths) {
    for (const dstPath of graph.outgoingLinks[srcPath] || []) {
      if (!visiblePaths.has(dstPath) || srcPath === dstPath) continue;
      const key = `link:${srcPath}->${dstPath}`;
      if (!seenEdges.has(key)) {
        seenEdges.add(key);
        edges.push({ from: srcPath, to: dstPath, kind: "link", label: "link" });
      }
    }
  }

  // Add rare shared-tag edges between returned nodes when no direct link exists
  const pathList = Array.from(visiblePaths);
  for (let i = 0; i < pathList.length; i++) {
    const a = pathList[i];
    const tagsA = new Set((graph.tagsByFile[a] || []).map((t) => t.toLowerCase()));
    if (tagsA.size === 0) continue;
    for (let j = i + 1; j < pathList.length; j++) {
      const b = pathList[j];
      if (seenEdges.has(`link:${a}->${b}`) || seenEdges.has(`link:${b}->${a}`)) continue;
      const shared: string[] = [];
      for (const rawT of graph.tagsByFile[b] || []) {
        const t = rawT.toLowerCase();
        if (!tagsA.has(t)) continue;
        const df = tagDocFreq.get(t) || 1;
        if (df / totalDocs > 0.4 && totalDocs >= 5) continue;
        shared.push(t);
      }
      if (shared.length > 0) {
        edges.push({
          from: a,
          to: b,
          kind: "tag",
          label: shared.slice(0, 2).join(" "),
        });
      }
    }
  }

  return { direct, related, edges };
}
