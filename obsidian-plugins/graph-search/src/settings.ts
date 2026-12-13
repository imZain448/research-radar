import { App, PluginSettingTab, Setting } from "obsidian";
import type { EmbeddingProviderKind } from "./embeddings";
import type GraphSearchPlugin from "./main";

export interface GraphSearchSettings {
  provider: EmbeddingProviderKind;
  endpoint: string;
  model: string;
  apiKey: string;
  /** External path to store the embeddings index (defaults to ~/.local/share/obsidian-graph-search/<vault>.json) */
  indexPath: string;
  /** Comma-separated vault-relative folder prefixes to exclude from indexing (e.g. "Archive, Templates") */
  excludedFolders: string;
  maxChunkChars: number;
  maxDirectResults: number;
  maxGraphResults: number;
  linkNeighborDepth: number;
  linkExpansionWeight: number;
  tagExpansionWeight: number;
  rrfK: number;
}

export const DEFAULT_SETTINGS: GraphSearchSettings = {
  provider: "ollama",
  endpoint: "http://localhost:11434",
  model: "nomic-embed-text",
  apiKey: "",
  indexPath: "",
  excludedFolders: "",
  maxChunkChars: 900,
  maxDirectResults: 8,
  maxGraphResults: 5,
  linkNeighborDepth: 1,
  linkExpansionWeight: 0.65,
  tagExpansionWeight: 0.4,
  rrfK: 60,
};

export class GraphSearchSettingTab extends PluginSettingTab {
  plugin: GraphSearchPlugin;

  constructor(app: App, plugin: GraphSearchPlugin) {
    super(app, plugin);
    this.plugin = plugin;
  }

  display(): void {
    const { containerEl } = this;
    containerEl.empty();

    containerEl.createEl("h2", { text: "Graph Search Settings" });

    new Setting(containerEl)
      .setName("Embedding provider")
      .setDesc("Ollama (local default), OpenAI-compatible server, or offline lexical fallback.")
      .addDropdown((dd) =>
        dd
          .addOption("ollama", "Ollama (local)")
          .addOption("openai-compatible", "OpenAI-compatible (/v1/embeddings)")
          .addOption("offline", "Offline lexical only")
          .setValue(this.plugin.settings.provider)
          .onChange(async (val) => {
            this.plugin.settings.provider = val as EmbeddingProviderKind;
            await this.plugin.saveSettings();
          })
      );

    new Setting(containerEl)
      .setName("Embedding endpoint")
      .setDesc("Base URL for Ollama (e.g. http://localhost:11434) or OpenAI-compatible API.")
      .addText((text) =>
        text
          .setPlaceholder("http://localhost:11434")
          .setValue(this.plugin.settings.endpoint)
          .onChange(async (val) => {
            this.plugin.settings.endpoint = val.trim() || "http://localhost:11434";
            await this.plugin.saveSettings();
          })
      );

    new Setting(containerEl)
      .setName("Embedding model")
      .setDesc("Model name (e.g. nomic-embed-text, embeddinggemma, mxbai-embed-large).")
      .addText((text) =>
        text
          .setPlaceholder("nomic-embed-text")
          .setValue(this.plugin.settings.model)
          .onChange(async (val) => {
            this.plugin.settings.model = val.trim() || "nomic-embed-text";
            await this.plugin.saveSettings();
          })
      );

    new Setting(containerEl)
      .setName("API key (optional)")
      .setDesc("Only needed if your OpenAI-compatible endpoint requires Bearer auth.")
      .addText((text) => {
        text.inputEl.type = "password";
        text
          .setPlaceholder("Optional")
          .setValue(this.plugin.settings.apiKey)
          .onChange(async (val) => {
            this.plugin.settings.apiKey = val.trim();
            await this.plugin.saveSettings();
          });
      });

    containerEl.createEl("h3", { text: "Index & Scope" });

    new Setting(containerEl)
      .setName("Index path (directory or .json file, outside vault)")
      .setDesc(
        "Directory or .json file where embeddings are saved. Leave blank to default to ~/.local/share/obsidian-graph-search/."
      )
      .addText((text) =>
        text
          .setPlaceholder("~/.local/share/obsidian-graph-search/vault.json")
          .setValue(this.plugin.settings.indexPath)
          .onChange(async (val) => {
            this.plugin.settings.indexPath = val.trim();
            await this.plugin.saveSettings();
          })
      );

    new Setting(containerEl)
      .setName("Excluded folders")
      .setDesc("Comma-separated vault-relative folder prefixes to skip when indexing.")
      .addText((text) =>
        text
          .setPlaceholder("Archive, Templates")
          .setValue(this.plugin.settings.excludedFolders)
          .onChange(async (val) => {
            this.plugin.settings.excludedFolders = val;
            await this.plugin.saveSettings();
          })
      );

    new Setting(containerEl)
      .setName("Rebuild / refresh index now")
      .setDesc("Incrementally embed new or changed notes in this vault.")
      .addButton((btn) =>
        btn.setButtonText("Index Vault").onClick(async () => {
          btn.setDisabled(true);
          try {
            await this.plugin.indexVault(false);
          } finally {
            btn.setDisabled(false);
          }
        })
      );

    containerEl.createEl("h3", { text: "Graph Expansion Weights" });

    new Setting(containerEl)
      .setName("Direct chunk results")
      .addSlider((slider) =>
        slider
          .setLimits(3, 15, 1)
          .setValue(this.plugin.settings.maxDirectResults)
          .setDynamicTooltip()
          .onChange(async (val) => {
            this.plugin.settings.maxDirectResults = val;
            await this.plugin.saveSettings();
          })
      );

    new Setting(containerEl)
      .setName("Graph-expanded related docs")
      .addSlider((slider) =>
        slider
          .setLimits(0, 10, 1)
          .setValue(this.plugin.settings.maxGraphResults)
          .setDynamicTooltip()
          .onChange(async (val) => {
            this.plugin.settings.maxGraphResults = val;
            await this.plugin.saveSettings();
          })
      );

    new Setting(containerEl)
      .setName("Default link neighbor depth (Graph Mode)")
      .setDesc("How many Obsidian link hops (1-3) to expand from semantic matches in Graph Mode.")
      .addSlider((slider) =>
        slider
          .setLimits(1, 3, 1)
          .setValue(this.plugin.settings.linkNeighborDepth)
          .setDynamicTooltip()
          .onChange(async (val) => {
            this.plugin.settings.linkNeighborDepth = val;
            await this.plugin.saveSettings();
          })
      );

    new Setting(containerEl)
      .setName("Link / backlink expansion weight")
      .addSlider((slider) =>
        slider
          .setLimits(0, 1.5, 0.05)
          .setValue(this.plugin.settings.linkExpansionWeight)
          .setDynamicTooltip()
          .onChange(async (val) => {
            this.plugin.settings.linkExpansionWeight = val;
            await this.plugin.saveSettings();
          })
      );

    new Setting(containerEl)
      .setName("Rare tag expansion weight")
      .addSlider((slider) =>
        slider
          .setLimits(0, 1.5, 0.05)
          .setValue(this.plugin.settings.tagExpansionWeight)
          .setDynamicTooltip()
          .onChange(async (val) => {
            this.plugin.settings.tagExpansionWeight = val;
            await this.plugin.saveSettings();
          })
      );
  }
}
