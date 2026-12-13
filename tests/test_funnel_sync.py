"""Tests for Phase 2: progressive-depth funnel sync, status transitions, and auto-aging."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from research_radar.config import VaultConfig, load_topics_config
from research_radar.llm.curator import curate_candidates
from research_radar.models import FunnelStage, Paper
from research_radar.obsidian.frontmatter import (
    render_note_with_frontmatter,
    split_frontmatter,
)
from research_radar.obsidian.radar_note import write_radar_note
from research_radar.obsidian.sync import sync_vault
from research_radar.store import RadarStore


def _make_paper(idx: int, title: str) -> Paper:
    return Paper(
        paper_id=f"arxiv:2612.0000{idx}",
        title=title,
        authors=["Alice Smith", "Bob Chen"],
        abstract=(
            "This study investigates how structured memory scaffolds reduce cognitive load. "
            "Experiments across 400 participants show significant gains in transfer tasks. "
            "Limitations include short retention horizons."
        ),
        published_date=date(2026, 12, 10),
        venue="NeurIPS",
        url=f"https://arxiv.org/abs/2612.0000{idx}",
        pdf_url=f"https://arxiv.org/pdf/2612.0000{idx}.pdf",
        arxiv_id=f"2612.0000{idx}",
        source="arxiv",
        matched_topics=["ai", "learning_sciences"],
        is_open_access=True,
    )


def test_full_progressive_depth_lifecycle(tmp_path: Path) -> None:
    vcfg = VaultConfig(vault_path=tmp_path)
    tcfg = load_topics_config()
    p1 = _make_paper(1, "Memory Scaffolds for Reasoning")
    p2 = _make_paper(2, "Hype Benchmark Without Substance")

    picks, _ = curate_candidates([p1, p2], tcfg, provider="none", max_picks=2)
    day0 = date(2026, 12, 13)
    radar_path = write_radar_note(picks, vcfg, run_date=day0)

    with RadarStore(tmp_path / "radar.db") as store:
        for p in (p1, p2):
            store.upsert_paper(p, stage=FunnelStage.RADAR)

        # User checks off both papers in Room 1 Radar (and requests NotebookLM on p1)
        radar_text = radar_path.read_text(encoding="utf-8")
        radar_text = radar_text.replace(
            f"- [ ] Promote to Skim <!-- radar:promote:{p1.paper_id} -->",
            f"- [x] Promote to Skim <!-- radar:promote:{p1.paper_id} -->",
        ).replace(
            f"- [ ] Promote to Skim <!-- radar:promote:{p2.paper_id} -->",
            f"- [X] Promote to Skim <!-- radar:promote:{p2.paper_id} -->",
        ).replace(
            f"- [ ] Push to NotebookLM <!-- radar:notebooklm:{p1.paper_id} -->",
            f"- [x] Push to NotebookLM <!-- radar:notebooklm:{p1.paper_id} -->",
        )
        radar_path.write_text(radar_text, encoding="utf-8")

        # Sync 1: Room 1 -> Stage 1 Skim
        rep1 = sync_vault(
            vcfg, tcfg, store, provider="none", fetch_pdf=False, today=day0
        )
        assert len(rep1.promoted_to_skim) == 2
        assert rep1.notebooklm_requested == [p1.paper_id]
        assert store.get_stage(p1.paper_id) == FunnelStage.SKIM
        assert store.get_stage(p2.paper_id) == FunnelStage.SKIM

        # Idempotency check: running sync again does not re-promote
        rep_idem = sync_vault(
            vcfg, tcfg, store, provider="none", fetch_pdf=False, today=day0
        )
        assert len(rep_idem.promoted_to_skim) == 0

        # User reads Skim notes: adds personal note to p1 and sets status -> deep; drops p2
        skim_files = {p.name: p for p in vcfg.resolve_folder("skim").glob("*.md")}
        assert len(skim_files) == 2

        for path in skim_files.values():
            fm, body = split_frontmatter(path.read_text(encoding="utf-8"))
            if fm["paper_id"] == p1.paper_id:
                fm["research_status"] = "deep"
                body = body + "\nMy personal insight: connects to [[Working Memory]].\n"
                path.write_text(render_note_with_frontmatter(fm, body), encoding="utf-8")
            else:
                fm["research_status"] = "dropped"
                path.write_text(render_note_with_frontmatter(fm, body), encoding="utf-8")

        # Sync 2: p1 -> Library (Deep), p2 -> Archive/Dropped
        rep2 = sync_vault(
            vcfg, tcfg, store, provider="none", fetch_pdf=False, today=day0 + timedelta(days=2)
        )
        assert len(rep2.graduated_to_deep) == 1
        assert len(rep2.dropped) == 1
        assert store.get_stage(p1.paper_id) == FunnelStage.DEEP
        assert store.get_stage(p2.paper_id) == FunnelStage.DROPPED
        assert list(vcfg.resolve_folder("skim").glob("*.md")) == []

        lib_path = rep2.graduated_to_deep[0][1]
        lib_text = lib_path.read_text(encoding="utf-8")
        assert "connects to [[Working Memory]]" in lib_text
        assert "## Deep Study Notes" in lib_text

        # Sync 3: User graduates p1 from deep -> build inside Library
        fm, body = split_frontmatter(lib_text)
        fm["research_status"] = "build"
        lib_path.write_text(render_note_with_frontmatter(fm, body), encoding="utf-8")

        rep3 = sync_vault(
            vcfg, tcfg, store, provider="none", fetch_pdf=False, today=day0 + timedelta(days=4)
        )
        assert len(rep3.graduated_to_build) == 1
        assert store.get_stage(p1.paper_id) == FunnelStage.BUILD
        assert "## Build / Implementation Notes" in lib_path.read_text(encoding="utf-8")

        counts = store.stage_counts()
        assert counts["build"] == 1
        assert counts["dropped"] == 1


def test_auto_expiration_and_stale_skim_respects_pinned(tmp_path: Path) -> None:
    vcfg = VaultConfig(vault_path=tmp_path)
    tcfg = load_topics_config()
    day0 = date(2026, 12, 1)

    p_stale = _make_paper(3, "Untouched Skim Paper")
    p_pinned = _make_paper(4, "Pinned Skim Paper")
    picks, _ = curate_candidates([p_stale, p_pinned], tcfg, provider="none", max_picks=2)
    radar_path = write_radar_note(picks, vcfg, run_date=day0)

    with RadarStore(tmp_path / "radar.db") as store:
        for p in (p_stale, p_pinned):
            store.upsert_paper(p, stage=FunnelStage.RADAR)

        # Promote both on day0
        text = radar_path.read_text(encoding="utf-8").replace("- [ ] Promote to Skim", "- [x] Promote to Skim")
        radar_path.write_text(text, encoding="utf-8")
        sync_vault(vcfg, tcfg, store, provider="none", fetch_pdf=False, today=day0)

        # Pin p_pinned in frontmatter
        for path in vcfg.resolve_folder("skim").glob("*.md"):
            fm, body = split_frontmatter(path.read_text(encoding="utf-8"))
            if fm["paper_id"] == p_pinned.paper_id:
                fm["pinned"] = True
                path.write_text(render_note_with_frontmatter(fm, body), encoding="utf-8")

        # 30 days later: Radar expires (>7d), p_stale archives (>28d), p_pinned stays in Skim
        rep = sync_vault(
            vcfg, tcfg, store, provider="none", fetch_pdf=False, today=day0 + timedelta(days=30)
        )
        assert len(rep.expired_radars) == 1
        assert not radar_path.exists()
        assert len(rep.archived_stale_skims) == 1
        remaining = list(vcfg.resolve_folder("skim").glob("*.md"))
        assert len(remaining) == 1
        rem_fm, _ = split_frontmatter(remaining[0].read_text(encoding="utf-8"))
        assert rem_fm["paper_id"] == p_pinned.paper_id


def test_sync_recovers_checked_paper_missing_from_db(tmp_path: Path, monkeypatch) -> None:
    """Even if radar.db was reset/moved, checked Radar items still promote cleanly."""
    vcfg = VaultConfig(vault_path=tmp_path)
    tcfg = load_topics_config()
    paper = _make_paper(9, "Recovered From Markdown Paper")
    picks, _ = curate_candidates([paper], tcfg, provider="none", max_picks=1)
    radar_path = write_radar_note(picks, vcfg, run_date=date(2026, 12, 13))

    # Check the box without inserting the paper into SQLite first
    text = radar_path.read_text(encoding="utf-8").replace(
        "- [ ] Promote to Skim", "- [x] Promote to Skim"
    )
    radar_path.write_text(text, encoding="utf-8")

    # Simulate offline network lookup returning None -> falls back to parsing the Radar note
    monkeypatch.setattr("research_radar.obsidian.sync.fetch_paper_by_id", lambda _: None)

    with RadarStore(tmp_path / "fresh.db") as store:
        rep = sync_vault(
            vcfg, tcfg, store, provider="none", fetch_pdf=False, today=date(2026, 12, 13)
        )
        assert len(rep.promoted_to_skim) == 1
        assert rep.warnings == []
        assert store.get_stage(paper.paper_id) == FunnelStage.SKIM
        skim_files = list(vcfg.resolve_folder("skim").glob("*.md"))
        assert len(skim_files) == 1
        assert "Recovered From Markdown Paper" in skim_files[0].read_text(encoding="utf-8")


def test_pdf_only_enters_vault_at_stage_2_and_citation_update(tmp_path: Path) -> None:
    """Stage 1 keeps PDFs out of the visible vault; Stage 2 moves them to Research/PDFs/ for PDF++."""
    from research_radar.sources.citations import update_vault_citations

    vcfg = VaultConfig(vault_path=tmp_path)
    tcfg = load_topics_config()
    paper = _make_paper(7, "Memory Scaffolds")
    picks, _ = curate_candidates([paper], tcfg, provider="none", max_picks=1)
    day0 = date(2026, 12, 13)
    radar_path = write_radar_note(picks, vcfg, run_date=day0)

    # Pre-seed a cached PDF in hidden `.data/research-radar/pdf-tmp/` (simulating Stage 1 download)
    tmp_pdf = vcfg.resolve_data_dir() / "pdf-tmp" / "2026-Memory-Scaffolds.pdf"
    tmp_pdf.parent.mkdir(parents=True, exist_ok=True)
    tmp_pdf.write_bytes(b"%PDF-1.4 " + b"0" * 2048)

    with RadarStore(vcfg.resolve_db_path()) as store:
        store.upsert_paper(paper, stage=FunnelStage.RADAR)

        # Promote from Radar (nested callout checkbox) -> Stage 1 Skim
        radar_text = radar_path.read_text(encoding="utf-8").replace(
            "- [ ] Promote to Skim", "- [x] Promote to Skim"
        )
        radar_path.write_text(radar_text, encoding="utf-8")
        rep1 = sync_vault(vcfg, tcfg, store, provider="none", fetch_pdf=False, today=day0)
        assert len(rep1.promoted_to_skim) == 1

        # Stage 1 MUST NOT put PDF into visible Research/PDFs/
        assert not (vcfg.resolve_folder("pdfs") / "2026-Memory-Scaffolds.pdf").exists()
        skim_path = rep1.promoted_to_skim[0][1]
        assert "[[Research/PDFs/" not in skim_path.read_text(encoding="utf-8")

        # Update citations for Skim queue
        updates = update_vault_citations(
            vcfg,
            store,
            scope="skim",
            today=day0,
            lookup_fn=lambda pid, title: (42, "openalex"),
        )
        assert len(updates) == 1
        assert updates[0].new_count == 42
        fm_after_cite, body_after_cite = split_frontmatter(skim_path.read_text(encoding="utf-8"))
        assert fm_after_cite["citations"] == 42
        assert fm_after_cite["citations_updated"] == "2026-12-13"
        assert store.get_paper(paper.paper_id).citation_count == 42  # type: ignore[union-attr]

        # Now graduate Skim -> Stage 2 Deep Study: PDF moves into Research/PDFs/ and links for PDF++
        fm_after_cite["research_status"] = "deep"
        skim_path.write_text(
            render_note_with_frontmatter(fm_after_cite, body_after_cite), encoding="utf-8"
        )
        rep2 = sync_vault(vcfg, tcfg, store, provider="none", fetch_pdf=True, today=day0)
        assert len(rep2.graduated_to_deep) == 1

        vault_pdf = vcfg.resolve_folder("pdfs") / "2026-Memory-Scaffolds.pdf"
        assert vault_pdf.exists()
        lib_text = rep2.graduated_to_deep[0][1].read_text(encoding="utf-8")
        assert "[[Research/PDFs/2026-Memory-Scaffolds.pdf|Open PDF in Obsidian]]" in lib_text
        lib_fm, _ = split_frontmatter(lib_text)
        assert lib_fm["pdf"] == "[[Research/PDFs/2026-Memory-Scaffolds.pdf]]"
