"""Just-in-time Stage 1 Skim sheet generation using agy, Gemini API, or deterministic fallback."""

from __future__ import annotations

import re
from typing import Any

from research_radar.config import TopicsFileConfig
from research_radar.llm.curator import _extract_json_block
from research_radar.llm.telemetry import TelemetrySink, call_agy_prompt, call_gemini_prompt
from research_radar.models import Paper, SkimSheet


def _build_skim_prompt(
    paper: Paper,
    config: TopicsFileConfig,
    full_text: str | None = None,
) -> str:
    cross_themes = "\n".join(f"- {t}" for t in config.cross_disciplinary_interests) or "- General"
    source_material = (
        f"EXTRACTED PAPER TEXT:\n{full_text[:14000]}"
        if full_text
        else f"ABSTRACT (full text unavailable / paywalled):\n{paper.abstract}"
    )

    return f"""You are helping a time-constrained researcher triage a paper in Stage 1 (a 5-minute skim).
Your job is NOT to hype the paper — be candid about limitations so the researcher can confidently DROP it if it lacks substance, or advance it to Deep Study if it's genuinely valuable.

Reader's cross-disciplinary themes:
{cross_themes}

Paper metadata:
- Title: {paper.title}
- Authors: {paper.short_authors(5)}
- Venue: {paper.venue or paper.source}
- Published: {paper.published_date.isoformat() if paper.published_date else 'unknown'}
- Topics: {', '.join(paper.matched_topics) or 'general'}

{source_material}

Return ONLY valid JSON matching this exact schema (no markdown fences, no extra prose):
{{
  "core_claim": "2-3 crisp sentences capturing the central claim or contribution.",
  "method": ["3-4 short bullets explaining how they did it in plain English"],
  "key_evidence": ["3-4 short bullets with the main empirical/theoretical results"],
  "limitations": ["2-3 candid bullets on weaknesses, assumptions, or reasons this might not generalize"],
  "why_it_matters": "1-2 sentences on why this might matter to the reader or connect across fields.",
  "open_questions": ["2-3 concrete questions worth checking if advancing to Deep Study"]
}}
"""


def _skim_from_json(
    data: dict[str, Any],
    *,
    used_full_text: bool,
    pdf_local_path: str | None,
) -> SkimSheet:
    def _str_list(key: str) -> list[str]:
        val = data.get(key)
        if not isinstance(val, list):
            return []
        return [str(x).strip() for x in val if str(x).strip()]

    return SkimSheet(
        core_claim=str(data.get("core_claim") or "").strip() or "No summary generated.",
        method=_str_list("method"),
        key_evidence=_str_list("key_evidence"),
        limitations=_str_list("limitations"),
        why_it_matters=str(data.get("why_it_matters") or "").strip(),
        open_questions=_str_list("open_questions"),
        used_full_text=used_full_text,
        pdf_local_path=pdf_local_path,
    )


def _skim_deterministic(
    paper: Paper,
    *,
    used_full_text: bool,
    pdf_local_path: str | None,
) -> SkimSheet:
    sentences = re.split(r"(?<=[.!?])\s+", paper.abstract.strip()) if paper.abstract else []
    core = " ".join(sentences[:3]) if sentences else "Abstract unavailable; inspect source link."
    return SkimSheet(
        core_claim=core,
        method=["Review the paper's methodology section directly (deterministic skim mode)."],
        key_evidence=[s for s in sentences[3:6] if s] or ["Inspect results section in paper."],
        limitations=["Full critical review pending LLM skim or manual read."],
        why_it_matters=f"Matched topics: {', '.join(paper.matched_topics) or 'ad-hoc search'}.",
        open_questions=[
            "Do the empirical results actually support the headline claim?",
            "Does this connect to any active project or evergreen note?",
        ],
        used_full_text=used_full_text,
        pdf_local_path=pdf_local_path,
    )


def generate_skim_sheet(
    paper: Paper,
    config: TopicsFileConfig,
    *,
    full_text: str | None = None,
    pdf_local_path: str | None = None,
    provider: str | None = None,
    telemetry_sink: TelemetrySink | None = None,
) -> tuple[SkimSheet, str]:
    """Generate a structured 5-minute SkimSheet for a promoted paper."""
    used_full = bool(full_text and len(full_text.strip()) > 300)
    chosen = (provider or config.radar.curator_provider).lower()

    if chosen == "none":
        return _skim_deterministic(paper, used_full_text=used_full, pdf_local_path=pdf_local_path), "none"

    prompt = _build_skim_prompt(paper, config, full_text if used_full else None)
    try:
        if chosen == "gemini":
            text, _ = call_gemini_prompt(
                prompt,
                model=config.radar.gemini_model,
                operation="generate_skim",
                context_label=paper.paper_id,
                sink=telemetry_sink,
            )
            parsed = _extract_json_block(text)
            return _skim_from_json(parsed, used_full_text=used_full, pdf_local_path=pdf_local_path), "gemini"
        if chosen == "agy":
            text, _ = call_agy_prompt(
                prompt,
                operation="generate_skim",
                context_label=paper.paper_id,
                sink=telemetry_sink,
            )
            parsed = _extract_json_block(text)
            return _skim_from_json(parsed, used_full_text=used_full, pdf_local_path=pdf_local_path), "agy"
    except Exception as exc:
        sheet = _skim_deterministic(paper, used_full_text=used_full, pdf_local_path=pdf_local_path)
        return sheet, f"fallback ({chosen} unavailable: {exc})"

    return _skim_deterministic(paper, used_full_text=used_full, pdf_local_path=pdf_local_path), "none"
