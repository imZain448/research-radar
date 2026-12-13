import { Notice, Plugin, TFile, WorkspaceLeaf, getAllTags } from "obsidian";
import { chunkMarkdown } from "./chunker";
import { embedTexts, type EmbeddingConfig, type EmbeddingVector } from "./embeddings";
import {
  runGraphSearch,
  type GraphSearchResults,
  type VaultGraphSnapshot,
} from "./graphSearch";
import {
  hashContent,
  loadPersistedIndex,
  resolveIndexPath,
  savePersistedIndex,
  type IndexedChunk,
  type PersistedIndex,
} from "./indexStore";
import { GraphSearchModal } from "./searchModal";
import {
  GraphSearchView,
  VIEW_TYPE_GRAPH_SEARCH,
  type TabViewMode,
} from "./searchView";
import {
  DEFAULT_SETTINGS,
  GraphSearchSettingTab,
  type GraphSearchSettings,
} from "./settings";

export default class GraphSearchPlugin extends Plugin {
  settings: GraphSearchSettings = DEFAULT_SETTINGS;
  private index: PersistedIndex | null = null;
  private indexing = false;

  async onload(): Promise<void> {
    await this.loadSettings();
    this.loadIndexIntoMemory();

    this.registerView(
      VIEW_TYPE_GRAPH_SEARCH,
      (leaf: WorkspaceLeaf) => new GraphSearchView(leaf, this)
    );

    this.addCommand({
      id: "quick-search",
      name: "Quick search (by idea)",
      callback: () => new GraphSearchModal(this.app, this).open(),
    });

    this.addCommand({
      id: "open-search-tab",
      name: "Open Search Tab (List + Preview)",
      callback: () => void this.activateSearchTab("list"),
    });

    this.addCommand({
      id: "open-graph-mode",
      name: "Open Graph Mode (Graph + Preview)",
      callback: () => void this.activateSearchTab("graph"),
    });

    this.addCommand({
      id: "refresh-index",
      name: "Refresh semantic index (incremental)",
      callback: () => void this.indexVault(false),
    });

    this.addCommand({
      id: "rebuild-index",
      name: "Rebuild semantic index from scratch",
      callback: () => void this.indexVault(true),
    });

    this.addSettingTab(new GraphSearchSettingTab(this.app, this));
  }

  async activateSearchTab(mode: TabViewMode): Promise<void> {
    const existing = this.app.workspace.getLeavesOfType(VIEW_TYPE_GRAPH_SEARCH);
    const leaf = existing.length > 0 ? existing[0] : this.app.workspace.getLeaf("tab");
    await leaf.setViewState({ type: VIEW_TYPE_GRAPH_SEARCH, active: true });
    this.app.workspace.revealLeaf(leaf);
    if (leaf.view instanceof GraphSearchView) {
      leaf.view.setMode(mode);
      leaf.view.focusSearchInput();
    }
  }

  async loadSettings(): Promise<void> {
    this.settings = Object.assign({}, DEFAULT_SETTINGS, await this.loadData());
  }

  async saveSettings(): Promise<void> {
    await this.saveData(this.settings);
    this.loadIndexIntoMemory();
  }

  private getModelKey(): string {
    return `${this.settings.provider}:${this.settings.model}`;
  }

  private getIndexFilePath(): string {
    return resolveIndexPath(this.settings.indexPath, this.app.vault.getName());
  }

  private getEmbeddingConfig(): EmbeddingConfig {
    return {
      provider: this.settings.provider,
      endpoint: this.settings.endpoint,
      model: this.settings.model,
      apiKey: this.settings.apiKey,
    };
  }

  private loadIndexIntoMemory(): void {
    this.index = loadPersistedIndex(this.getIndexFilePath(), this.getModelKey());
  }

  indexedFileCount(): number {
    return this.index ? Object.keys(this.index.files).length : 0;
  }

  private isExcluded(filePath: string): boolean {
    const raw = this.settings.excludedFolders
      .split(",")
      .map((s) => s.trim().replace(/^\/+|\/+$/g, ""))
      .filter(Boolean);
    return raw.some((prefix) => filePath === prefix || filePath.startsWith(`${prefix}/`));
  }

  private buildVaultGraphSnapshot(): VaultGraphSnapshot {
    const outgoingLinks: Record<string, string[]> = {};
    const backlinks: Record<string, string[]> = {};
    const tagsByFile: Record<string, string[]> = {};

    const resolved = this.app.metadataCache.resolvedLinks || {};
    for (const [sourcePath, targets] of Object.entries(resolved)) {
      if (this.isExcluded(sourcePath)) continue;
      const outList = Object.keys(targets).filter((t) => !this.isExcluded(t));
      outgoingLinks[sourcePath] = outList;
      for (const targetPath of outList) {
        if (!backlinks[targetPath]) backlinks[targetPath] = [];
        backlinks[targetPath].push(sourcePath);
      }
    }

    for (const file of this.app.vault.getMarkdownFiles()) {
      if (this.isExcluded(file.path)) continue;
      const cache = this.app.metadataCache.getFileCache(file);
      const tags = cache ? getAllTags(cache) || [] : [];
      if (tags.length > 0) {
        tagsByFile[file.path] = Array.from(new Set(tags.map((t) => t.toLowerCase())));
      }
    }

    return { outgoingLinks, backlinks, tagsByFile };
  }

  async indexVault(forceRebuild = false): Promise<void> {
    if (this.indexing) {
      new Notice("Graph Search: Indexing already in progress.");
      return;
    }
    this.indexing = true;
    try {
      const modelKey = this.getModelKey();
      const indexFilePath = this.getIndexFilePath();
      const current: PersistedIndex = forceRebuild
        ? { version: 2, modelKey, files: {} }
        : loadPersistedIndex(indexFilePath, modelKey);

      const mdFiles = this.app.vault.getMarkdownFiles().filter((f) => !this.isExcluded(f.path));
      const validPaths = new Set(mdFiles.map((f) => f.path));

      // Prune deleted/excluded files
      for (const existingPath of Object.keys(current.files)) {
        if (!validPaths.has(existingPath)) {
          delete current.files[existingPath];
        }
      }

      const toEmbed: Array<{ file: TFile; content: string; contentHash: string }> = [];
      for (const file of mdFiles) {
        const existing = current.files[file.path];
        if (!forceRebuild && existing && existing.mtime === file.stat.mtime) {
          continue;
        }
        const content = await this.app.vault.cachedRead(file);
        const contentHash = hashContent(content);
        if (!forceRebuild && existing && existing.contentHash === contentHash) {
          existing.mtime = file.stat.mtime;
          continue;
        }
        toEmbed.push({ file, content, contentHash });
      }

      if (toEmbed.length > 0) {
        new Notice(`Graph Search: Embedding ${toEmbed.length} changed note(s)...`);
      }

      const embedCfg = this.getEmbeddingConfig();
      let warnShown = false;

      for (const item of toEmbed) {
        const rawChunks = chunkMarkdown(
          item.file.path,
          item.content,
          this.settings.maxChunkChars
        );
        if (rawChunks.length === 0) {
          delete current.files[item.file.path];
          continue;
        }

        const texts = rawChunks.map(
          (c) => `${item.file.basename}${c.heading ? ` — ${c.heading}` : ""}\n${c.text}`
        );
        const { vectors, warning } = await embedTexts(texts, embedCfg);
        if (warning && !warnShown) {
          new Notice(`Graph Search: ${warning}`, 7000);
          warnShown = true;
        }

        const indexedChunks: IndexedChunk[] = rawChunks.map((c, idx) => ({
          chunkId: c.chunkId,
          filePath: c.filePath,
          heading: c.heading,
          lineStart: c.lineStart,
          snippet: c.text.replace(/\s+/g, " ").slice(0, 220),
          vector: vectors[idx],
        }));

        current.files[item.file.path] = {
          filePath: item.file.path,
          title: item.file.basename,
          contentHash: item.contentHash,
          mtime: item.file.stat.mtime,
          chunks: indexedChunks,
        };
      }

      savePersistedIndex(indexFilePath, current);
      this.index = current;
      new Notice(
        `Graph Search: Indexed ${Object.keys(current.files).length} notes (${toEmbed.length} updated).`
      );
    } finally {
      this.indexing = false;
    }
  }

  reexpandWithDepth(
    query: string,
    queryVector: EmbeddingVector,
    linkDepth: number
  ): GraphSearchResults {
    const graph = this.buildVaultGraphSnapshot();
    return runGraphSearch(query, queryVector, this.index?.files || {}, graph, {
      maxDirectResults: this.settings.maxDirectResults,
      maxGraphResults: this.settings.maxGraphResults,
      linkNeighborDepth: linkDepth,
      linkExpansionWeight: this.settings.linkExpansionWeight,
      tagExpansionWeight: this.settings.tagExpansionWeight,
      seedCount: 3,
      rrfK: this.settings.rrfK,
    });
  }

  async searchByIdea(
    query: string,
    linkDepth?: number
  ): Promise<{
    results: GraphSearchResults;
    queryVector: EmbeddingVector;
    usedDense: boolean;
    warning?: string;
  }> {
    if (!this.index || Object.keys(this.index.files).length === 0) {
      await this.indexVault(false);
    }
    const { vectors, usedDense, warning } = await embedTexts([query], this.getEmbeddingConfig());
    const depth = linkDepth ?? this.settings.linkNeighborDepth ?? 1;
    const results = this.reexpandWithDepth(query, vectors[0], depth);
    return { results, queryVector: vectors[0], usedDense, warning };
  }
}
