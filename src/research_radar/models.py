"""Core domain models for papers, curation picks, and funnel state."""

from __future__ import annotations

from datetime import date
from enum import StrEnum
from typing import Optional

from pydantic import BaseModel, Field


class FunnelStage(StrEnum):
    RADAR = "radar"
    SKIM = "skim"
    DEEP = "deep"
    BUILD = "build"
    DROPPED = "dropped"


class Paper(BaseModel):
    """Canonical representation of an academic paper across sources."""

    paper_id: str = Field(..., description="Stable deduplication ID (DOI, arXiv ID, or source ID)")
    title: str
    authors: list[str] = Field(default_factory=list)
    abstract: str = ""
    published_date: Optional[date] = None
    venue: Optional[str] = None
    url: str = ""
    pdf_url: Optional[str] = None
    doi: Optional[str] = None
    arxiv_id: Optional[str] = None
    source: str = "unknown"
    citation_count: int = 0
    matched_topics: list[str] = Field(default_factory=list)
    is_open_access: bool = False

    def short_authors(self, limit: int = 3) -> str:
        if not self.authors:
            return "Unknown"
        if len(self.authors) <= limit:
            return ", ".join(self.authors)
        return ", ".join(self.authors[:limit]) + " et al."


class CuratedPick(BaseModel):
    """A single Room 1 Radar recommendation with low-cognitive-load cues."""

    paper: Paper
    hook: str = Field(..., description="1-2 sentence hook explaining why this paper is interesting")
    cue_type: str = Field(
        default="core",
        description="Decision cue: 'recent' | 'bridge' | 'core' | 'wildcard'",
    )
    cue_reason: str = Field(
        default="",
        description="Short one-line reason why this surfaced",
    )
    bridge: Optional[str] = Field(
        default=None,
        description="Optional cross-disciplinary connection across the user's fields",
    )
    relevance_score: float = Field(default=0.0, ge=0.0, le=1.0)


class SkimSheet(BaseModel):
    """Just-in-time Stage 1 structured 5-minute skim for a promoted paper."""

    core_claim: str
    method: list[str] = Field(default_factory=list)
    key_evidence: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    why_it_matters: str = ""
    open_questions: list[str] = Field(default_factory=list)
    used_full_text: bool = False
    pdf_local_path: Optional[str] = None


class AffinityScore(BaseModel):
    """Interpretable multi-signal affinity breakdown for Room 1 decision-making."""

    core_affinity: float = Field(default=0.0, ge=0.0, le=1.0)
    recent_momentum: float = Field(default=0.0, ge=0.0, le=1.0)
    bridge_score: float = Field(default=0.0, ge=0.0, le=1.0)
    drop_penalty: float = Field(default=0.0, ge=0.0, le=1.0)
    composite_score: float = Field(default=0.0, ge=0.0, le=1.0)
    suggested_cue_type: str = "core"
    suggested_cue_reason: str = ""
    closest_note: Optional[str] = None
    bridge_clusters: list[str] = Field(default_factory=list)


class LLMCallMetrics(BaseModel):
    """Per-call LLM token and latency telemetry persisted in radar.db."""

    operation: str
    provider: str
    model: str = ""
    status: str = "success"  # "success" | "error" | "fallback"
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    cache_read_tokens: int = 0
    total_tokens: int = 0
    estimated: bool = False
    duration_ms: int = 0
    context_label: str = ""
    error_message: Optional[str] = None
    created_at: Optional[str] = None
