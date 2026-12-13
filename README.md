# Research Radar

> A **low-cognitive-load academic discovery pipeline**, **progressive-depth Obsidian funnel**, **local affinity recommender**, and suite of **standalone, vault-agnostic Obsidian plugins**.

![Research Radar Progressive-Depth Funnel](./docs/assets/funnel-flow.svg)

---

## Why This Exists (Design Philosophy)

Staying current across fast-moving fields like **AI, cognitive psychology, learning sciences, and physics** usually breaks down in one of two ways:
1. You drown in paper feeds, hype threads, and bookmark graveyards.
2. You automate summaries straight into Obsidian and end up with a **morbid, AI-generated wiki** you never read.

**Research Radar** is engineered around one primary constraint: **cognitive load**.
- **5–10 minutes / day (Room 1 — Daily Radar):** Scan 3–5 high-signal picks with one-line affinity cues and peel-open abstracts—no PDFs, no rabbit holes. Unchecked items auto-expire with zero guilt.
- **2–3 hours / week (Room 2 — Progressive-Depth Funnel):** Papers only enter your vault when you explicitly pull them in (`Skim → Deep Study → Build`). **Abandoning a paper (`dropped`) is a first-class feature** that gets it out of sight and teaches the recommender to reject similar hype.
- **Just-in-Time Depth:** Long skim sheets are generated only on promotion, and **PDFs only enter your visible vault (`Research/PDFs/`, ready for PDF++) when a paper graduates to Stage 2 (`deep`) or Stage 3 (`build`)**.
- **Strict Code / Data Separation:** Zero runtime data ever lives inside this codebase. SQLite state, logs, and caches live inside `<your-vault>/.data/research-radar/`, and embeddings can live at a completely separate `storage.index_path` outside your vault.

---

## What It Does & How It Works

### 1. The Progressive-Depth Funnel & Closed Recommender Loop

Every decision you make in Obsidian flows back into your local taste model:

```mermaid
flowchart TD
    S["OpenAlex + arXiv Fetcher"] --> D["Deduplicate & Exclude Noise"]
    D --> R["Local Affinity Recommender<br/>(Core + Recent Momentum + Bridge − Drop Penalty)"]
    R --> C["Pluggable LLM Curator<br/>(agy Pro Plan / Gemini / Deterministic)"]
    C --> R1["Room 1: Daily Radar<br/>(3–5 picks, peel-open abstracts, no PDFs)"]

    R1 -- "Ignored (7 days)" --> AR["Archive / Radar<br/>(Zero-guilt expiration)"]
    R1 -- "- [x] Promote to Skim" --> S1["Stage 1: Research/Skim/<br/>(5-min Skim Sheet, no vault PDF)"]

    S1 -- "Untouched 28d (unpinned)" --> AS["Archive / Stale-Skim"]
    S1 -- "research_status: dropped" --> AD["Archive / Dropped<br/>(Anti-Hype Negative Signal)"]
    S1 -- "research_status: deep" --> S2["Stage 2: Research/Library/<br/>(PDF -> Research/PDFs/ for PDF++)"]
    S2 -- "research_status: build" --> S3["Stage 3: Build / Core<br/>(Highest Anchor Weight 3×)"]

    S2 -. "2× Weight + Recency" .-> R
    S3 -. "3× Anchor Weight" .-> R
    AD -. "Drop Penalty" .-> R
    VN["Your Existing Vault Notes<br/>(interest_source_folders)"] -. "Time-Decayed Momentum" .-> R
```

| Stage | Cadence | Volume | What Happens | PDF Location | Recommender Signal |
| :--- | :--- | :---: | :--- | :--- | :--- |
| **Stage 0: Room 1 Radar** | 5–10 min / day | 3–5 picks | Special Callouts grid with hook, affinity cue, bridge, and collapsed abstract. Auto-expires in 7d. | None (browser paper link only) | Ignored = soft negative |
| **Stage 1: Skim Queue** | 2–3× / week | ~3–6 papers | Just-in-time 5-min Skim sheet (Core Claim, Method, Evidence, Limitations, Open Questions). | Hidden `.data/pdf-tmp/` only | `skim` (1×) · `dropped` = anti-hype penalty |
| **Stage 2: Deep Study** | Weekly | 1–2 papers | Moves to `Research/Library/`, preserves your notes, ready for Copilot, PDF++, & NotebookLM. | **`Research/PDFs/`** (`[[wikilink]]`) | Strong positive (2×) + Recent Momentum |
| **Stage 3: Build / Core** | 1–2 / month | Rare gems | Papers you finish deeply or implement into projects. | **`Research/PDFs/`** (`[[wikilink]]`) | Anchor weight (3×) |

---

### 2. System Architecture & Code / Data Separation

```mermaid
flowchart LR
    subgraph Code["Codebase (helper-tools/research-radar/)"]
        CLI["radar CLI<br/>(run · sync · search · promote · schedule · telemetry)"]
        CUR["LLM Layer<br/>(agy --output-format json / Gemini)"]
        PLUG["obsidian-plugins/<br/>(stage-flow · graph-search)"]
    end

    subgraph Vault["Your Obsidian Vault"]
        V1["Research/Radar/"]
        V2["Research/Skim/"]
        V3["Research/Library/ &amp; PDFs/"]
        V4["Research/Archive/"]
        VDATA[".data/research-radar/<br/>(radar.db · logs · pdf-tmp · telemetry)"]
    end

    subgraph Ext["External Storage (Optional index_path)"]
        IDX["Recommender Index<br/>(index.db)"]
        GIDX["Graph Search Index<br/>(graph-search-*.json)"]
    end

    CLI --> CUR
    CLI --> V1
    CLI --> V2
    CLI --> V3
    CLI --> V4
    CLI --> VDATA
    CLI --> IDX
    PLUG -. "Vault-Agnostic Settings" .-> Vault
    PLUG -. "External Index Path" .-> GIDX
```

- **Pluggable LLM Curation + Exact Telemetry:** Defaults to `agy` (using your Antigravity Pro plan via `--output-format json`) with automatic capture of exact `input_tokens`, `output_tokens`, `thinking_tokens`, `cache_read_tokens`, and latency per call in `radar.db`. Also supports `gemini` (`GEMINI_API_KEY`) and `none` (offline deterministic).
- **4-Signal Affinity Recommender:** Combines **Core Affinity** (Library + Build + Vault notes + Topics), **Recent Momentum** (exponentially time-decayed mtime similarity pointing to `[[closest_vault_note]]`), **Cross-Field Bridge** (balanced similarity across ≥ 2 clusters), minus **Drop Penalty** (penalizes candidates resembling previously dropped papers).
- **Cross-Platform Scheduler:** `radar schedule` natively manages **macOS (`launchd`)**, **Linux (`cron`)**, and **Windows (`schtasks`)** with `install`, `status` (live PID & state), `logs`, and `stop` (kill & unload).

---

### 3. Standalone, Vault-Agnostic Obsidian Plugins (`obsidian-plugins/`)

Every plugin under [`obsidian-plugins/`](./obsidian-plugins/README.md) has **zero hardcoded vault folders or pipeline assumptions**—everything is configured through Obsidian Settings, and each plugin ships with its own cross-platform `install.mjs` / `install.sh` so it can be installed into any vault or published independently.

- **[Stage Flow](./obsidian-plugins/stage-flow/README.md):** Status-bar pill + Command Palette modal for 1-click frontmatter stage transitions (`skim → deep | build | dropped`), optional stage-based folder moves, and desktop CLI command hooks (e.g. run `radar sync` directly from Obsidian).
- **[Graph Search](./obsidian-plugins/graph-search/README.md):** Pull-based conceptual search built for when `rg` / exact-keyword search fails because you only remember the *idea*.

![Graph Search Hybrid RRF and Multi-Hop Obsidian Link Exploration](./docs/assets/graph-search-flow.svg)

```mermaid
flowchart LR
    Q["Natural-Language Query"] --> D["Dense Semantic Rank<br/>(Ollama / OpenAI-compat)"]
    Q --> B["Lexical Okapi BM25 Rank<br/>(Unigrams + Bigrams, Offline)"]
    D --> RRF["Reciprocal Rank Fusion<br/>w / (k + rank)"]
    B --> RRF
    RRF --> SEEDS["Top Semantic Chunk Matches<br/>(Exact Heading + Line Number)"]
    SEEDS --> BFS["Pure Obsidian Link BFS<br/>(Depth 1 · 2 · 3 Hops)"]
    SEEDS --> TAGS["IDF-Weighted Rare #Tags"]
    SEEDS --> UI["3 Modes:<br/>Quick Modal · Split Tab Preview · Interactive D3 Graph"]
    BFS --> UI
    TAGS --> UI
```

---

## Quick Start

### Option A: One-Command Interactive Vault Setup (Recommended)
Creates or selects your Obsidian vault, installs recommended community plugins (`copilot`, `star-notebooklm`, `sidebar-highlights`, `pdf-plus`, `special-callouts`) via `obsidian-cli` (with GitHub release fallback), builds & installs all custom plugins in `obsidian-plugins/`, writes `config/vault.yaml`, configures your OS daily scheduler, and runs the initial bootstrap:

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

# 4. Build/refresh the affinity recommender index
.venv/bin/radar index

# 5. Ad-hoc academic search (add --rank to sort by personal affinity)
.venv/bin/radar search "working memory transformers" --days 60 --limit 8 --rank

# 6. Generate today's Room 1 Radar (uses `agy` CLI / Pro plan by default)
.venv/bin/radar run --dry-run --provider agy
.venv/bin/radar run

# 7. Sync Room 1 promotions -> Skim, graduate deep/build/dropped, attach Stage 2 PDFs, auto-age & reindex
.venv/bin/radar sync

# 8. Refresh live citation counts for your Skim queue (or --scope library / all)
.venv/bin/radar update-citations

# 9. Manage daily scheduler (macOS launchd / Linux cron / Windows Task Scheduler)
.venv/bin/radar schedule install --time 07:00 --action run-and-sync
.venv/bin/radar schedule status
.venv/bin/radar schedule logs
.venv/bin/radar schedule stop

# 10. Optional on-demand push to NotebookLM (uses `nlm` CLI if installed, or stages bundle in `.data`)
.venv/bin/radar notebooklm push arxiv:2612.16837 --notebook "AI & Cognition"

# 11. Explore LLM token usage (today, 7d, 30d, all-time + last N calls)
.venv/bin/radar telemetry --period week --last 10

# 12. Inspect funnel counts and storage paths
.venv/bin/radar status
```

---

## Environment & Provider Configuration

- **External Config Overrides:** Set `RESEARCH_RADAR_VAULT_CONFIG` or `RESEARCH_RADAR_TOPICS_CONFIG` to keep even YAML configs outside the repository.
- **Curator (`radar.curator_provider`):** `agy` *(default, Antigravity Pro plan)* · `gemini` (`GEMINI_API_KEY`) · `none` *(deterministic)*
- **Recommender Embeddings (`recommender.embedding_provider`):** `local` *(default, offline unigram/bigram vectors)* · `gemini` (`GEMINI_API_KEY`)

---

## Roadmap

### Graph Search Plugin Scaling (`obsidian-plugins/graph-search/`)
- **Lazy-load + Packed Binary `Float32Array` Store:** Load the index on first search (0 ms Obsidian startup impact) and split dense embeddings into a flat `.f32` binary sidecar (~4× smaller disk/RAM footprint and faster scans for 1,000–5,000 note vaults).
- **Large-Vault Indexing UX:** Cross-file chunk batching per Ollama `/api/embed` call, live indexing progress indicator with periodic checkpoints, and optional silent auto-refresh of modified notes on search.
- **Pluggable External Vector DB Backends (`VectorStore` interface):** Add optional **Qdrant** (local or cloud REST API with native server-side Hybrid RRF and ~0 MB Obsidian RAM) and **Pinecone** drivers behind plugin Settings for 5,000–100,000+ note vaults.

### Research Radar Pipeline
- **Additional Academic Sources:** Direct connectors for OpenReview (NeurIPS/ICLR/ICML peer reviews) and PsyArXiv / bioRxiv.
- **Weekly Cross-Disciplinary Synthesis:** Optional Sunday summary highlighting emerging bridges across your promoted Stage 1/2 papers.
