# Research Radar

A low-cognitive-load academic research discovery CLI, local affinity recommender, and progressive-depth Obsidian funnel.

## Core Design Principles

- **Strict Code / Data Separation:** The `helper-tools/research-radar/` directory contains **code only** — zero runtime data. By default, SQLite state, PDF cache, and NotebookLM bundles live in `<your-vault>/.data/research-radar/`, and the embeddings index can be placed at a separate `storage.index_path` (e.g., outside a synced vault).
- **Room 1 — Daily Radar (5–10 min/day):** One ephemeral note with at most 3–5 curated picks, affinity cues (`🔥 Recent focus`, `🌉 Cross-field bridge`, `🧭 Core interest`), hooks, and auto-expiration.
- **Room 2 — Progressive Depth Funnel (2–3 hrs/week):** Papers only enter your vault when promoted (`skim → deep → build`), and abandoning a paper (`dropped`) archives it cleanly while teaching the recommender to filter out hype.
- **Vault-Agnostic Obsidian Plugins:** Standalone, publishable plugins live in [`obsidian-plugins/`](./obsidian-plugins/README.md) with zero hardcoded vault paths or pipeline lock-in.

## Quick Start

### Option A: One-Command Interactive Vault Setup (Recommended)
Creates or selects your Obsidian vault, installs recommended community plugins (`pdf-plus`, `copilot`, `smart-connections`) + all standalone custom plugins in `obsidian-plugins/`, writes `config/vault.yaml`, configures your OS scheduler (macOS/Linux/Windows), and runs the initial bootstrap:

```sh
cd research-radar
./scripts/setup-vault.sh
# or: .venv/bin/radar setup
```

### Option B: Manual Step-by-Step

```sh
cd research-radar
uv sync --extra dev

# 1. Configure your Obsidian vault (and optional separate embeddings index path)
.venv/bin/radar init --vault "/path/to/your/obsidian-vault" \
  --index-path "~/.local/share/research-radar/index.db"

# 2. List & install Obsidian plugins (community + custom)
.venv/bin/radar plugins list
.venv/bin/radar plugins install --all

# 3. Manage topics
.venv/bin/radar topics list
.venv/bin/radar topics add cognitive_ai --name "Cognitive AI" -q "active inference transformers"

# 4. Build/refresh the affinity recommender index from Room 2 & configured vault folders
.venv/bin/radar index

# 5. Ad-hoc academic search (add --rank to sort by personal affinity)
.venv/bin/radar search "working memory transformers" --days 60 --limit 8 --rank

# 6. Run today's Room 1 Radar (uses `agy` CLI / Pro plan by default)
.venv/bin/radar run --dry-run --provider agy
.venv/bin/radar run

# 7. Sync checked Room 1 promotions -> Stage 1 Skim, graduate deep/build/dropped, auto-age stale notes & refresh index
.venv/bin/radar sync

# 8. Manage daily scheduler (macOS launchd / Linux cron / Windows Task Scheduler)
.venv/bin/radar schedule install --time 07:00 --action run-and-sync
.venv/bin/radar schedule status
.venv/bin/radar schedule logs
.venv/bin/radar schedule stop

# 9. Refresh citation counts for your Skim queue (or --scope library / all)
.venv/bin/radar update-citations

# 10. Promote any paper directly or push on-demand to NotebookLM
.venv/bin/radar promote arxiv:2612.09387
.venv/bin/radar notebooklm push arxiv:2612.09387

# 11. Explore LLM token usage (today, weekly, all-time + last N calls)
.venv/bin/radar telemetry --period week --last 10

# 12. View funnel counts and active storage paths
.venv/bin/radar status
```

## Environment Overrides

If you even want `vault.yaml` or `topics.yaml` outside the repository, set:
- `RESEARCH_RADAR_VAULT_CONFIG=/path/to/vault.yaml`
- `RESEARCH_RADAR_TOPICS_CONFIG=/path/to/topics.yaml`

## Curator & Embedding Providers

- **Curator (`radar.curator_provider`):** `agy` *(default, Antigravity Pro plan)* · `gemini` (`GEMINI_API_KEY`) · `none` *(deterministic)*
- **Embeddings (`recommender.embedding_provider`):** `local` *(default, offline sparse unigram/bigram vectors, zero API key)* · `gemini` (`GEMINI_API_KEY`)

## Roadmap

### Graph Search Plugin Scaling (`obsidian-plugins/graph-search/`)
- **Lazy-load + Packed Binary `Float32Array` Store:** Load the index on first search (0 ms Obsidian startup impact) and split dense embeddings into a flat `.f32` binary sidecar (~4× smaller disk/RAM footprint and faster scans for 1,000–5,000 note vaults).
- **Large-Vault Indexing UX:** Cross-file chunk batching per Ollama `/api/embed` call, live indexing progress indicator with periodic checkpoints, and optional silent auto-refresh of modified notes on search.
- **Pluggable External Vector DB Backends (`VectorStore` interface):** Add optional **Qdrant** (local or cloud REST API with native server-side Hybrid RRF and ~0 MB Obsidian RAM) and **Pinecone** drivers behind plugin Settings for 5,000–100,000+ note vaults.

### Research Radar Pipeline
- **Additional Academic Sources:** Direct connectors for OpenReview (NeurIPS/ICLR/ICML peer reviews) and PsyArXiv / bioRxiv.
- **Weekly Cross-Disciplinary Synthesis:** Optional Sunday summary highlighting emerging bridges across your promoted Stage 1/2 papers.
