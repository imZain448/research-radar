# Obsidian Plugins

Standalone, vault-agnostic Obsidian plugins built to complement research and progressive-depth reading workflows.

## Design Rules (Mandatory for Every Plugin Here)

1. **Zero Vault Lock-In:** Plugins must NEVER hardcode folder names (like `Research/Radar`), stage names (`skim`/`deep`/`build`), or paths to `research-radar`.
2. **Settings-Driven Integration:** Every folder path, frontmatter property name, status value, badge style, or external CLI hook must be configurable in the plugin's Obsidian Settings tab.
3. **Publishable Standalone Packages:** Each plugin lives in its own subdirectory (`obsidian-plugins/<plugin-name>/`) with its own `manifest.json`, `package.json`, `tsconfig.json`, and `README.md` so it can be split out and submitted to the Obsidian Community Plugin directory at any time.
4. **Works Without the Pipeline:** Any Obsidian user should get value from a plugin even if they never install `research-radar`.

## Plugins

- **[Stage Flow](./stage-flow/README.md)** — Vault-agnostic frontmatter stage switcher (status bar + Command Palette), optional stage-based folder moves, and configurable desktop CLI command hooks.
- **[Graph Search](./graph-search/README.md)** — Pull-based semantic chunk search + Obsidian link/backlink/tag graph expansion (local Ollama / OpenAI-compatible embeddings + offline fallback, configurable external index path).
