"""Tests for strict code/data separation, affinity recommender, and NotebookLM bundling."""

from __future__ import annotations

from datetime import date, datetime, timezone
from pathlib import Path

from research_radar.config import StorageConfig, VaultConfig, load_topics_config, project_root
from research_radar.integrations.notebooklm import push_to_notebooklm
from research_radar.models import FunnelStage, Paper
from research_radar.recommender.index import EmbeddingIndex
from research_radar.recommender.indexer import rebuild_index
from research_radar.recommender.scorer import rank_papers
from research_radar.store import RadarStore


def test_storage_separation_and_custom_index_path(tmp_path: Path) -> None:
    vault = tmp_path / "MyVault"
    vault.mkdir()
    external_index = tmp_path / "external_cache" / "embeddings.db"

    # Default storage puts everything under <vault>/.data/research-radar
    default_cfg = VaultConfig(vault_path=vault)
    assert default_cfg.resolve_data_dir() == vault / ".data" / "research-radar"
    assert default_cfg.resolve_db_path() == vault / ".data" / "research-radar" / "radar.db"
    assert default_cfg.resolve_index_path() == vault / ".data" / "research-radar" / "index.db"

    # Custom index_path isolates embeddings outside the vault while DB stays in vault .data
    split_cfg = VaultConfig(
        vault_path=vault,
        storage=StorageConfig(index_path=str(external_index)),
    )
    assert split_cfg.resolve_db_path() == vault / ".data" / "research-radar" / "radar.db"
    assert split_cfg.resolve_index_path() == external_index

    tcfg = load_topics_config()
    with RadarStore(split_cfg.resolve_db_path()) as store, EmbeddingIndex(
        split_cfg.resolve_index_path()
    ) as index:
        stats = rebuild_index(split_cfg, tcfg, store, index)
        assert stats.total >= 4

    assert split_cfg.resolve_db_path().exists()
    assert external_index.exists()
    assert not (vault / ".data" / "research-radar" / "index.db").exists()
    assert not (project_root() / "data").exists()


def test_affinity_recommender_recent_momentum_bridge_and_drop_penalty(tmp_path: Path) -> None:
    vault = tmp_path / "Vault"
    notes_dir = vault / "Notes"
    notes_dir.mkdir(parents=True)

    # User recently wrote an Obsidian note on active inference & working memory
    (notes_dir / "Working Memory.md").write_text(
        "# Working Memory\n\n"
        "Exploring active inference, cognitive load bottlenecks, and working memory scaffolding "
        "for long-horizon reasoning in both humans and neural networks.\n",
        encoding="utf-8",
    )

    vcfg = VaultConfig(
        vault_path=vault,
        interest_source_folders=["Notes"],
        storage=StorageConfig(index_path=str(tmp_path / "index.db")),
    )
    tcfg = load_topics_config()

    dropped_hype = Paper(
        paper_id="arxiv:2612.99999",
        title="HyperCrypto Blockchain Token Yield Optimization",
        abstract="Decentralized blockchain token yield farming optimization with synthetic liquidity pools.",
        source="arxiv",
    )

    cand_recent = Paper(
        paper_id="arxiv:2612.00010",
        title="Working Memory Scaffolding and Active Inference in Reasoning Models",
        abstract=(
            "We connect cognitive load bottlenecks and working memory scaffolding to active inference "
            "mechanisms for multi-step reasoning."
        ),
        published_date=date(2026, 12, 12),
        venue="NeurIPS",
        matched_topics=["ai", "learning_sciences"],
        source="arxiv",
    )
    cand_dropped_like = Paper(
        paper_id="arxiv:2612.00011",
        title="Blockchain Token Yield Farming Synthetic Liquidity Optimization",
        abstract="We optimize decentralized blockchain token yield farming and synthetic liquidity pools.",
        published_date=date(2026, 12, 12),
        venue="arXiv",
        matched_topics=["ai"],
        source="arxiv",
    )

    with RadarStore(vcfg.resolve_db_path()) as store:
        store.upsert_paper(dropped_hype, stage=FunnelStage.DROPPED)
        with EmbeddingIndex(vcfg.resolve_index_path()) as index:
            rebuild_index(vcfg, tcfg, store, index)
            ranked = rank_papers(
                [cand_dropped_like, cand_recent],
                index,
                tcfg,
                now=datetime.now(timezone.utc),
            )

    assert ranked[0][0].paper_id == cand_recent.paper_id
    top_score = ranked[0][1]
    bad_score = ranked[1][1]

    assert top_score.recent_momentum > 0.2
    assert top_score.closest_note == "Working Memory"
    assert top_score.composite_score > bad_score.composite_score
    assert bad_score.drop_penalty > 0.4


def test_notebooklm_bundle_stays_inside_vault_data_dir(tmp_path: Path, monkeypatch) -> None:
    vault = tmp_path / "Vault"
    vault.mkdir()
    vcfg = VaultConfig(vault_path=vault)

    # Simulate `nlm` not installed so we test clean fallback staging
    monkeypatch.setattr("research_radar.integrations.notebooklm.shutil.which", lambda _: None)

    paper = Paper(
        paper_id="arxiv:2612.09387",
        title="Neural Particle Automata",
        abstract="Self-organizing neural cellular systems.",
        url="https://arxiv.org/abs/2612.09387",
        source="arxiv",
    )
    res = push_to_notebooklm(paper, vcfg, fetch_pdf=False)
    assert res.pushed_via_cli is False
    assert res.bundle_dir is not None
    assert (res.bundle_dir / "context.md").exists()
    assert str(res.bundle_dir).startswith(str(vault / ".data" / "research-radar"))
    assert not (project_root() / "data").exists()


def test_notebooklm_extract_notebook_id_handles_json_and_uuid() -> None:
    from research_radar.integrations.notebooklm import extract_notebook_id

    uid = "a1b2c3d4-e5f6-4789-abcd-0123456789ef"
    assert extract_notebook_id(f'{{"id": "{uid}", "title": "AI"}}') == uid
    assert extract_notebook_id(f'{{"notebook": {{"notebook_id": "{uid}"}}}}') == uid
    assert extract_notebook_id(f"Created notebook!\n  ID: {uid}\n") == uid
