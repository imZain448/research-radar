import { App, PluginSettingTab, Setting } from "obsidian";
import type StageFlowPlugin from "./main";

export interface StageDefinition {
  /** Frontmatter value written when selecting this stage (e.g. "active", "deep", "dropped") */
  value: string;
  /** Human-readable label shown in the picker & status bar */
  label: string;
  /** Optional vault-relative folder to move the note into on transition (leave empty to stay put) */
  targetFolder: string;
}

export interface CommandHook {
  /** Display name in the Command Palette */
  name: string;
  /** Shell command to execute on desktop */
  command: string;
  /** Optional working directory (defaults to the Obsidian vault root) */
  cwd: string;
}

export interface StageFlowSettings {
  /** Frontmatter property name holding the note's stage */
  propertyName: string;
  /** Optional frontmatter property name to record the transition date (leave empty to skip) */
  updatedAtProperty: string;
  /** Ordered list of user-defined stages */
  stages: StageDefinition[];
  /** Optional external CLI commands exposed via the Command Palette */
  commandHooks: CommandHook[];
}

export const DEFAULT_SETTINGS: StageFlowSettings = {
  propertyName: "status",
  updatedAtProperty: "status_updated",
  stages: [
    { value: "inbox", label: "Inbox", targetFolder: "" },
    { value: "active", label: "Active", targetFolder: "" },
    { value: "done", label: "Done", targetFolder: "" },
    { value: "archived", label: "Archived", targetFolder: "" },
  ],
  commandHooks: [],
};

export class StageFlowSettingTab extends PluginSettingTab {
  plugin: StageFlowPlugin;

  constructor(app: App, plugin: StageFlowPlugin) {
    super(app, plugin);
    this.plugin = plugin;
  }

  display(): void {
    const { containerEl } = this;
    containerEl.empty();

    containerEl.createEl("h2", { text: "Stage Flow Settings" });

    new Setting(containerEl)
      .setName("Frontmatter property name")
      .setDesc("YAML frontmatter key used to read and update a note's stage.")
      .addText((text) =>
        text
          .setPlaceholder("status")
          .setValue(this.plugin.settings.propertyName)
          .onChange(async (value) => {
            this.plugin.settings.propertyName = value.trim() || "status";
            await this.plugin.saveSettings();
          })
      );

    new Setting(containerEl)
      .setName("Transition timestamp property (optional)")
      .setDesc("Frontmatter key updated with today's ISO date when a stage changes. Leave blank to disable.")
      .addText((text) =>
        text
          .setPlaceholder("status_updated")
          .setValue(this.plugin.settings.updatedAtProperty)
          .onChange(async (value) => {
            this.plugin.settings.updatedAtProperty = value.trim();
            await this.plugin.saveSettings();
          })
      );

    containerEl.createEl("h3", { text: "Stages" });
    this.plugin.settings.stages.forEach((stage, idx) => {
      const s = new Setting(containerEl)
        .setName(`Stage ${idx + 1}`)
        .addText((text) =>
          text
            .setPlaceholder("value (e.g. active)")
            .setValue(stage.value)
            .onChange(async (val) => {
              stage.value = val.trim();
              await this.plugin.saveSettings();
            })
        )
        .addText((text) =>
          text
            .setPlaceholder("Label")
            .setValue(stage.label)
            .onChange(async (val) => {
              stage.label = val;
              await this.plugin.saveSettings();
            })
        )
        .addText((text) =>
          text
            .setPlaceholder("Optional target folder")
            .setValue(stage.targetFolder)
            .onChange(async (val) => {
              stage.targetFolder = val.trim();
              await this.plugin.saveSettings();
            })
        )
        .addExtraButton((btn) =>
          btn
            .setIcon("trash")
            .setTooltip("Remove stage")
            .onClick(async () => {
              this.plugin.settings.stages.splice(idx, 1);
              await this.plugin.saveSettings();
              this.display();
            })
        );
      s.descEl.setText("Value · Label · Target folder (optional)");
    });

    new Setting(containerEl).addButton((btn) =>
      btn.setButtonText("Add stage").onClick(async () => {
        this.plugin.settings.stages.push({ value: "", label: "", targetFolder: "" });
        await this.plugin.saveSettings();
        this.display();
      })
    );

    containerEl.createEl("h3", { text: "External Command Hooks (Desktop)" });
    this.plugin.settings.commandHooks.forEach((hook, idx) => {
      new Setting(containerEl)
        .setName(`Hook ${idx + 1}`)
        .setDesc("Command Palette name · Shell command · Optional working dir")
        .addText((text) =>
          text
            .setPlaceholder("Name")
            .setValue(hook.name)
            .onChange(async (val) => {
              hook.name = val;
              await this.plugin.saveSettings();
            })
        )
        .addText((text) =>
          text
            .setPlaceholder("Shell command")
            .setValue(hook.command)
            .onChange(async (val) => {
              hook.command = val;
              await this.plugin.saveSettings();
            })
        )
        .addText((text) =>
          text
            .setPlaceholder("Working directory (optional)")
            .setValue(hook.cwd)
            .onChange(async (val) => {
              hook.cwd = val.trim();
              await this.plugin.saveSettings();
            })
        )
        .addExtraButton((btn) =>
          btn
            .setIcon("trash")
            .setTooltip("Remove hook")
            .onClick(async () => {
              this.plugin.settings.commandHooks.splice(idx, 1);
              await this.plugin.saveSettings();
              this.display();
            })
        );
    });

    new Setting(containerEl).addButton((btn) =>
      btn.setButtonText("Add command hook").onClick(async () => {
        this.plugin.settings.commandHooks.push({ name: "", command: "", cwd: "" });
        await this.plugin.saveSettings();
        this.display();
      })
    );
  }
}
