/** Full-tab Graph Search view supporting both List Mode and Graph Mode with highlighted preview. */

import {
  ItemView,
  MarkdownRenderer,
  MarkdownView,
  TFile,
  WorkspaceLeaf,
} from "obsidian";
import { tokenizeForBm25 } from "./bm25";
import type { EmbeddingVector } from "./embeddings";
import { SearchGraphCanvas, type GraphHit } from "./graphCanvas";
import type { GraphSearchResults } from "./graphSearch";
import type GraphSearchPlugin from "./main";

export const VIEW_TYPE_GRAPH_SEARCH = "graph-search-tab-view";
export type TabViewMode = "list" | "graph";

function escapeRegExp(str: string): string {
  return str.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** Highlight query terms and matched chunk phrases directly inside rendered preview DOM. */
function highlightPreviewDom(
  root: HTMLElement,
  queryTerms: string[],
  matchedHeading: string,
  snippet: string
): HTMLElement | null {
  let firstAnchor: HTMLElement | null = null;

  // 1. Highlight matching heading element if present (works even on pure semantic matches!)
  if (matchedHeading) {
    const targetLower = matchedHeading.trim().toLowerCase();
    const headings = root.querySelectorAll("h1, h2, h3, h4, h5, h6");
    for (const h of Array.from(headings)) {
      if ((h.textContent || "").trim().toLowerCase() === targetLower) {
        h.addClass("graph-search-matched-heading");
        if (!firstAnchor) firstAnchor = h as HTMLElement;
        break;
      }
    }
  }

  // 2. Build regex from query terms + longest distinctive phrases from the matched snippet
  const terms = new Set<string>(queryTerms.filter((t) => t.length >= 3));
  if (snippet) {
    const snippetTokens = tokenizeForBm25(snippet).filter((t) => t.length >= 5);
    for (const tok of snippetTokens.slice(0, 6)) {
      terms.add(tok);
    }
  }

  if (terms.size === 0) return firstAnchor;

  const pattern = Array.from(terms)
    .sort((a, b) => b.length - a.length)
    .map(escapeRegExp)
    .join("|");
  const regex = new RegExp(`(${pattern})`, "gi");

  const walker = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, {
    acceptNode(node) {
      const parent = node.parentElement;
      if (!parent) return NodeFilter.FILTER_REJECT;
      const tag = parent.tagName;
      if (tag === "SCRIPT" || tag === "STYLE" || tag === "MARK") {
        return NodeFilter.FILTER_REJECT;
      }
      return node.nodeValue && regex.test(node.nodeValue)
        ? NodeFilter.FILTER_ACCEPT
        : NodeFilter.FILTER_SKIP;
    },
  });

  const textNodes: Text[] = [];
  let cur: Node | null;
  while ((cur = walker.nextNode())) {
    textNodes.push(cur as Text);
  }

  for (const textNode of textNodes) {
    const raw = textNode.nodeValue || "";
    regex.lastIndex = 0;
    const parts = raw.split(regex);
    if (parts.length <= 1) continue;

    const frag = document.createDocumentFragment();
    parts.forEach((part, idx) => {
      if (!part) return;
      if (idx % 2 === 1) {
        const mark = document.createElement("mark");
        mark.className = "graph-search-hl";
        mark.textContent = part;
        if (!firstAnchor) firstAnchor = mark;
        frag.appendChild(mark);
      } else {
        frag.appendChild(document.createTextNode(part));
      }
    });
    textNode.parentNode?.replaceChild(frag, textNode);
  }

  return firstAnchor;
}

export class GraphSearchView extends ItemView {
  private plugin: GraphSearchPlugin;
  private mode: TabViewMode = "list";
  private linkDepth = 1;
  private lastQuery = "";
  private lastQueryVector: EmbeddingVector | null = null;
  private lastResults: GraphSearchResults = { direct: [], related: [], edges: [] };
  private selectedHit: GraphHit | null = null;

  private inputEl!: HTMLInputElement;
  private statusEl!: HTMLElement;
  private listModeBtn!: HTMLButtonElement;
  private graphModeBtn!: HTMLButtonElement;
  private leftPaneEl!: HTMLElement;
  private previewHeaderEl!: HTMLElement;
  private previewBodyEl!: HTMLElement;
  private graphCanvas: SearchGraphCanvas | null = null;
  private listCardEls = new Map<string, HTMLElement>();

  constructor(leaf: WorkspaceLeaf, plugin: GraphSearchPlugin) {
    super(leaf);
    this.plugin = plugin;
  }

  getViewType(): string {
    return VIEW_TYPE_GRAPH_SEARCH;
  }

  getDisplayText(): string {
    return this.mode === "graph" ? "Graph Search (Graph)" : "Graph Search";
  }

  getIcon(): string {
    return this.mode === "graph" ? "git-fork" : "search";
  }

  setMode(mode: TabViewMode): void {
    this.mode = mode;
    if (this.listModeBtn && this.graphModeBtn) {
      this.listModeBtn.toggleClass("is-active", mode === "list");
      this.graphModeBtn.toggleClass("is-active", mode === "graph");
    }
    if (this.leftPaneEl) {
      this.leftPaneEl.toggleClass("is-graph-mode", mode === "graph");
      this.renderLeftPane();
    }
  }

  focusSearchInput(): void {
    window.setTimeout(() => this.inputEl?.focus(), 20);
  }

  async onOpen(): Promise<void> {
    this.linkDepth = this.plugin.settings.linkNeighborDepth || 1;
    const root = this.containerEl.children[1] as HTMLElement;
    root.empty();
    root.addClass("graph-search-tab-root");

    // Top bar: Search input + segmented List | Graph toggle
    const topBar = root.createDiv({ cls: "graph-search-tab-topbar" });
    this.inputEl = topBar.createEl("input", {
      type: "text",
      cls: "graph-search-input",
      placeholder: "Describe the idea you're looking for... (Enter to search)",
    });

    const searchBtn = topBar.createEl("button", {
      cls: "mod-cta",
      text: "Search",
    });
    searchBtn.addEventListener("click", () => void this.executeSearch());

    const modeSwitch = topBar.createDiv({ cls: "graph-search-mode-switch" });
    this.listModeBtn = modeSwitch.createEl("button", {
      cls: `graph-search-mode-btn${this.mode === "list" ? " is-active" : ""}`,
      text: "☰ List",
    });
    this.graphModeBtn = modeSwitch.createEl("button", {
      cls: `graph-search-mode-btn${this.mode === "graph" ? " is-active" : ""}`,
      text: "🕸 Graph",
    });
    this.listModeBtn.addEventListener("click", () => this.setMode("list"));
    this.graphModeBtn.addEventListener("click", () => this.setMode("graph"));

    this.statusEl = root.createDiv({ cls: "graph-search-tab-status" });
    const count = this.plugin.indexedFileCount();
    this.statusEl.setText(
      count > 0
        ? `Indexed ${count} notes · Hybrid RRF (Semantic + BM25 + Obsidian Graph)`
        : "Index is empty — run a search to auto-index your vault."
    );

    // Split workspace: Left (List or Interactive Graph) | Right (Highlighted Preview + Open in Editor)
    const split = root.createDiv({ cls: "graph-search-tab-split" });
    this.leftPaneEl = split.createDiv({
      cls: `graph-search-tab-left${this.mode === "graph" ? " is-graph-mode" : ""}`,
    });

    const rightPane = split.createDiv({ cls: "graph-search-tab-right" });
    this.previewHeaderEl = rightPane.createDiv({ cls: "graph-search-preview-header" });
    this.previewBodyEl = rightPane.createDiv({
      cls: "graph-search-preview-body markdown-preview-view",
    });

    this.inputEl.addEventListener("keydown", (evt: KeyboardEvent) => {
      if (evt.key === "Enter") {
        evt.preventDefault();
        void this.executeSearch();
      }
    });

    this.renderLeftPane();
    this.renderEmptyPreview();
    this.focusSearchInput();
  }

  async onClose(): Promise<void> {
    this.graphCanvas?.destroy();
    this.graphCanvas = null;
  }

  private async executeSearch(): Promise<void> {
    const query = this.inputEl.value.trim();
    if (!query) return;

    this.lastQuery = query;
    this.statusEl.setText("Searching embedding space + BM25 + Obsidian graph...");

    try {
      const { results, queryVector, usedDense, warning } = await this.plugin.searchByIdea(
        query,
        this.linkDepth
      );
      this.lastQueryVector = queryVector;
      this.lastResults = results;
      const modeLabel = usedDense
        ? `Hybrid RRF (${this.plugin.settings.model} + BM25 + Graph depth ${this.linkDepth})`
        : `BM25 + Graph RRF (offline · depth ${this.linkDepth})`;
      const total = results.direct.length + results.related.length;
      this.statusEl.setText(
        warning ? `${total} results (${modeLabel}) — ${warning}` : `${total} results · ${modeLabel}`
      );

      const firstHit: GraphHit | null = results.direct[0] || results.related[0] || null;
      this.selectedHit = firstHit;
      this.renderLeftPane();
      if (firstHit) {
        await this.renderPreview(firstHit);
      } else {
        this.renderEmptyPreview("No matching chunks or linked notes found.");
      }
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      this.statusEl.setText(`Search failed: ${msg}`);
    }
  }

  private renderLeftPane(): void {
    this.graphCanvas?.destroy();
    this.graphCanvas = null;
    this.leftPaneEl.empty();
    this.listCardEls.clear();

    if (this.mode === "graph") {
      this.graphCanvas = new SearchGraphCanvas(this.leftPaneEl, {
        onSelect: (hit) => {
          this.selectedHit = hit;
          void this.renderPreview(hit);
        },
        onOpenEditor: (hit) => void this.openHitInEditor(hit),
        onDepthChange: (newDepth) => {
          this.linkDepth = newDepth;
          if (this.lastQuery && this.lastQueryVector) {
            this.lastResults = this.plugin.reexpandWithDepth(
              this.lastQuery,
              this.lastQueryVector,
              newDepth
            );
            const total = this.lastResults.direct.length + this.lastResults.related.length;
            this.statusEl.setText(
              `${total} results · Obsidian link depth ${newDepth} (${this.lastResults.related.length} link/tag neighbors)`
            );
            this.renderLeftPane();
          }
        },
      });
      this.graphCanvas.render(
        this.lastQuery,
        this.lastResults,
        this.selectedHit?.filePath || null,
        this.linkDepth
      );
      return;
    }

    // List mode
    if (this.lastResults.direct.length === 0 && this.lastResults.related.length === 0) {
      this.leftPaneEl.createDiv({
        cls: "graph-search-empty",
        text: "Type a natural-language idea above and press Enter.",
      });
      return;
    }

    if (this.lastResults.direct.length > 0) {
      this.leftPaneEl.createDiv({
        cls: "graph-search-section-label",
        text: "Semantic Chunk Matches",
      });
      for (const hit of this.lastResults.direct) {
        this.appendListCard(hit);
      }
    }

    if (this.lastResults.related.length > 0) {
      this.leftPaneEl.createDiv({
        cls: "graph-search-section-label",
        text: "Connected via Links & Tags",
      });
      for (const hit of this.lastResults.related) {
        this.appendListCard(hit);
      }
    }
  }

  private appendListCard(hit: GraphHit): void {
    const isSel = this.selectedHit?.filePath === hit.filePath;
    const card = this.leftPaneEl.createDiv({
      cls: `graph-search-result${isSel ? " is-selected" : ""}`,
    });
    this.listCardEls.set(hit.filePath, card);

    const header = card.createDiv({ cls: "graph-search-result-header" });
    const titleWrap = header.createDiv();
    titleWrap.createSpan({ cls: "graph-search-title", text: hit.title });
    if (hit.kind === "direct" && hit.heading) {
      titleWrap.createSpan({ cls: "graph-search-heading", text: ` › ${hit.heading}` });
    }

    let badgeText = `🕸️ RRF ${hit.score.toFixed(3)}`;
    if (hit.kind === "direct") {
      const parts: string[] = [];
      if (hit.denseRank !== undefined) parts.push(`sem #${hit.denseRank}`);
      if (hit.bm25Rank !== undefined) parts.push(`bm25 #${hit.bm25Rank}`);
      badgeText = parts.length > 0 ? `🎯 ${parts.join(" · ")}` : `🎯 ${hit.score.toFixed(3)}`;
    }
    header.createSpan({ cls: "graph-search-badge", text: badgeText });

    if (hit.kind === "graph") {
      const reasons: string[] = [];
      if (hit.viaLinks.length > 0) {
        reasons.push(
          `🔗 Linked with ${hit.viaLinks
            .slice(0, 2)
            .map((n) => `[[${n}]]`)
            .join(", ")}`
        );
      }
      if (hit.sharedTags.length > 0) {
        reasons.push(`🏷️ ${hit.sharedTags.slice(0, 3).join(" ")}`);
      }
      if (reasons.length > 0) {
        card.createDiv({ cls: "graph-search-reason", text: reasons.join(" · ") });
      }
    }

    if (hit.snippet) {
      card.createDiv({ cls: "graph-search-snippet", text: hit.snippet });
    }

    card.addEventListener("click", () => {
      this.selectedHit = hit;
      for (const [fp, el] of this.listCardEls.entries()) {
        el.toggleClass("is-selected", fp === hit.filePath);
      }
      void this.renderPreview(hit);
    });
    card.addEventListener("dblclick", () => void this.openHitInEditor(hit));
  }

  private renderEmptyPreview(message = "Select a result or graph node to preview with highlighted matches."): void {
    this.previewHeaderEl.empty();
    this.previewBodyEl.empty();
    this.previewBodyEl.createDiv({ cls: "graph-search-empty", text: message });
  }

  private async renderPreview(hit: GraphHit): Promise<void> {
    const abstract = this.app.vault.getAbstractFileByPath(hit.filePath);
    if (!(abstract instanceof TFile)) {
      this.renderEmptyPreview(`File not found: ${hit.filePath}`);
      return;
    }

    // Header bar with metadata & Open in Editor action
    this.previewHeaderEl.empty();
    const meta = this.previewHeaderEl.createDiv({ cls: "graph-search-preview-meta" });
    meta.createDiv({
      cls: "graph-search-preview-title",
      text: hit.kind === "direct" && hit.heading ? `${hit.title} › ${hit.heading}` : hit.title,
    });
    meta.createDiv({
      cls: "graph-search-preview-path",
      text: hit.filePath,
    });

    const openBtn = this.previewHeaderEl.createEl("button", {
      cls: "mod-cta graph-search-open-btn",
      text: "Open in Editor",
    });
    openBtn.addEventListener("click", () => void this.openHitInEditor(hit));

    // Render Markdown & highlight matched chunk/query terms
    this.previewBodyEl.empty();
    const rawMarkdown = await this.app.vault.cachedRead(abstract);
    // Strip YAML frontmatter for clean reading in preview pane
    const cleanBody = rawMarkdown.replace(/^---\r?\n[\s\S]*?\r?\n---\r?\n?/, "");
    await MarkdownRenderer.render(this.app, cleanBody, this.previewBodyEl, abstract.path, this);

    const queryTerms = tokenizeForBm25(this.lastQuery);
    const matchedHeading = hit.kind === "direct" ? hit.heading : "";
    const anchor = highlightPreviewDom(this.previewBodyEl, queryTerms, matchedHeading, hit.snippet);
    if (anchor) {
      window.setTimeout(() => {
        anchor.scrollIntoView({ behavior: "smooth", block: "center" });
      }, 30);
    }
  }

  private async openHitInEditor(hit: GraphHit): Promise<void> {
    const abstract = this.app.vault.getAbstractFileByPath(hit.filePath);
    if (!(abstract instanceof TFile)) return;
    const leaf = this.app.workspace.getLeaf("tab");
    await leaf.openFile(abstract);

    if (hit.kind === "direct" && hit.lineStart > 0) {
      const view = leaf.view;
      if (view instanceof MarkdownView && view.editor) {
        view.editor.setCursor({ line: hit.lineStart, ch: 0 });
        view.editor.scrollIntoView(
          { from: { line: hit.lineStart, ch: 0 }, to: { line: hit.lineStart + 4, ch: 0 } },
          true
        );
      }
    }
  }
}
