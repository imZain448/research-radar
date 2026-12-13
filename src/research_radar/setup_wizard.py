"""Interactive (and scriptable) end-to-end Obsidian vault setup wizard."""

from __future__ import annotations

from datetime import date
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console

from research_radar.config import (
    VaultConfig,
    default_vault_config_path,
    load_topics_config,
    load_vault_config,
    project_root,
)
from research_radar.llm.curator import curate_candidates
from research_radar.models import FunnelStage
from research_radar.obsidian.plugins import (
    configure_stage_flow_for_vault,
    discover_custom_plugins,
    fetch_community_registry,
    install_community_plugin,
    install_custom_plugin,
    list_installed_vault_plugins,
    load_recommended_plugins,
)
from research_radar.obsidian.radar_note import write_radar_note
from research_radar.obsidian.sync import sync_vault
from research_radar.recommender.index import EmbeddingIndex
from research_radar.recommender.indexer import rebuild_index
from research_radar.recommender.scorer import rank_papers
from research_radar.scheduler.manager import (
    ActionName,
    PlatformName,
    detect_platform,
    install_schedule,
    parse_hhmm,
    resolve_radar_bin,
)
from research_radar.sources.aggregator import fetch_for_topics
from research_radar.store import RadarStore

console = Console()


def ensure_vault_scaffold(vault_config: VaultConfig) -> None:
    """Create the Obsidian vault directory, `.obsidian/`, `.data/`, and Research folders."""
    vault_root = vault_config.vault_path.expanduser()
    vault_root.mkdir(parents=True, exist_ok=True)
    (vault_root / ".obsidian" / "plugins").mkdir(parents=True, exist_ok=True)
    vault_config.resolve_data_dir().mkdir(parents=True, exist_ok=True)
    for key in ("radar", "skim", "library", "pdfs", "archive"):
        vault_config.resolve_folder(key).mkdir(parents=True, exist_ok=True)


def write_vault_config_from_template(
    *,
    vault_path: Path,
    index_path: Path | None = None,
    interest_folders: list[str] | None = None,
    target_path: Path | None = None,
) -> Path:
    target = target_path or default_vault_config_path()
    example = project_root() / "config" / "vault.example.yaml"
    raw = example.read_text(encoding="utf-8")
    raw = raw.replace('"/path/to/your/obsidian-vault"', f'"{vault_path.expanduser()}"')
    if index_path is not None:
        raw = raw.replace("  index_path: null", f'  index_path: "{index_path.expanduser()}"')
    if interest_folders:
        formatted = "\n" + "\n".join(f'  - "{f}"' for f in interest_folders)
        raw = raw.replace("interest_source_folders: []", f"interest_source_folders:{formatted}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(raw, encoding="utf-8")
    return target


def run_setup_wizard(
    *,
    vault_path: Optional[Path] = None,
    index_path: Optional[Path] = None,
    skip_plugins: bool = False,
    skip_schedule: bool = False,
    skip_bootstrap: bool = False,
    yes: bool = False,
    vault_config_path: Optional[Path] = None,
) -> VaultConfig:
    """Guide the user through vault creation, plugin installation, config, scheduling, and Day-1 run."""
    console.print("\n[bold cyan]Research Radar — Obsidian Vault Setup[/bold cyan]\n")

    # 1. Vault path & separated storage config
    if vault_path is None:
        default_v = str(Path.home() / "Documents" / "ResearchVault")
        vault_str = typer.prompt("Obsidian vault path (will be created if it doesn't exist)", default=default_v)
        vault_path = Path(vault_str).expanduser()

    if index_path is None and not yes:
        use_separate_idx = typer.confirm(
            "Store embeddings index outside the vault (recommended if using Obsidian Sync/Git)?",
            default=True,
        )
        if use_separate_idx:
            default_idx = str(Path.home() / ".local" / "share" / "research-radar" / "index.db")
            index_path = Path(typer.prompt("Embeddings index_path", default=default_idx)).expanduser()

    interest_folders: list[str] = []
    if not yes:
        raw_folders = typer.prompt(
            "Optional existing vault folders to index for personal affinity (comma-separated, or blank)",
            default="",
        )
        interest_folders = [f.strip() for f in raw_folders.split(",") if f.strip()]

    cfg_path = write_vault_config_from_template(
        vault_path=vault_path,
        index_path=index_path,
        interest_folders=interest_folders or None,
        target_path=vault_config_path,
    )
    vcfg = load_vault_config(cfg_path)
    ensure_vault_scaffold(vcfg)
    console.print(f"[green]✓ Vault & config ready:[/green] {vcfg.vault_path} (config: {cfg_path})")
    console.print(f"  [dim]DB & misc data:[/dim] {vcfg.resolve_data_dir()}")
    console.print(f"  [dim]Embeddings index:[/dim] {vcfg.resolve_index_path()}")

    # 2. Plugins (community + auto-discovered custom plugins)
    if not skip_plugins:
        installed = list_installed_vault_plugins(vcfg.vault_path)
        recommended = load_recommended_plugins()
        selected_ids: list[str] = []

        if recommended:
            console.print("\n[bold]Community Plugins[/bold]")
            for rec in recommended:
                already = rec.id in installed
                if already:
                    console.print(f"  [dim]✓ {rec.name} ({rec.id}) — already installed[/dim]")
                    continue
                if yes:
                    if rec.enabled_by_default:
                        selected_ids.append(rec.id)
                else:
                    if typer.confirm(
                        f"  Install {rec.name} ({rec.id})? — {rec.reason}",
                        default=rec.enabled_by_default,
                    ):
                        selected_ids.append(rec.id)

        if selected_ids:
            try:
                registry = fetch_community_registry()
                for pid in selected_ids:
                    res = install_community_plugin(vcfg.vault_path, pid, registry=registry)
                    icon = "[green]✓[/green]" if res.installed else "[yellow]![/yellow]"
                    console.print(f"  {icon} {pid}: {res.message}")
            except Exception as exc:
                console.print(f"  [yellow]! Could not reach Obsidian plugin registry: {exc}[/yellow]")

        custom_dirs = discover_custom_plugins()
        if custom_dirs:
            console.print("\n[bold]Custom Plugins (obsidian-plugins/)[/bold]")
            for pdir in custom_dirs:
                should_install = yes or typer.confirm(
                    f"  Build & install local plugin '{pdir.name}'?", default=True
                )
                if not should_install:
                    continue
                res = install_custom_plugin(pdir, vcfg.vault_path)
                icon = "[green]✓[/green]" if res.installed else "[yellow]![/yellow]"
                console.print(f"  {icon} {res.plugin_id}: {res.message}")
                if res.installed and res.plugin_id == "stage-flow":
                    data_file = configure_stage_flow_for_vault(vcfg, resolve_radar_bin())
                    console.print(f"    [dim]Configured stage-flow settings -> {data_file}[/dim]")

    # 3. Cross-platform Scheduler setup
    if not skip_schedule:
        console.print("\n[bold]Daily Scheduler[/bold]")
        want_sched = True if yes else typer.confirm("Configure an automated daily schedule?", default=True)
        if want_sched:
            detected = detect_platform()
            if yes:
                plat: PlatformName = detected
                run_time = "07:00"
                action: ActionName = "run-and-sync"
            else:
                plat_str = typer.prompt(
                    "Select platform scheduler (mac / linux / windows)",
                    default=detected,
                ).strip().lower()
                if plat_str not in {"mac", "linux", "windows"}:
                    plat_str = detected
                plat = plat_str  # type: ignore[assignment]
                while True:
                    run_time = typer.prompt("Daily run time in 24h HH:MM (e.g. 07:00 or 22:30)", default="07:00")
                    try:
                        parse_hhmm(run_time)
                        break
                    except ValueError as err:
                        console.print(f"  [red]{err}[/red]")
                action_str = typer.prompt(
                    "Job action (run-and-sync / run / sync)", default="run-and-sync"
                ).strip().lower()
                action = action_str if action_str in {"run-and-sync", "run", "sync"} else "run-and-sync"  # type: ignore[assignment]

            try:
                _, msg = install_schedule(
                    vcfg,
                    target_platform=plat,
                    time_hhmm=run_time,
                    action=action,
                    vault_config_path=cfg_path,
                )
                console.print(f"  [green]✓ {msg}[/green]")
                console.print("  [dim]Manage anytime with: radar schedule status | stop | logs[/dim]")
            except Exception as exc:
                console.print(f"  [yellow]! Scheduler setup skipped/failed: {exc}[/yellow]")

    # 4. Initial bootstrap (index + run + sync)
    if not skip_bootstrap:
        console.print("\n[bold]Initial Bootstrap[/bold]")
        do_boot = False if yes else typer.confirm(
            "Build initial affinity index and generate your first Room 1 Radar note now?",
            default=True,
        )
        if do_boot:
            tcfg = load_topics_config()
            with RadarStore(vcfg.resolve_db_path()) as store:
                with EmbeddingIndex(vcfg.resolve_index_path()) as index:
                    stats = rebuild_index(vcfg, tcfg, store, index)
                    console.print(f"  [green]✓ Indexed {stats.total} items[/green]")

                    candidates = fetch_for_topics(tcfg)
                    seen = store.seen_paper_ids()
                    fresh = [p for p in candidates if p.paper_id not in seen]
                    ranked = rank_papers(fresh, index, tcfg) if fresh else []
                    ordered = [p for p, _ in ranked]
                    aff_map = {p.paper_id: a for p, a in ranked}
                    picks, prov = curate_candidates(
                        ordered,
                        tcfg,
                        affinity_map=aff_map or None,
                        telemetry_sink=store.record_llm_call,
                    )
                    out_path = write_radar_note(picks, vcfg, curator_info=prov)
                    for pick in picks:
                        store.upsert_paper(pick.paper, stage=FunnelStage.RADAR)
                    store.record_radar_run(
                        run_date=date.today().isoformat(),
                        paper_ids=[pick.paper.paper_id for pick in picks],
                        output_path=str(out_path),
                    )
                    console.print(f"  [green]✓ Generated first Radar note ({len(picks)} picks):[/green] {out_path}")

                sync_vault(vcfg, tcfg, store, fetch_pdf=False)
                console.print("  [green]✓ Verified Room 1 <-> Room 2 sync[/green]")

    console.print("\n[bold green]Setup complete![/bold green]\n")
    return vcfg
