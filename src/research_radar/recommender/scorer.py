"""Multi-signal affinity scorer: Core + Recent Momentum + Cross-Field Bridge - Drop Penalty."""

from __future__ import annotations

import math
from datetime import datetime, timezone

from research_radar.config import TopicsFileConfig
from research_radar.models import AffinityScore, Paper
from research_radar.recommender.embeddings import cosine_similarity, embed_text
from research_radar.recommender.index import EmbeddingIndex, IndexedItem
from research_radar.sources.aggregator import heuristic_score


def _days_since(iso_ts: str, now: datetime) -> float:
    try:
        dt = datetime.fromisoformat(iso_ts)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = (now - dt).total_seconds() / 86400.0
        return max(0.0, delta)
    except ValueError:
        return 365.0


def _paper_text(paper: Paper) -> str:
    return f"{paper.title} {paper.title} {paper.abstract}"


def score_paper(
    paper: Paper,
    items: list[IndexedItem],
    topics_config: TopicsFileConfig,
    *,
    provider: str | None = None,
    now: datetime | None = None,
) -> AffinityScore:
    """Compute interpretable Core, Recent Momentum, Bridge, and Drop Penalty scores."""
    rec_cfg = topics_config.recommender
    chosen_provider = (provider or rec_cfg.embedding_provider).lower()
    current_time = now or datetime.now(timezone.utc)
    half_life = max(1.0, rec_cfg.recency_half_life_days)

    p_vec = embed_text(
        _paper_text(paper),
        provider=chosen_provider,
        gemini_model=rec_cfg.gemini_embedding_model,
    )

    positives = [it for it in items if it.kind != "dropped"]
    negatives = [it for it in items if it.kind == "dropped"]

    if not positives:
        base = heuristic_score(paper, topics_config)
        return AffinityScore(
            core_affinity=base,
            composite_score=base,
            suggested_cue_type="bridge" if len(paper.matched_topics) >= 2 else "core",
            suggested_cue_reason=f"Matched {', '.join(paper.matched_topics) or 'query'}",
        )

    # 1. Core affinity (top-3 weighted positive matches) & per-cluster max similarity
    weighted_sims: list[float] = []
    cluster_best: dict[str, float] = {}
    recent_best_score = 0.0
    closest_recent_note: str | None = None
    closest_any_note: str | None = None
    closest_any_sim = 0.0

    for item in positives:
        sim = cosine_similarity(p_vec, item.vector)
        if sim <= 0.0:
            continue

        # Normalize weight into a bounded boost factor (1.0 .. 1.6)
        w_factor = min(1.6, 0.8 + 0.25 * item.weight)
        weighted_sims.append(min(1.0, sim * w_factor))

        if sim > cluster_best.get(item.cluster, 0.0):
            cluster_best[item.cluster] = sim

        # Track personal notes (excluding generic topic_profile) for readable cues
        if item.kind != "topic_profile":
            if sim > closest_any_sim:
                closest_any_sim = sim
                closest_any_note = item.title

            days_old = _days_since(item.updated_at, current_time)
            decay = math.exp(-math.log(2.0) * days_old / half_life)
            momentum = min(1.0, sim * w_factor * decay)
            if momentum > recent_best_score:
                recent_best_score = momentum
                closest_recent_note = item.title

    weighted_sims.sort(reverse=True)
    core_affinity = (
        sum(weighted_sims[:3]) / len(weighted_sims[:3]) if weighted_sims else 0.0
    )

    # 2. Cross-field bridge score: meaningful similarity across >= 2 distinct clusters
    sorted_clusters = sorted(cluster_best.items(), key=lambda kv: kv[1], reverse=True)
    bridge_clusters: list[str] = []
    bridge_score = 0.0
    if len(sorted_clusters) >= 2:
        (c1, s1), (c2, s2) = sorted_clusters[0], sorted_clusters[1]
        if s2 >= 0.08:
            # Geometric mean rewards strong balance across two distinct fields
            bridge_score = min(1.0, math.sqrt(s1 * s2) * 1.4)
            bridge_clusters = [c1, c2]
    elif len(paper.matched_topics) >= 2:
        bridge_score = 0.45
        bridge_clusters = paper.matched_topics[:2]

    # 3. Anti-hype drop penalty: max similarity to previously dropped papers
    drop_penalty = max((cosine_similarity(p_vec, neg.vector) for neg in negatives), default=0.0)

    # 4. Composite score combining learned affinity + light heuristic venue prior - drop penalty
    prior = heuristic_score(paper, topics_config)
    raw_composite = (
        0.40 * core_affinity
        + 0.30 * recent_best_score
        + 0.20 * bridge_score
        + 0.10 * prior
        - rec_cfg.drop_penalty_weight * drop_penalty
    )
    composite = round(max(0.0, min(1.0, raw_composite)), 4)

    # 5. Choose the clearest human-readable decision cue
    if recent_best_score >= 0.18 and recent_best_score >= bridge_score and closest_recent_note:
        cue_type = "recent"
        cue_reason = f"Closely linked to recent note [[{closest_recent_note}]]"
    elif bridge_score >= 0.15 and len(bridge_clusters) >= 2:
        cue_type = "bridge"
        cue_reason = f"Cross-field bridge: {bridge_clusters[0]} × {bridge_clusters[1]}"
    elif core_affinity >= 0.12 and closest_any_note:
        cue_type = "core"
        cue_reason = f"Aligns with your vault note [[{closest_any_note}]]"
    else:
        cue_type = "core" if paper.matched_topics else "wildcard"
        cue_reason = (
            f"Matches {', '.join(paper.matched_topics)} ({paper.venue or paper.source})"
            if paper.matched_topics
            else f"High-signal discovery ({paper.venue or paper.source})"
        )

    return AffinityScore(
        core_affinity=round(core_affinity, 4),
        recent_momentum=round(recent_best_score, 4),
        bridge_score=round(bridge_score, 4),
        drop_penalty=round(drop_penalty, 4),
        composite_score=composite,
        suggested_cue_type=cue_type,
        suggested_cue_reason=cue_reason,
        closest_note=closest_recent_note or closest_any_note,
        bridge_clusters=bridge_clusters,
    )


def rank_papers(
    papers: list[Paper],
    index: EmbeddingIndex,
    topics_config: TopicsFileConfig,
    *,
    provider: str | None = None,
    now: datetime | None = None,
) -> list[tuple[Paper, AffinityScore]]:
    """Score and rank candidate papers using the persisted embeddings index."""
    chosen_provider = (provider or topics_config.recommender.embedding_provider).lower()
    items = index.list_items(provider=chosen_provider)
    scored = [
        (p, score_paper(p, items, topics_config, provider=chosen_provider, now=now))
        for p in papers
    ]
    scored.sort(key=lambda pair: pair[1].composite_score, reverse=True)
    return scored
