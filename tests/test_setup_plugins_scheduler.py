"""Tests for plugin management, cross-platform scheduler specs, and vault setup."""

from __future__ import annotations

import json
import plistlib
from pathlib import Path

import pytest

from research_radar.config import VaultConfig, load_vault_config
from research_radar.obsidian.plugins import (
    configure_stage_flow_for_vault,
    discover_custom_plugins,
    enable_plugin_in_json,
    load_recommended_plugins,
)
from research_radar.scheduler.manager import (
    CRON_MARKER,
    LAUNCHD_LABEL,
    WINDOWS_TASK_NAME,
    build_cron_entry,
    build_launchd_plist,
    build_windows_schtasks_args,
    install_schedule,
    parse_hhmm,
)
from research_radar.setup_wizard import ensure_vault_scaffold, write_vault_config_from_template


def test_recommended_and_custom_plugin_discovery(tmp_path: Path) -> None:
    recs = load_recommended_plugins()
    rec_ids = {r.id for r in recs}
    assert {"pdf-plus", "copilot", "star-notebooklm"}.issubset(rec_ids)

    custom_dirs = discover_custom_plugins()
    custom_names = {d.name for d in custom_dirs}
    assert {"stage-flow", "graph-search"}.issubset(custom_names)

    # Idempotent registration in community-plugins.json
    enable_plugin_in_json(tmp_path, "pdf-plus")
    enable_plugin_in_json(tmp_path, "stage-flow")
    enable_plugin_in_json(tmp_path, "stage-flow")
    enabled = json.loads((tmp_path / ".obsidian" / "community-plugins.json").read_text())
    assert enabled == ["pdf-plus", "stage-flow"]


def test_stage_flow_vault_settings_generation(tmp_path: Path) -> None:
    vcfg = VaultConfig(vault_path=tmp_path)
    data_path = configure_stage_flow_for_vault(vcfg, "/usr/local/bin/radar")
    assert data_path.exists()
    data = json.loads(data_path.read_text(encoding="utf-8"))
    assert data["propertyName"] == "research_status"
    assert [s["value"] for s in data["stages"]] == ["skim", "deep", "build", "dropped"]
    assert any("sync" in h["command"] for h in data["commandHooks"])


def test_parse_hhmm_validation() -> None:
    assert parse_hhmm("7:05") == (7, 5)
    assert parse_hhmm("22:30") == (22, 30)
    with pytest.raises(ValueError):
        parse_hhmm("25:00")
    with pytest.raises(ValueError):
        parse_hhmm("morning")


def test_cross_platform_scheduler_specs(tmp_path: Path) -> None:
    log_path = tmp_path / ".data" / "research-radar" / "logs" / "scheduler.log"
    vcfg_path = str(tmp_path / "vault.yaml")

    # macOS launchd plist
    plist_bytes = build_launchd_plist(
        hour=7,
        minute=15,
        radar_bin="/opt/radar",
        vault_config_path=vcfg_path,
        action="run-and-sync",
        log_path=log_path,
    )
    parsed = plistlib.loads(plist_bytes)
    assert parsed["Label"] == LAUNCHD_LABEL
    assert parsed["StartCalendarInterval"] == {"Hour": 7, "Minute": 15}
    assert parsed["StandardOutPath"] == str(log_path)
    assert "sync" in parsed["ProgramArguments"][-1] and "run" in parsed["ProgramArguments"][-1]

    # Linux cron entry
    cron_line = build_cron_entry(
        hour=22,
        minute=30,
        radar_bin="/opt/radar",
        vault_config_path=vcfg_path,
        action="run",
        log_path=log_path,
    )
    assert cron_line.startswith("30 22 * * * ")
    assert CRON_MARKER in cron_line

    # Windows schtasks args
    win_args = build_windows_schtasks_args(
        hour=8,
        minute=0,
        radar_bin="C:\\radar.exe",
        vault_config_path=vcfg_path,
        action="run-and-sync",
        log_path=log_path,
    )
    assert win_args[0] == "schtasks"
    assert WINDOWS_TASK_NAME in win_args
    assert "08:00" in win_args


def test_scheduler_dry_run_and_vault_setup_scaffold(tmp_path: Path) -> None:
    vault = tmp_path / "NewResearchVault"
    ext_idx = tmp_path / "ext" / "index.db"
    cfg_file = write_vault_config_from_template(
        vault_path=vault,
        index_path=ext_idx,
        interest_folders=["Notes", "Projects"],
        target_path=tmp_path / "vault.yaml",
    )
    vcfg = load_vault_config(cfg_file)
    ensure_vault_scaffold(vcfg)

    assert (vault / ".obsidian" / "plugins").is_dir()
    assert (vault / ".data" / "research-radar").is_dir()
    assert (vault / "Research" / "Radar").is_dir()
    assert (vault / "Research" / "Skim").is_dir()
    assert (vault / "Research" / "Library").is_dir()
    assert vcfg.interest_source_folders == ["Notes", "Projects"]
    assert vcfg.resolve_index_path() == ext_idx

    for plat in ("mac", "linux", "windows"):
        cfg, spec = install_schedule(
            vcfg,
            target_platform=plat,  # type: ignore[arg-type]
            time_hhmm="07:30",
            action="run-and-sync",
            vault_config_path=cfg_file,
            dry_run=True,
        )
        assert cfg.platform == plat
        assert cfg.time_hhmm == "07:30"
        assert len(spec) > 20
