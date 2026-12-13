"""Pluggable candidate curation: Antigravity CLI (`agy`), Gemini API, or deterministic fallback."""

from __future__ import annotations

import json
import re
from typing import Any

from research_radar.config import TopicsFileConfig
from research_radar.llm.telemetry import TelemetrySink, call_agy_prompt, call_gemini_prompt
from research_radar.models import AffinityScore, CuratedPick, Paper
from research_radar.sources.aggregator import heuristic_score


def _build_curation_prompt(
    candidates: list[Paper],
    config: TopicsFileConfig,
    max_picks: int,
    affinity_map: dict[str, AffinityScore] | None = None,
) -> str:
    items = []
    for idx, p in enumerate(candidates):
        entry: dict[str, Any] = {
            "index": idx,
            "paper_id": p.paper_id,
            "title": p.title,
            "venue": p.venue or "Unknown",
            "published_date": p.published_date.isoformat() if p.published_date else None,
            "matched_topics": p.matched_topics,
            "abstract": p.abstract[:500],
        }
        if affinity_map and p.paper_id in affinity_map:
            aff = affinity_map[p.paper_id]
            entry["affinity"] = {
                "composite": aff.composite_score,
                "core": aff.core_affinity,
                "recent_momentum": aff.recent_momentum,
                "bridge": aff.bridge_score,
                "drop_penalty": aff.drop_penalty,
                "closest_vault_note": aff.closest_note,
                "bridge_clusters": aff.bridge_clusters,
            }
        items.append(entry)

    cross_themes = "\n".join(f"- {t}" for t in config.cross_disciplinary_interests) or "- None specified"

    return f"""You are a ruthless, low-cognitive-load research curator.
The reader has only 5-10 minutes per day and hates hype, incremental slop, and filler.

Select at most {max_picks} genuinely interesting papers from the candidate list below.
If fewer than {max_picks} are truly worth reading, return fewer.
When `affinity` signals are present, favor high `recent_momentum` (mentioning `[[closest_vault_note]]` when genuinely relevant), strong `bridge` scores, and avoid papers with high `drop_penalty` (similar to papers the user previously dropped).

Cross-disciplinary themes the reader loves:
{cross_themes}

Return ONLY valid JSON matching this exact schema (no markdown fences, no prose):
{{
  "picks": [
    {{
      "index": 0,
      "hook": "1-2 crisp sentences explaining what is actually surprising, novel, or useful.",
      "cue_type": "core | bridge | recent | wildcard",
      "cue_reason": "Short 5-10 word reason why this surfaced.",
      "bridge": "Optional 1-sentence cross-disciplinary connection, or null.",
      "relevance_score": 0.85
    }}
  ]
}}

Candidates:
{json.dumps(items, ensure_ascii=False)}
"""


def _extract_json_block(raw: str) -> dict[str, Any]:
    raw = raw.strip()
    fence_match = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, flags=re.DOTALL)
    if fence_match:
        raw = fence_match.group(1)
    else:
        start = raw.find("{")
        end = raw.rfind("}")
        if start != -1 and end != -1 and end > start:
            raw = raw[start : end + 1]
    return json.loads(raw)


def _picks_from_llm_json(
    data: dict[str, Any], candidates: list[Paper], max_picks: int
) -> list[CuratedPick]:
    picks: list[CuratedPick] = []
    seen_indices: set[int] = set()
    for item in data.get("picks") or []:
        idx = item.get("index")
        if not isinstance(idx, int) or idx < 0 or idx >= len(candidates) or idx in seen_indices:
            continue
        seen_indices.add(idx)
        cue_type = str(item.get("cue_type") or "core").lower()
        if cue_type not in {"core", "bridge", "recent", "wildcard"}:
            cue_type = "core"
        score = float(item.get("relevance_score", 0.7))
        score = max(0.0, min(1.0, score))
        picks.append(
            CuratedPick(
                paper=candidates[idx],
                hook=str(item.get("hook") or "").strip() or candidates[idx].abstract[:240],
                cue_type=cue_type,
                cue_reason=str(item.get("cue_reason") or "").strip(),
                bridge=item.get("bridge") or None,
                relevance_score=score,
            )
        )
        if len(picks) >= max_picks:
            break
    return picks


def _curate_deterministic(
    candidates: list[Paper],
    config: TopicsFileConfig,
    max_picks: int,
    affinity_map: dict[str, AffinityScore] | None = None,
) -> list[CuratedPick]:
    picks: list[CuratedPick] = []
    for paper in candidates[:max_picks]:
        aff = affinity_map.get(paper.paper_id) if affinity_map else None
        if aff is not None:
            score = aff.composite_score
            cue_type = aff.suggested_cue_type
            cue_reason = aff.suggested_cue_reason
            bridge = (
                f"Connects {aff.bridge_clusters[0]} × {aff.bridge_clusters[1]}"
                if len(aff.bridge_clusters) >= 2
                else None
            )
        else:
            score = heuristic_score(paper, config)
            is_bridge = len(paper.matched_topics) >= 2
            cue_type = "bridge" if is_bridge else "core"
            cue_reason = (
                f"Spans {', '.join(paper.matched_topics)}"
                if is_bridge
                else f"Matched {', '.join(paper.matched_topics) or 'search'} ({paper.venue or paper.source})"
            )
            bridge = None

        first_sentences = re.split(r"(?<=[.!?])\s+", paper.abstract.strip())
        hook = " ".join(first_sentences[:2])[:320] if paper.abstract else "No abstract available."
        picks.append(
            CuratedPick(
                paper=paper,
                hook=hook,
                cue_type=cue_type,
                cue_reason=cue_reason,
                bridge=bridge,
                relevance_score=score,
            )
        )
    return picks


def _curate_with_gemini(
    candidates: list[Paper],
    config: TopicsFileConfig,
    max_picks: int,
    affinity_map: dict[str, AffinityScore] | None = None,
    telemetry_sink: TelemetrySink | None = None,
) -> list[CuratedPick]:
    prompt = _build_curation_prompt(candidates, config, max_picks, affinity_map=affinity_map)
    text, _ = call_gemini_prompt(
        prompt,
        model=config.radar.gemini_model,
        operation="curate_radar",
        context_label=f"{len(candidates)} candidates -> max {max_picks}",
        sink=telemetry_sink,
    )
    parsed = _extract_json_block(text)
    return _picks_from_llm_json(parsed, candidates, max_picks)


def _curate_with_agy(
    candidates: list[Paper],
    config: TopicsFileConfig,
    max_picks: int,
    affinity_map: dict[str, AffinityScore] | None = None,
    telemetry_sink: TelemetrySink | None = None,
) -> list[CuratedPick]:
    prompt = _build_curation_prompt(candidates, config, max_picks, affinity_map=affinity_map)
    text, _ = call_agy_prompt(
        prompt,
        operation="curate_radar",
        context_label=f"{len(candidates)} candidates -> max {max_picks}",
        sink=telemetry_sink,
    )
    parsed = _extract_json_block(text)
    return _picks_from_llm_json(parsed, candidates, max_picks)


def curate_candidates(
    candidates: list[Paper],
    config: TopicsFileConfig,
    *,
    provider: str | None = None,
    max_picks: int | None = None,
    max_candidates_for_llm: int = 18,
    affinity_map: dict[str, AffinityScore] | None = None,
    telemetry_sink: TelemetrySink | None = None,
) -> tuple[list[CuratedPick], str]:
    """Curate top candidates using the configured provider, with graceful fallback.

    Returns (picks, provider_used).
    """
    if not candidates:
        return [], "none"

    limit = max_picks if max_picks is not None else config.radar.max_daily_picks
    chosen_provider = (provider or config.radar.curator_provider).lower()
    shortlist = candidates[:max_candidates_for_llm]

    if chosen_provider == "none":
        return _curate_deterministic(shortlist, config, limit, affinity_map=affinity_map), "none"

    try:
        if chosen_provider == "gemini":
            return (
                _curate_with_gemini(
                    shortlist, config, limit, affinity_map=affinity_map, telemetry_sink=telemetry_sink
                ),
                "gemini",
            )
        if chosen_provider == "agy":
            return (
                _curate_with_agy(
                    shortlist, config, limit, affinity_map=affinity_map, telemetry_sink=telemetry_sink
                ),
                "agy",
            )
    except Exception as exc:
        fallback = _curate_deterministic(shortlist, config, limit, affinity_map=affinity_map)
        return fallback, f"fallback ({chosen_provider} unavailable: {exc})"

    return _curate_deterministic(shortlist, config, limit, affinity_map=affinity_map), "none"
