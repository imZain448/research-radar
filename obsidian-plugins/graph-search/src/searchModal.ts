import { App, MarkdownView, Modal, TFile } from "obsidian";
import type { DirectChunkHit, GraphDocHit, GraphSearchResults } from "./graphSearch";
import type GraphSearchPlugin from "./main";

type AnyHit = DirectChunkHit | GraphDocHit;

export class GraphSearchModal extends Modal {
  private plugin: GraphSearchPlugin;
  private inputEl!: HTMLInputElement;
  private statusEl!: HTMLElement;
  private resultsEl!: HTMLElement;
  private flatHits: AnyHit[] = [];
  private hitEls: HTMLElement[] = [];
  private selectedIndex = 0;

  constructor(app: App, plugin: GraphSearchPlugin) {
    super(app);
    this.plugin = plugin;
  }

  onOpen(): void {
    const { contentEl, modalEl } = this;
    modalEl.addClass("graph-search-modal");
    contentEl.empty();

    const inputRow = contentEl.createDiv({ cls: "graph-search-input-row" });
    this.inputEl = inputRow.createEl("input", {
      type: "text",
      cls: "graph-search-input",
      placeholder: "Describe the idea you're looking for... (Enter to search)",
    });

    const searchBtn = inputRow.createEl("button", { text: "Search" });
    searchBtn.addEventListener("click", () => void this.executeSearch());

    this.statusEl = contentEl.createDiv({ cls: "graph-search-status" });
    const count = this.plugin.indexedFileCount();
    this.statusEl.setText(
      count > 0
        ? `Indexed ${count} notes · Enter to search · ↑/↓ + Enter to open`
        : "Index is empty — press Enter to auto-index and search."
    );

    this.resultsEl = contentEl.createDiv();

    this.inputEl.addEventListener("keydown", (evt: KeyboardEvent) => {
      if (evt.key === "ArrowDown") {
        evt.preventDefault();
        this.moveSelection(1);
      } else if (evt.key === "ArrowUp") {
        evt.preventDefault();
        this.moveSelection(-1);
      } else if (evt.key === "Enter") {
        evt.preventDefault();
        if (this.flatHits.length > 0 && evt.shiftKey) {
          void this.openHit(this.flatHits[this.selectedIndex]);
        } else if (
          this.flatHits.length > 0 &&
          this.inputEl.dataset.lastQuery === this.inputEl.value.trim()
        ) {
          void this.openHit(this.flatHits[this.selectedIndex]);
        } else {
          void this.executeSearch();
        }
      }
    });

    window.setTimeout(() => this.inputEl.focus(), 10);
  }

  onClose(): void {
    this.contentEl.empty();
  }

  private moveSelection(delta: number): void {
    if (this.flatHits.length === 0) return;
    this.selectedIndex =
      (this.selectedIndex + delta + this.flatHits.length) % this.flatHits.length;
    this.hitEls.forEach((el, idx) => {
      el.toggleClass("is-selected", idx === this.selectedIndex);
    });
    this.hitEls[this.selectedIndex]?.scrollIntoView({ block: "nearest" });
  }

  private async executeSearch(): Promise<void> {
    const query = this.inputEl.value.trim();
    if (!query) return;

    this.statusEl.setText("Searching embedding space + Obsidian graph...");
    this.resultsEl.empty();
    this.flatHits = [];
    this.hitEls = [];
    this.selectedIndex = 0;

    try {
      const { results, usedDense, warning } = await this.plugin.searchByIdea(query);
      this.inputEl.dataset.lastQuery = query;
      const modeLabel = usedDense
        ? `Hybrid RRF (${this.plugin.settings.model} + BM25 + Graph)`
        : "BM25 + Graph RRF (offline)";
      const total = results.direct.length + results.related.length;
      this.statusEl.setText(
        warning
          ? `${total} results (${modeLabel}) — ${warning}`
          : `${total} results · ${modeLabel} · Press Enter again to open selected`
      );
      this.renderResults(results);
    } catch (err) {
      const msg = err instanceof Error ? err.message : String(err);
      this.statusEl.setText(`Search failed: ${msg}`);
    }
  }

  private renderResults(results: GraphSearchResults): void {
    this.resultsEl.empty();
    this.flatHits = [];
    this.hitEls = [];

    if (results.direct.length === 0 && results.related.length === 0) {
      this.resultsEl.createDiv({
        cls: "graph-search-status",
        text: "No matching chunks or linked documents found.",
      });
      return;
    }

    if (results.direct.length > 0) {
      this.resultsEl.createDiv({
        cls: "graph-search-section-label",
        text: "Semantic Chunk Matches",
      });
      for (const hit of results.direct) {
        this.appendHitCard(hit);
      }
    }

    if (results.related.length > 0) {
      this.resultsEl.createDiv({
        cls: "graph-search-section-label",
        text: "Connected via Obsidian Links & Tags",
      });
      for (const hit of results.related) {
        this.appendHitCard(hit);
      }
    }

    if (this.hitEls.length > 0) {
      this.hitEls[0].addClass("is-selected");
    }
  }

  private appendHitCard(hit: AnyHit): void {
    const idx = this.flatHits.length;
    this.flatHits.push(hit);

    const card = this.resultsEl.createDiv({ cls: "graph-search-result" });
    this.hitEls.push(card);

    const header = card.createDiv({ cls: "graph-search-result-header" });
    const titleWrap = header.createDiv();
    titleWrap.createSpan({ cls: "graph-search-title", text: hit.title });

    if (hit.kind === "direct" && hit.heading) {
      titleWrap.createSpan({ cls: "graph-search-heading", text: ` › ${hit.heading}` });
    }

    let badgeText = `🕸️ RRF ${hit.score.toFixed(3)}`;
    if (hit.kind === "direct") {
      const rankParts: string[] = [];
      if (hit.denseRank !== undefined) rankParts.push(`sem #${hit.denseRank}`);
      if (hit.bm25Rank !== undefined) rankParts.push(`bm25 #${hit.bm25Rank}`);
      badgeText = rankParts.length > 0 ? `🎯 ${rankParts.join(" · ")}` : `🎯 ${hit.score.toFixed(3)}`;
    }
    header.createSpan({
      cls: "graph-search-badge",
      text: badgeText,
    });

    if (hit.kind === "graph") {
      const reasons: string[] = [];
      if (hit.viaLinks.length > 0) {
        reasons.push(`🔗 Linked with ${hit.viaLinks.slice(0, 2).map((n) => `[[${n}]]`).join(", ")}`);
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

    card.addEventListener("mouseenter", () => {
      this.selectedIndex = idx;
      this.hitEls.forEach((el, i) => el.toggleClass("is-selected", i === idx));
    });
    card.addEventListener("click", () => void this.openHit(hit));
  }

  private async openHit(hit: AnyHit): Promise<void> {
    const abstract = this.app.vault.getAbstractFileByPath(hit.filePath);
    if (!(abstract instanceof TFile)) return;
    this.close();
    const leaf = this.app.workspace.getLeaf(false);
    await leaf.openFile(abstract);

    if (hit.kind === "direct" && hit.lineStart > 0) {
      const view = this.app.workspace.getActiveViewOfType(MarkdownView);
      if (view?.editor) {
        view.editor.setCursor({ line: hit.lineStart, ch: 0 });
        view.editor.scrollIntoView(
          { from: { line: hit.lineStart, ch: 0 }, to: { line: hit.lineStart + 3, ch: 0 } },
          true
        );
      }
    }
  }
}
