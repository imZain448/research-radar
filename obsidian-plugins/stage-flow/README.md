# Stage Flow (Obsidian Plugin)

A lightweight, **vault-agnostic** Obsidian plugin for one-click frontmatter stage transitions, optional stage-based folder moves, and configurable desktop CLI command hooks.

Works with **any** vault or workflow (reading lists, writing pipelines, Zettelkasten triage, project tracking, or external research scripts) — nothing is hardcoded.

## Features

- **Status Bar Stage Pill:** Shows the active note's current frontmatter stage; click it (or run `Stage Flow: Set note stage`) to transition in one keystroke.
- **Safe Frontmatter Updates:** Uses Obsidian's native `processFrontMatter` API and optionally stamps a transition date.
- **Optional Folder Routing:** Attach an optional target folder to any stage to automatically move notes on transition.
- **Configurable Command Hooks:** Register any external CLI command in Settings and trigger it from Obsidian's Command Palette with toast feedback.

## Build & Install

One-command install into any Obsidian vault (macOS, Linux, Windows):

```sh
cd obsidian-plugins/stage-flow
node install.mjs "/path/to/your/obsidian-vault"
# or on macOS/Linux:
./install.sh "/path/to/your/obsidian-vault"
```

This installs dependencies, builds `main.js`, copies the plugin files into `<vault>/.obsidian/plugins/stage-flow/`, registers it in `community-plugins.json`, and reloads it via the Obsidian CLI if Obsidian is running.

## Example Setup for a Research Funnel

In **Settings → Stage Flow**:
- **Frontmatter property name:** `research_status`
- **Stages:**
  - `skim` · `Skim`
  - `deep` · `Deep Study`
  - `build` · `Build / Core`
  - `dropped` · `Dropped`
- **Command Hook:**
  - Name: `Sync Research Funnel`
  - Command: `/path/to/helper-tools/research-radar/.venv/bin/radar sync`
