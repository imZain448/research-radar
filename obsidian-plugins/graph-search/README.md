# Graph Search (Obsidian Plugin)

A lightweight, **pull-based, vault-agnostic** Obsidian plugin for semantic chunk search with **Obsidian link, backlink, and rare-tag graph expansion**.

Built specifically for the moment `rg` / exact-keyword search fails because you remember the *idea* rather than the exact words—with **zero passive sidebar clutter** and an **external embeddings index** so your vault root stays clean.

## Features

- **Hybrid Embeddings + RRF Retrieval:** Fuses **Dense Semantic rank** (Ollama / OpenAI-compatible) and **Okapi BM25 lexical rank** via scale-invariant **Reciprocal Rank Fusion (`1 / (k + rank)`)**, showing exact rank provenance (`sem #1 · bm25 #2`) and jumping straight to the matching heading & line number.
- **1-Hop Obsidian Graph Expansion (RRF):** Propagates top seed matches across `[[outgoing links]]`, `[[backlinks]]` (degree-normalized so index pages don't dominate), and IDF-weighted `#tags` (rare tags boost, ubiquitous tags fade).
- **Local-First Embeddings + Automatic Fallback:**
  - **Ollama** *(default)* — e.g. `ollama pull nomic-embed-text` (or `embeddinggemma`) at `http://localhost:11434`.
  - **OpenAI-compatible** (`/v1/embeddings` — LM Studio, vLLM, OpenAI).
  - **Offline Lexical Fallback** — works automatically even if Ollama isn't running.
- **Clean Vault Separation:** Index persists to `~/.local/share/obsidian-graph-search/<vault>.json` (or any custom `indexPath` in Settings).

## Build & Install

```sh
cd obsidian-plugins/graph-search
node install.mjs "/path/to/your/obsidian-vault"
# or on macOS/Linux:
./install.sh "/path/to/your/obsidian-vault"
```

## Modes (Command Palette)

1. **`Graph Search: Quick search (by idea)`** — Fast keyboard modal for instant jump-to-section.
2. **`Graph Search: Open Search Tab (List + Preview)`** — Full tab with Hybrid RRF results on the left and a live rendered Markdown preview with highlighted matches on the right (plus 1-click **Open in Editor**).
3. **`Graph Search: Open Graph Mode (Graph + Preview)`** — Interactive pan/zoom SVG graph on the left (Query → Semantic Match nodes → Link/Tag Neighbor nodes) where clicking any node previews it with highlights in the main panel and double-clicking opens it in the editor.

## Recommended Local Model Setup (Optional)

```sh
ollama pull nomic-embed-text
```

## Roadmap

- **Lazy-load + Packed `Float32Array` Binary Sidecar:** Defer index loading until first search and store dense vectors as compact 32-bit floats (`~12 MB` for 1,000 notes) instead of JSON arrays.
- **Faster Large-Vault Indexing:** Cross-file chunk batching, live progress + resumable checkpoints, and silent incremental refresh of edited notes on search.
- **Pluggable External Vector DB Backends:** Optional **Qdrant** (local/cloud REST API with native Hybrid RRF and ~0 MB Obsidian RAM) and **Pinecone** drivers via Settings for 5k+ note vaults.
