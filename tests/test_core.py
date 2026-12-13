"""Unit tests for config, deduplication, store, curation, and Radar rendering."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from research_radar.config import TopicsFileConfig, VaultConfig, load_topics_config
from research_radar.llm.curator import curate_candidates
from research_radar.models import FunnelStage, Paper
from research_radar.obsidian.radar_note import render_radar_markdown, write_radar_note
from research_radar.sources.aggregator import deduplicate_papers
from research_radar.store import RadarStore


def _sample_papers() -> list[Paper]:
    return [
        Paper(
            paper_id="doi:10.1000/test-1",
            title="Working Memory Scaffolding in Reasoning Transformers",
            authors=["Alice Smith", "Bob Chen", "Cara Patel", "Dan Lee"],
            abstract=(
                "We study how explicit working-memory bottlenecks improve multi-step reasoning "
                "in language models and parallel cognitive load theory in human learners."
            ),
            published_date=date(2026, 12, 10),
            venue="NeurIPS",
            url="https://doi.org/10.1000/test-1",
            pdf_url="https://arxiv.org/pdf/2612.00001.pdf",
            doi="10.1000/test-1",
            source="openalex",
            matched_topics=["ai", "learning_sciences"],
            is_open_access=True,
        ),
        Paper(
            paper_id="arxiv:2612.00001",
            title="Working Memory Scaffolding in Reasoning Transformers!",
            authors=["Alice Smith", "Bob Chen"],
            abstract="Short duplicate abstract.",
            published_date=date(2026, 12, 9),
            venue="arXiv (cs.AI)",
            url="https://arxiv.org/abs/2612.00001",
            pdf_url="https://arxiv.org/pdf/2612.00001.pdf",
            arxiv_id="2612.00001",
            source="arxiv",
            matched_topics=["psychology"],
            is_open_access=True,
        ),
    ]


def test_default_topics_config_loads() -> None:
    cfg = load_topics_config()
    assert isinstance(cfg, TopicsFileConfig)
    assert {"ai", "psychology", "learning_sciences", "physics"}.issubset(cfg.topics.keys())


def test_deduplicate_merges_topics_and_prefers_non_arxiv_venue() -> None:
    merged = deduplicate_papers(_sample_papers())
    assert len(merged) == 1
    paper = merged[0]
    assert paper.venue == "NeurIPS"
    assert set(paper.matched_topics) == {"ai", "learning_sciences", "psychology"}
    assert paper.arxiv_id == "2612.00001"


def test_deterministic_curation_and_radar_render(tmp_path: Path) -> None:
    cfg = load_topics_config()
    deduped = deduplicate_papers(_sample_papers())
    picks, provider = curate_candidates(deduped, cfg, provider="none", max_picks=3)
    assert provider == "none"
    assert len(picks) == 1
    assert picks[0].cue_type == "bridge"

    md = render_radar_markdown(picks, run_date=date(2026, 12, 13), expire_days=7)
    assert "Research Radar — 2026-12-13" in md
    assert "expires: 2026-12-20" in md
    assert "[!multi-callout]" in md
    assert "[!abstract]- Peel open abstract" in md
    assert "Promote to Skim" in md
    assert "Push to NotebookLM" in md
    assert "[PDF](" not in md

    vcfg = VaultConfig(vault_path=tmp_path)
    out = write_radar_note(picks, vcfg, run_date=date(2026, 12, 13))
    assert out.exists()
    assert out == tmp_path / "Research" / "Radar" / "2026-12-13.md"


def test_sqlite_store_dedup_and_stage_transitions(tmp_path: Path) -> None:
    db = tmp_path / "radar.db"
    paper = deduplicate_papers(_sample_papers())[0]
    with RadarStore(db) as store:
        assert store.upsert_paper(paper) is True
        assert store.upsert_paper(paper) is False
        assert paper.paper_id in store.seen_paper_ids()
        store.set_stage(paper.paper_id, FunnelStage.SKIM, note="Promoted from Radar")
        store.set_stage(paper.paper_id, FunnelStage.DROPPED, note="Too incremental")
        store.record_radar_run("2026-12-13", [paper.paper_id], "/tmp/2026-12-13.md")
