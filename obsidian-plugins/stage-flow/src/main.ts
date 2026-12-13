import { exec } from "child_process";
import {
  App,
  FileSystemAdapter,
  FuzzySuggestModal,
  Notice,
  Plugin,
  TFile,
  normalizePath,
} from "obsidian";
import {
  CommandHook,
  DEFAULT_SETTINGS,
  StageDefinition,
  StageFlowSettingTab,
  StageFlowSettings,
} from "./settings";

class StagePickerModal extends FuzzySuggestModal<StageDefinition> {
  private stages: StageDefinition[];
  private onChoose: (stage: StageDefinition) => void;

  constructor(app: App, stages: StageDefinition[], onChoose: (stage: StageDefinition) => void) {
    super(app);
    this.stages = stages;
    this.onChoose = onChoose;
    this.setPlaceholder("Select target stage...");
  }

  getItems(): StageDefinition[] {
    return this.stages.filter((s) => s.value.length > 0);
  }

  getItemText(stage: StageDefinition): string {
    const folderHint = stage.targetFolder ? ` -> ${stage.targetFolder}` : "";
    return `${stage.label || stage.value} (${stage.value})${folderHint}`;
  }

  onChooseItem(stage: StageDefinition): void {
    this.onChoose(stage);
  }
}

class CommandHookPickerModal extends FuzzySuggestModal<CommandHook> {
  private hooks: CommandHook[];
  private onChoose: (hook: CommandHook) => void;

  constructor(app: App, hooks: CommandHook[], onChoose: (hook: CommandHook) => void) {
    super(app);
    this.hooks = hooks;
    this.onChoose = onChoose;
    this.setPlaceholder("Select external command hook to run...");
  }

  getItems(): CommandHook[] {
    return this.hooks.filter((h) => h.command.trim().length > 0);
  }

  getItemText(hook: CommandHook): string {
    return hook.name ? `${hook.name} — ${hook.command}` : hook.command;
  }

  onChooseItem(hook: CommandHook): void {
    this.onChoose(hook);
  }
}

export default class StageFlowPlugin extends Plugin {
  settings: StageFlowSettings = DEFAULT_SETTINGS;
  private statusBarEl: HTMLElement | null = null;

  async onload(): Promise<void> {
    await this.loadSettings();

    this.statusBarEl = this.addStatusBarItem();
    this.statusBarEl.addClass("mod-clickable");
    this.statusBarEl.onClickEvent(() => this.openStagePickerForActiveFile());

    this.addCommand({
      id: "set-note-stage",
      name: "Set note stage",
      checkCallback: (checking) => {
        const file = this.app.workspace.getActiveFile();
        if (!file) return false;
        if (!checking) this.openStagePickerForActiveFile();
        return true;
      },
    });

    this.addCommand({
      id: "run-command-hook",
      name: "Run external command hook",
      callback: () => {
        const validHooks = this.settings.commandHooks.filter((h) => h.command.trim().length > 0);
        if (validHooks.length === 0) {
          new Notice("Stage Flow: No command hooks configured in settings.");
          return;
        }
        if (validHooks.length === 1) {
          this.runCommandHook(validHooks[0]);
          return;
        }
        new CommandHookPickerModal(this.app, validHooks, (hook) => this.runCommandHook(hook)).open();
      },
    });

    this.registerEvent(
      this.app.workspace.on("active-leaf-change", () => this.refreshStatusBar())
    );
    this.registerEvent(
      this.app.metadataCache.on("changed", (file) => {
        if (file === this.app.workspace.getActiveFile()) {
          this.refreshStatusBar();
        }
      })
    );

    this.addSettingTab(new StageFlowSettingTab(this.app, this));
    this.refreshStatusBar();
  }

  async loadSettings(): Promise<void> {
    this.settings = Object.assign({}, DEFAULT_SETTINGS, await this.loadData());
  }

  async saveSettings(): Promise<void> {
    await this.saveData(this.settings);
    this.refreshStatusBar();
  }

  private refreshStatusBar(): void {
    if (!this.statusBarEl) return;
    const file = this.app.workspace.getActiveFile();
    if (!file) {
      this.statusBarEl.setText("");
      return;
    }
    const cache = this.app.metadataCache.getFileCache(file);
    const val = cache?.frontmatter?.[this.settings.propertyName];
    if (val === undefined || val === null || val === "") {
      this.statusBarEl.setText("Stage: —");
      return;
    }
    const match = this.settings.stages.find((s) => s.value === String(val));
    this.statusBarEl.setText(`Stage: ${match?.label || String(val)}`);
  }

  private openStagePickerForActiveFile(): void {
    const file = this.app.workspace.getActiveFile();
    if (!file) {
      new Notice("Stage Flow: No active note.");
      return;
    }
    new StagePickerModal(this.app, this.settings.stages, (stage) => {
      void this.applyStage(file, stage);
    }).open();
  }

  private async applyStage(file: TFile, stage: StageDefinition): Promise<void> {
    const prop = this.settings.propertyName || "status";
    const updatedProp = this.settings.updatedAtProperty;
    const todayIso = new Date().toISOString().slice(0, 10);

    await this.app.fileManager.processFrontMatter(file, (fm) => {
      fm[prop] = stage.value;
      if (updatedProp) {
        fm[updatedProp] = todayIso;
      }
    });

    if (stage.targetFolder) {
      const folder = normalizePath(stage.targetFolder);
      if (!this.app.vault.getAbstractFileByPath(folder)) {
        await this.app.vault.createFolder(folder);
      }
      const destPath = normalizePath(`${folder}/${file.name}`);
      if (destPath !== file.path) {
        await this.app.fileManager.renameFile(file, destPath);
      }
    }

    new Notice(`Stage set to ${stage.label || stage.value}`);
    this.refreshStatusBar();
  }

  private runCommandHook(hook: CommandHook): void {
    let cwd = hook.cwd;
    if (!cwd && this.app.vault.adapter instanceof FileSystemAdapter) {
      cwd = this.app.vault.adapter.getBasePath();
    }
    new Notice(`Running: ${hook.name || hook.command}...`);
    exec(hook.command, { cwd: cwd || undefined, timeout: 120_000 }, (err, stdout, stderr) => {
      if (err) {
        new Notice(`Hook failed: ${stderr.trim() || err.message}`, 8000);
        return;
      }
      const summary = stdout.trim().split("\n").slice(-3).join(" | ");
      new Notice(`Done: ${summary || hook.name || "Command succeeded"}`, 6000);
    });
  }
}
