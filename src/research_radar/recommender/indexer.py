"""Incremental vault, Room 2 funnel, and topic indexer for the affinity recommender."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from research_radar.config import TopicsFileConfig, VaultConfig
from research_radar.models import FunnelStage
from research_radar.obsidian.frontmatter import split_frontmatter
from research_radar.recommender.embeddings import embed_text
from research_radar.recommender.index import EmbeddingIndex, text_hash
from research_radar.store import RadarStore


@dataclass
class IndexStats:
    indexed: int = 0
    reused: int = 0
    pruned: int = 0
    total: int = 0


def _mtime_iso(path: Path) -> str:
    ts = path.stat().st_mtime
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def _upsert_if_changed(
    index: EmbeddingIndex,
    stats: IndexStats,
    valid_ids: set[str],
    *,
    item_id: str,
    kind: str,
    title: str,
    cluster: str,
    weight: float,
    updated_at: str,
    text: str,
    provider: str,
    gemini_model: str,
) -> None:
    valid_ids.add(item_id)
    h = text_hash(f"{title}\n{text}\n{kind}\n{weight}")
    if index.get_hash(item_id, provider) == h:
        stats.reused += 1
        return
    vec = embed_text(f"{title} {title} {text}", provider=provider, gemini_model=gemini_model)
    index.upsert(
        item_id=item_id,
        kind=kind,
        title=title,
        cluster=cluster,
        weight=weight,
        updated_at=updated_at,
        provider=provider,
        content_hash=h,
        vector=vec,
    )
    stats.indexed += 1


def rebuild_index(
    vault_config: VaultConfig,
    topics_config: TopicsFileConfig,
    store: RadarStore,
    index: EmbeddingIndex,
    *,
    provider: str | None = None,
) -> IndexStats:
    """Index topics, Room 2 notes (Skim/Deep/Build), configured vault folders, and Dropped papers."""
    rec_cfg = topics_config.recommender
    chosen_provider = (provider or rec_cfg.embedding_provider).lower()
    gemini_model = rec_cfg.gemini_embedding_model
    fm_cfg = vault_config.frontmatter
    statuses = fm_cfg.statuses

    stats = IndexStats()
    valid_ids: set[str] = set()
    now_iso = datetime.now(timezone.utc).isoformat()

    # 1. Cold-start topic profiles from topics.yaml
    for key, topic in topics_config.topics.items():
        if not topic.enabled:
            continue
        profile_text = " ".join([topic.name, *topic.queries, *topic.preferred_venues])
        _upsert_if_changed(
            index,
            stats,
            valid_ids,
            item_id=f"topic:{key}",
            kind="topic_profile",
            title=topic.name,
            cluster=key,
            weight=0.75,
            updated_at=now_iso,
            text=profile_text,
            provider=chosen_provider,
            gemini_model=gemini_model,
        )

    # 2. Room 2 Library notes (Stage 2 Deep = weight 2.0, Stage 3 Build = weight 3.0)
    library_dir = vault_config.resolve_folder("library")
    if library_dir.exists():
        for md_path in sorted(library_dir.rglob("*.md")):
            raw = md_path.read_text(encoding="utf-8", errors="ignore")
            fm, body = split_frontmatter(raw)
            status = str(fm.get(fm_cfg.status_field) or "").strip().lower()
            kind = "library_build" if status == statuses.build.lower() else "library_deep"
            weight = 3.0 if kind == "library_build" else 2.0
            title = str(fm.get("title") or md_path.stem)
            topics = fm.get(fm_cfg.topics_field) or []
            cluster = str(topics[0]) if isinstance(topics, list) and topics else "library"
            _upsert_if_changed(
                index,
                stats,
                valid_ids,
                item_id=f"library:{md_path.relative_to(vault_config.vault_path.expanduser())}",
                kind=kind,
                title=title,
                cluster=cluster,
                weight=weight,
                updated_at=_mtime_iso(md_path),
                text=body[:6000],
                provider=chosen_provider,
                gemini_model=gemini_model,
            )

    # 3. Room 2 Skim Queue notes (Stage 1 = weight 1.0)
    skim_dir = vault_config.resolve_folder("skim")
    if skim_dir.exists():
        for md_path in sorted(skim_dir.rglob("*.md")):
            raw = md_path.read_text(encoding="utf-8", errors="ignore")
            fm, body = split_frontmatter(raw)
            title = str(fm.get("title") or md_path.stem)
            topics = fm.get(fm_cfg.topics_field) or []
            cluster = str(topics[0]) if isinstance(topics, list) and topics else "skim"
            _upsert_if_changed(
                index,
                stats,
                valid_ids,
                item_id=f"skim:{md_path.relative_to(vault_config.vault_path.expanduser())}",
                kind="skim",
                title=title,
                cluster=cluster,
                weight=1.0,
                updated_at=_mtime_iso(md_path),
                text=body[:4000],
                provider=chosen_provider,
                gemini_model=gemini_model,
            )

    # 4. User's existing Obsidian interest_source_folders (weight 1.6, mtime drives Recent Momentum!)
    vault_root = vault_config.vault_path.expanduser()
    for rel_folder in vault_config.interest_source_folders:
        folder = vault_root / rel_folder
        if not folder.exists():
            continue
        for md_path in sorted(folder.rglob("*.md")):
            if any(part.startswith(".") for part in md_path.relative_to(vault_root).parts):
                continue
            raw = md_path.read_text(encoding="utf-8", errors="ignore")
            fm, body = split_frontmatter(raw)
            title = str(fm.get("title") or md_path.stem)
            cluster = Path(rel_folder).name.lower()
            _upsert_if_changed(
                index,
                stats,
                valid_ids,
                item_id=f"vault:{md_path.relative_to(vault_root)}",
                kind="vault_note",
                title=title,
                cluster=cluster,
                weight=1.6,
                updated_at=_mtime_iso(md_path),
                text=body[:5000],
                provider=chosen_provider,
                gemini_model=gemini_model,
            )

    # 5. Dropped papers from SQLite store (negative anti-hype training signal)
    for dropped_paper in store.list_by_stage(FunnelStage.DROPPED):
        _upsert_if_changed(
            index,
            stats,
            valid_ids,
            item_id=f"dropped:{dropped_paper.paper_id}",
            kind="dropped",
            title=dropped_paper.title,
            cluster="dropped",
            weight=1.0,
            updated_at=now_iso,
            text=dropped_paper.abstract[:3000],
            provider=chosen_provider,
            gemini_model=gemini_model,
        )

    stats.pruned = index.prune_missing(valid_ids)
    stats.total = index.count()
    return stats
