"""Unified CLI for ad-hoc search, affinity indexing, Room 1 Radar, Room 2 sync, and NotebookLM."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.table import Table

from research_radar.config import (
    TopicConfig,
    default_topics_config_path,
    default_vault_config_path,
    load_topics_config,
    load_vault_config,
    project_root,
    save_topics_config,
    try_load_vault_config,
)
from research_radar.integrations.notebooklm import push_to_notebooklm
from research_radar.llm.curator import curate_candidates
from research_radar.models import AffinityScore, FunnelStage
from research_radar.obsidian.plugins import (
    configure_stage_flow_for_vault,
    discover_custom_plugins,
    fetch_community_registry,
    install_community_plugin,
    install_custom_plugin,
    list_installed_vault_plugins,
    load_recommended_plugins,
)
from research_radar.obsidian.radar_note import render_radar_markdown, write_radar_note
from research_radar.obsidian.sync import promote_paper_to_skim, sync_vault
from research_radar.recommender.index import EmbeddingIndex
from research_radar.recommender.indexer import rebuild_index
from research_radar.recommender.scorer import rank_papers
from research_radar.scheduler.manager import (
    ActionName,
    PlatformName,
    get_schedule_status,
    install_schedule,
    read_scheduler_logs,
    resolve_radar_bin,
    stop_schedule,
)
from research_radar.setup_wizard import run_setup_wizard
from research_radar.sources.aggregator import (
    fetch_for_topics,
    fetch_paper_by_id,
    search_papers,
)
from research_radar.sources.citations import update_vault_citations
from research_radar.store import RadarStore

app = typer.Typer(
    name="radar",
    help="Low-cognitive-load research discovery, affinity recommender, and progressive-depth Obsidian funnel.",
    no_args_is_help=True,
)
topics_app = typer.Typer(help="Manage research topics, queries, and preferred venues.")
notebooklm_app = typer.Typer(help="Optional on-demand NotebookLM deep-dive helpers.")
plugins_app = typer.Typer(help="List and install recommended & custom Obsidian plugins.")
schedule_app = typer.Typer(help="Install, inspect, stop/kill, and view logs for daily scheduled jobs.")
app.add_typer(topics_app, name="topics")
app.add_typer(notebooklm_app, name="notebooklm")
app.add_typer(plugins_app, name="plugins")
app.add_typer(schedule_app, name="schedule")

console = Console()
err_console = Console(stderr=True)


@app.command("setup")
def setup_vault(
    vault_path: Optional[Path] = typer.Option(
        None, "--vault", "-v", help="Obsidian vault path (created if missing)."
    ),
    index_path: Optional[Path] = typer.Option(
        None, "--index-path", help="Optional separate path for the embeddings index."
    ),
    skip_plugins: bool = typer.Option(False, "--skip-plugins", help="Skip plugin installation."),
    skip_schedule: bool = typer.Option(False, "--skip-schedule", help="Skip daily scheduler setup."),
    skip_bootstrap: bool = typer.Option(
        False, "--skip-bootstrap", help="Skip initial index/run/sync bootstrap."
    ),
    yes: bool = typer.Option(False, "--yes", "-y", help="Accept defaults non-interactively."),
    vault_config_path: Optional[Path] = typer.Option(
        None, "--vault-config", help="Custom target path for vault.yaml."
    ),
) -> None:
    """End-to-end Obsidian vault setup: scaffold vault, install plugins, init config, schedule, and bootstrap."""
    run_setup_wizard(
        vault_path=vault_path,
        index_path=index_path,
        skip_plugins=skip_plugins,
        skip_schedule=skip_schedule,
        skip_bootstrap=skip_bootstrap,
        yes=yes,
        vault_config_path=vault_config_path,
    )


@plugins_app.command("list")
def plugins_list(
    vault_path: Optional[Path] = typer.Option(
        None, "--vault", "-v", help="Vault path (defaults to vault.yaml)."
    ),
    vault_config_path: Optional[Path] = typer.Option(
        None, "--vault-config", help="Custom path to vault.yaml."
    ),
) -> None:
    """Show installed vault plugins, recommended community plugins, and local custom plugins."""
    vcfg = try_load_vault_config(vault_config_path)
    target_vault = vault_path.expanduser() if vault_path else (vcfg.vault_path.expanduser() if vcfg else None)
    installed = list_installed_vault_plugins(target_vault) if target_vault else set()

    table = Table(title="Obsidian Plugins")
    table.add_column("ID", style="bold cyan")
    table.add_column("Type", width=10)
    table.add_column("Installed", width=10)
    table.add_column("Notes")

    for rec in load_recommended_plugins():
        table.add_row(
            rec.id,
            "community",
            "yes" if rec.id in installed else "no",
            rec.reason,
        )
    for pdir in discover_custom_plugins():
        table.add_row(
            pdir.name,
            "custom",
            "yes" if pdir.name in installed else "no",
            f"Standalone plugin ({pdir})",
        )
    console.print(table)



@plugins_app.command("install")
def plugins_install(
    vault_path: Optional[Path] = typer.Option(
        None, "--vault", "-v", help="Target Obsidian vault (defaults to vault.yaml)."
    ),
    community: Optional[list[str]] = typer.Option(
        None, "--community", "-c", help="Community plugin ID to install (repeatable)."
    ),
    custom: bool = typer.Option(
        False, "--custom", help="Build & install all custom plugins from obsidian-plugins/."
    ),
    all_recommended: bool = typer.Option(
        False, "--all", help="Install all default-enabled community plugins + all custom plugins."
    ),
    force: bool = typer.Option(False, "--force", help="Reinstall even if already present."),
    vault_config_path: Optional[Path] = typer.Option(
        None, "--vault-config", help="Custom path to vault.yaml."
    ),
) -> None:
    """Install community and/or custom Obsidian plugins into a vault."""
    vcfg = try_load_vault_config(vault_config_path)
    target_vault = vault_path.expanduser() if vault_path else (vcfg.vault_path.expanduser() if vcfg else None)
    if target_vault is None:
        console.print("[red]Pass --vault PATH or configure vault.yaml via `radar init`.[/red]")
        raise typer.Exit(code=1)

    comm_ids = list(community or [])
    if all_recommended:
        for rec in load_recommended_plugins():
            if rec.enabled_by_default and rec.id not in comm_ids:
                comm_ids.append(rec.id)

    if comm_ids:
        registry = fetch_community_registry()
        for pid in comm_ids:
            res = install_community_plugin(target_vault, pid, registry=registry, force=force)
            style = "green" if res.installed else "red"
            console.print(f"[{style}]{pid}: {res.message}[/{style}]")

    if custom or all_recommended:
        for pdir in discover_custom_plugins():
            res = install_custom_plugin(pdir, target_vault)
            style = "green" if res.installed else "red"
            console.print(f"[{style}]{res.plugin_id}: {res.message}[/{style}]")
            if res.installed and res.plugin_id == "stage-flow" and vcfg is not None:
                configure_stage_flow_for_vault(vcfg, resolve_radar_bin())


@schedule_app.command("install")
def schedule_install_cmd(
    platform_name: Optional[str] = typer.Option(
        None, "--platform", "-p", help="Scheduler platform: mac, linux, or windows (defaults to current OS)."
    ),
    time_hhmm: str = typer.Option(
        "07:00", "--time", "-t", help="Daily run time in 24-hour HH:MM format (e.g. 07:00 or 22:30)."
    ),
    action: str = typer.Option(
        "run-and-sync", "--action", "-a", help="What to run daily: run-and-sync, run, or sync."
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Print the generated platform scheduler definition without installing."
    ),
    vault_config_path: Optional[Path] = typer.Option(
        None, "--vault-config", help="Custom path to vault.yaml."
    ),
) -> None:
    """Install a daily scheduled job for macOS (launchd), Linux (cron), or Windows (schtasks)."""
    vcfg = load_vault_config(vault_config_path)
    plat: PlatformName | None = None
    if platform_name:
        low = platform_name.lower()
        if low not in {"mac", "linux", "windows"}:
            console.print("[red]Platform must be one of: mac, linux, windows.[/red]")
            raise typer.Exit(code=1)
        plat = low  # type: ignore[assignment]
    if action not in {"run-and-sync", "run", "sync"}:
        console.print("[red]Action must be one of: run-and-sync, run, sync.[/red]")
        raise typer.Exit(code=1)

    try:
        cfg, output = install_schedule(
            vcfg,
            target_platform=plat,
            time_hhmm=time_hhmm,
            action=action,  # type: ignore[arg-type]
            vault_config_path=vault_config_path,
            dry_run=dry_run,
        )
    except Exception as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1)

    if dry_run:
        console.print(f"[yellow](dry-run) {cfg.platform} schedule for {cfg.time_hhmm}:[/yellow]")
        console.print(output)
        return

    console.print(f"[green]{output}[/green]")
    console.print(f"[dim]Logs:[/dim] {cfg.log_path}")


@schedule_app.command("status")
def schedule_status_cmd(
    platform_name: Optional[str] = typer.Option(
        None, "--platform", "-p", help="Override platform: mac, linux, or windows."
    ),
    vault_config_path: Optional[Path] = typer.Option(
        None, "--vault-config", help="Custom path to vault.yaml."
    ),
) -> None:
    """Show installed daily schedule, active state, and running PID if active."""
    vcfg = load_vault_config(vault_config_path)
    plat: PlatformName | None = platform_name.lower() if platform_name else None  # type: ignore[assignment]
    st = get_schedule_status(vcfg, target_platform=plat)

    table = Table(title="Research Radar Scheduler Status")
    table.add_column("Field", style="bold")
    table.add_column("Value")
    table.add_row("Platform", st.platform)
    table.add_row("Installed", "yes" if st.installed else "no")
    table.add_row("Active / Loaded", "yes" if st.active else "no")
    table.add_row("Running PID", str(st.running_pid) if st.running_pid else "idle")
    table.add_row("Daily Time", st.time_hhmm or "—")
    table.add_row("Action", st.action or "—")
    table.add_row("Artifact", st.artifact_path or "—")
    table.add_row("Log File", st.log_path or "—")
    table.add_row("Details", st.details or "—")
    console.print(table)



@schedule_app.command("stop")
def schedule_stop_cmd(
    platform_name: Optional[str] = typer.Option(
        None, "--platform", "-p", help="Override platform: mac, linux, or windows."
    ),
    keep_config: bool = typer.Option(
        False, "--keep-config", help="Stop/unload the job without deleting the plist/task definition."
    ),
    vault_config_path: Optional[Path] = typer.Option(
        None, "--vault-config", help="Custom path to vault.yaml."
    ),
) -> None:
    """Stop/kill any running scheduled job and remove (or unload) the schedule."""
    vcfg = load_vault_config(vault_config_path)
    plat: PlatformName | None = platform_name.lower() if platform_name else None  # type: ignore[assignment]
    msg = stop_schedule(vcfg, target_platform=plat, remove=not keep_config)
    console.print(f"[green]{msg}[/green]")


@schedule_app.command("logs")
def schedule_logs_cmd(
    lines: int = typer.Option(40, "--lines", "-n", help="Number of trailing log lines to display."),
    vault_config_path: Optional[Path] = typer.Option(
        None, "--vault-config", help="Custom path to vault.yaml."
    ),
) -> None:
    """Show recent scheduled run logs from `<vault>/.data/research-radar/logs/scheduler.log`."""
    vcfg = load_vault_config(vault_config_path)
    console.print(read_scheduler_logs(vcfg, lines=lines))


@app.command("init")
def init_config(
    vault_path: Optional[Path] = typer.Option(
        None, "--vault", "-v", help="Path to your Obsidian vault."
    ),
    index_path: Optional[Path] = typer.Option(
        None,
        "--index-path",
        help="Optional separate path for the embeddings index (outside your vault).",
    ),
    force: bool = typer.Option(False, "--force", help="Overwrite existing config/vault.yaml."),
) -> None:
    """Create config/vault.yaml from config/vault.example.yaml (all runtime data stays out of codebase)."""
    target = default_vault_config_path()
    example = project_root() / "config" / "vault.example.yaml"
    if target.exists() and not force:
        console.print(
            f"[yellow]Vault config already exists at {target}. Use --force to overwrite.[/yellow]"
        )
        raise typer.Exit(code=0)

    raw = example.read_text(encoding="utf-8")
    if vault_path is not None:
        raw = raw.replace('"/path/to/your/obsidian-vault"', f'"{vault_path.expanduser()}"')
    if index_path is not None:
        raw = raw.replace("  index_path: null", f'  index_path: "{index_path.expanduser()}"')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(raw, encoding="utf-8")
    console.print(f"[green]Created vault config:[/green] {target}")


@app.command("index")
def build_recommender_index(
    provider: Optional[str] = typer.Option(
        None, "--provider", "-p", help="Embedding backend: local or gemini."
    ),
    vault_config_path: Optional[Path] = typer.Option(
        None, "--vault-config", help="Custom path to vault.yaml."
    ),
) -> None:
    """Build or refresh the affinity recommender index from Room 2, vault folders, and dropped papers."""
    tcfg = load_topics_config()
    vcfg = load_vault_config(vault_config_path)
    idx_path = vcfg.resolve_index_path()

    with RadarStore(vcfg.resolve_db_path()) as store, EmbeddingIndex(idx_path) as index:
        with err_console.status(f"[cyan]Indexing vault & funnel into {idx_path}...[/cyan]"):
            stats = rebuild_index(vcfg, tcfg, store, index, provider=provider)

    console.print(f"[green]Index ready:[/green] {idx_path}")
    console.print(
        f"  • Newly embedded: {stats.indexed} · Reused (unchanged): {stats.reused} · "
        f"Pruned: {stats.pruned} · Total items: {stats.total}"
    )


@app.command("search")
def adhoc_search(
    query: str = typer.Argument(..., help="Search query across academic sources."),
    days: int = typer.Option(90, "--days", "-d", help="Lookback window in days (0 for all time)."),
    limit: int = typer.Option(10, "--limit", "-n", help="Maximum number of results."),
    source: Optional[list[str]] = typer.Option(
        None, "--source", "-s", help="Restrict sources: openalex, arxiv (repeatable)."
    ),
    topic: Optional[str] = typer.Option(
        None, "--topic", "-t", help="Optional topic key from topics.yaml to apply arXiv categories."
    ),
    rank: bool = typer.Option(
        False, "--rank", "-r", help="Rank results by personal affinity from your embeddings index."
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit raw JSON for scripting or agent handoff."),
    vault_config_path: Optional[Path] = typer.Option(
        None, "--vault-config", help="Custom path to vault.yaml."
    ),
) -> None:
    """Ad-hoc search across OpenAlex and arXiv, with optional personal affinity ranking."""
    tcfg = load_topics_config()
    arxiv_cats: list[str] | None = None
    if topic:
        if topic not in tcfg.topics:
            console.print(f"[red]Unknown topic '{topic}'. Run `radar topics list`.[/red]")
            raise typer.Exit(code=1)
        arxiv_cats = tcfg.topics[topic].arxiv_categories or None

    papers = search_papers(
        query,
        days=days if days > 0 else None,
        limit=limit * 2 if rank else limit,
        sources=source,
        arxiv_categories=arxiv_cats,
        topic_key=topic,
    )

    affinity_map: dict[str, AffinityScore] = {}
    if rank and papers:
        vcfg = try_load_vault_config(vault_config_path)
        if vcfg and vcfg.resolve_index_path().exists():
            with EmbeddingIndex(vcfg.resolve_index_path()) as index:
                ranked = rank_papers(papers, index, tcfg)
            papers = [p for p, _ in ranked[:limit]]
            affinity_map = {p.paper_id: aff for p, aff in ranked[:limit]}
        else:
            err_console.print(
                "[yellow]No embeddings index found yet (run `radar index` first). Showing date-sorted results.[/yellow]"
            )
            papers = papers[:limit]
    else:
        papers = papers[:limit]

    if as_json:
        payload = []
        for p in papers:
            entry = p.model_dump(mode="json")
            if p.paper_id in affinity_map:
                entry["affinity"] = affinity_map[p.paper_id].model_dump(mode="json")
            payload.append(entry)
        print(json.dumps(payload, indent=2))
        return

    if not papers:
        console.print("[yellow]No papers found for that query.[/yellow]")
        return

    table = Table(title=f"Search: {query} ({len(papers)} results)", show_lines=True)
    table.add_column("#", style="dim", width=3)
    table.add_column("Title & Link", style="bold")
    table.add_column("Venue / Date", width=24)
    if affinity_map:
        table.add_column("Affinity Cue", width=28)
    table.add_column("OA", width=4)

    for idx, p in enumerate(papers, start=1):
        date_str = p.published_date.isoformat() if p.published_date else "n.d."
        venue_str = f"{p.venue or p.source}\n[dim]{date_str}[/dim]"
        title_block = f"{p.title}\n[dim]{p.short_authors()} · {p.paper_id} · {p.url}[/dim]"
        row = [str(idx), title_block, venue_str]
        if affinity_map:
            aff = affinity_map.get(p.paper_id)
            row.append(
                f"{aff.composite_score:.2f} · {aff.suggested_cue_reason}" if aff else "-"
            )
        row.append("PDF" if p.pdf_url else "-")
        table.add_row(*row)

    console.print(table)



@app.command("run")
def run_radar(
    days: Optional[int] = typer.Option(None, "--days", "-d", help="Override lookback window in days."),
    max_picks: Optional[int] = typer.Option(None, "--max-picks", "-n", help="Override max daily picks."),
    provider: Optional[str] = typer.Option(
        None, "--provider", "-p", help="Curator backend: agy, gemini, or none."
    ),
    topic: Optional[list[str]] = typer.Option(
        None, "--topic", "-t", help="Limit run to specific topic keys (repeatable)."
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Print the Radar Markdown to stdout without writing to vault or DB."
    ),
    candidates_json: bool = typer.Option(
        False, "--candidates-json", help="Print pre-ranked candidate JSON for agent/scheduled curation."
    ),
    vault_config_path: Optional[Path] = typer.Option(
        None, "--vault-config", help="Custom path to vault.yaml."
    ),
) -> None:
    """Run the daily Room 1 Radar pipeline (never stores data inside the codebase)."""
    tcfg = load_topics_config()
    vcfg = try_load_vault_config(vault_config_path) if (dry_run or candidates_json) else load_vault_config(vault_config_path)

    with err_console.status("[cyan]Fetching papers from OpenAlex & arXiv...[/cyan]") as status:
        candidates = fetch_for_topics(
            tcfg,
            topic_keys=topic,
            days=days,
            on_progress=lambda msg: status.update(f"[cyan]{msg}[/cyan]"),
        )

    seen: set[str] = set()
    if vcfg is not None and vcfg.resolve_db_path().exists():
        with RadarStore(vcfg.resolve_db_path()) as store:
            seen = store.seen_paper_ids()

    fresh = [p for p in candidates if p.paper_id not in seen]

    # Apply learned affinity ranking when an index exists
    affinity_map: dict[str, AffinityScore] = {}
    if vcfg is not None and vcfg.resolve_index_path().exists() and fresh:
        with EmbeddingIndex(vcfg.resolve_index_path()) as index:
            ranked = rank_papers(fresh, index, tcfg)
        fresh = [p for p, _ in ranked]
        affinity_map = {p.paper_id: aff for p, aff in ranked}
        err_console.print(
            f"[dim]Found {len(candidates)} papers ({len(fresh)} unseen), ranked via {vcfg.resolve_index_path().name}.[/dim]"
        )
    else:
        err_console.print(f"[dim]Found {len(candidates)} papers ({len(fresh)} unseen).[/dim]")

    if candidates_json:
        payload = []
        for p in fresh[:20]:
            entry = p.model_dump(mode="json")
            if p.paper_id in affinity_map:
                entry["affinity"] = affinity_map[p.paper_id].model_dump(mode="json")
            payload.append(entry)
        print(json.dumps(payload, indent=2))
        return

    chosen = provider or tcfg.radar.curator_provider
    captured_metrics = []
    with err_console.status(f"[cyan]Curating top picks via {chosen}...[/cyan]"):
        picks, provider_used = curate_candidates(
            fresh,
            tcfg,
            provider=provider,
            max_picks=max_picks,
            affinity_map=affinity_map or None,
            telemetry_sink=captured_metrics.append,
        )

    if dry_run:
        if captured_metrics:
            m = captured_metrics[-1]
            err_console.print(
                f"[dim]LLM call ({m.provider}): in={m.input_tokens:,} out={m.output_tokens:,} "
                f"think={m.thinking_tokens:,} total={m.total_tokens:,} ({m.duration_ms / 1000:.1f}s)[/dim]"
            )
        md = render_radar_markdown(picks, curator_info=provider_used)
        console.print(md)
        return

    assert vcfg is not None
    out_path = write_radar_note(picks, vcfg, curator_info=provider_used)
    with RadarStore(vcfg.resolve_db_path()) as store:
        for m in captured_metrics:
            store.record_llm_call(m)
        for pick in picks:
            store.upsert_paper(pick.paper, stage=FunnelStage.RADAR)
        store.record_radar_run(
            run_date=date.today().isoformat(),
            paper_ids=[pick.paper.paper_id for pick in picks],
            output_path=str(out_path),
        )
    tok_note = (
        f" · {captured_metrics[-1].total_tokens:,} tokens"
        if captured_metrics
        else ""
    )
    console.print(
        f"[green]Wrote {len(picks)} picks to[/green] {out_path} [dim]({provider_used}{tok_note})[/dim]"
    )


@app.command("sync")
def sync_funnel(
    provider: Optional[str] = typer.Option(
        None, "--provider", "-p", help="Skim generator backend: agy, gemini, or none."
    ),
    no_pdf: bool = typer.Option(
        False, "--no-pdf", help="Skip PDF download/extraction and skim from abstracts only."
    ),
    reindex: bool = typer.Option(
        True, "--reindex/--no-reindex", help="Refresh embeddings index after syncing transitions."
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Preview transitions and expirations without modifying files or DB."
    ),
    vault_config_path: Optional[Path] = typer.Option(
        None, "--vault-config", help="Custom path to vault.yaml."
    ),
) -> None:
    """Sync Room 1 promotions, Room 2 status changes (deep/build/dropped), and auto-aging."""
    tcfg = load_topics_config()
    vcfg = load_vault_config(vault_config_path)

    with RadarStore(vcfg.resolve_db_path()) as store:
        with err_console.status("[cyan]Syncing Obsidian funnel...[/cyan]") as status:
            report = sync_vault(
                vcfg,
                tcfg,
                store,
                provider=provider,
                fetch_pdf=not no_pdf,
                dry_run=dry_run,
                on_progress=lambda msg: status.update(f"[cyan]{msg}[/cyan]"),
            )

        idx_stats = None
        if reindex and not dry_run:
            with EmbeddingIndex(vcfg.resolve_index_path()) as index:
                idx_stats = rebuild_index(vcfg, tcfg, store, index)

    prefix = "[yellow](dry-run)[/yellow] " if dry_run else ""
    console.print(f"{prefix}[bold]Funnel Sync Summary[/bold]")
    console.print(f"  • Promoted to Skim (Stage 1): {len(report.promoted_to_skim)}")
    for pid, path in report.promoted_to_skim:
        console.print(f"      [green]+[/green] {pid} -> {path.name}")
    console.print(f"  • Graduated to Deep Study (Stage 2): {len(report.graduated_to_deep)}")
    for pid, path in report.graduated_to_deep:
        console.print(f"      [cyan]↑[/cyan] {pid} -> {path.name}")
    console.print(f"  • Graduated to Build/Core (Stage 3): {len(report.graduated_to_build)}")
    for pid, path in report.graduated_to_build:
        console.print(f"      [magenta]★[/magenta] {pid} -> {path.name}")
    console.print(f"  • Dropped (archived + logged): {len(report.dropped)}")
    console.print(f"  • Expired Radar notes archived: {len(report.expired_radars)}")
    console.print(f"  • Stale Skim notes archived: {len(report.archived_stale_skims)}")
    if idx_stats is not None:
        console.print(
            f"  • Recommender index refreshed ({idx_stats.total} items at {vcfg.resolve_index_path()})"
        )

    if report.notebooklm_requested:
        console.print(
            f"  • NotebookLM push checked ({len(report.notebooklm_requested)}): "
            + ", ".join(report.notebooklm_requested)
            + " — run `radar notebooklm push <paper_id>`"
        )
    for warn in report.warnings:
        console.print(f"  [yellow]Warning:[/yellow] {warn}")


@app.command("promote")
def promote_direct(
    paper_id: str = typer.Argument(
        ..., help="Paper ID (from DB, `radar search`, `arxiv:<id>`, or `doi:<doi>`)."
    ),
    provider: Optional[str] = typer.Option(
        None, "--provider", "-p", help="Skim generator backend: agy, gemini, or none."
    ),
    no_pdf: bool = typer.Option(False, "--no-pdf", help="Skip PDF download/extraction."),
    vault_config_path: Optional[Path] = typer.Option(
        None, "--vault-config", help="Custom path to vault.yaml."
    ),
) -> None:
    """Directly promote any paper into Room 2 Stage 1 (Skim Queue) with a just-in-time Skim sheet."""
    tcfg = load_topics_config()
    vcfg = load_vault_config(vault_config_path)

    with RadarStore(vcfg.resolve_db_path()) as store:
        paper = store.get_paper(paper_id)
        if paper is None:
            with err_console.status(f"[cyan]Looking up {paper_id}...[/cyan]"):
                paper = fetch_paper_by_id(paper_id)
        if paper is None:
            console.print(
                f"[red]Could not find '{paper_id}' in local DB or via arXiv/OpenAlex lookup.[/red]"
            )
            raise typer.Exit(code=1)

        with err_console.status(
            f"[cyan]Generating Stage 1 Skim sheet for {paper.title[:50]}...[/cyan]"
        ):
            out_path, gen_info = promote_paper_to_skim(
                paper,
                vcfg,
                tcfg,
                store,
                provider=provider,
                fetch_pdf=not no_pdf,
            )

    console.print(f"[green]Promoted to Skim:[/green] {out_path} [dim]({gen_info})[/dim]")


@app.command("status")
def funnel_status(
    vault_config_path: Optional[Path] = typer.Option(
        None, "--vault-config", help="Custom path to vault.yaml."
    ),
) -> None:
    """Show current paper counts across each stage and configured runtime storage paths."""
    vcfg = load_vault_config(vault_config_path)
    db_path = vcfg.resolve_db_path()
    idx_path = vcfg.resolve_index_path()

    with RadarStore(db_path) as store:
        counts = store.stage_counts()
        skim_papers = store.list_by_stage(FunnelStage.SKIM)

    table = Table(title="Progressive-Depth Funnel Status")
    table.add_column("Stage", style="bold")
    table.add_column("Count", justify="right")
    table.add_row("Stage 0 — Radar (seen)", str(counts["radar"]))
    table.add_row("Stage 1 — Skim Queue", str(counts["skim"]))
    table.add_row("Stage 2 — Deep Study", str(counts["deep"]))
    table.add_row("Stage 3 — Build / Core", str(counts["build"]))
    table.add_row("Dropped (recommender signal)", str(counts["dropped"]))
    console.print(table)


    console.print(f"\n[dim]Vault DB:[/dim] {db_path}")
    console.print(f"[dim]PDF cache:[/dim] {vcfg.resolve_pdf_cache_dir()}")
    console.print(f"[dim]Embeddings index:[/dim] {idx_path} ({'exists' if idx_path.exists() else 'not built yet'})")

    if skim_papers:
        console.print("\n[bold]Active Skim Queue:[/bold]")
        for p in skim_papers[:10]:
            console.print(f"  • {p.title} [dim]({p.paper_id})[/dim]")


@app.command("update-citations")
def update_citations_cmd(
    scope: str = typer.Option(
        "skim", "--scope", "-s", help="Which notes to refresh: skim (default), library, or all."
    ),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Preview updated citation counts without writing to notes or DB."
    ),
    vault_config_path: Optional[Path] = typer.Option(
        None, "--vault-config", help="Custom path to vault.yaml."
    ),
) -> None:
    """Query OpenAlex & Semantic Scholar to refresh citation counts for Skim (or Library) papers."""
    if scope not in {"skim", "library", "all"}:
        console.print("[red]--scope must be one of: skim, library, all.[/red]")
        raise typer.Exit(code=1)

    vcfg = load_vault_config(vault_config_path)
    with RadarStore(vcfg.resolve_db_path()) as store:
        with err_console.status(f"[cyan]Updating citations ({scope})...[/cyan]") as status:
            results = update_vault_citations(
                vcfg,
                store,
                scope=scope,  # type: ignore[arg-type]
                dry_run=dry_run,
                on_progress=lambda msg: status.update(f"[cyan]{msg}[/cyan]"),
            )

    if not results:
        console.print(f"[yellow]No paper notes found in '{scope}'.[/yellow]")
        return

    prefix = "(dry-run) " if dry_run else ""
    table = Table(title=f"{prefix}Citation Updates ({scope})")
    table.add_column("Paper", style="bold")
    table.add_column("Old", justify="right", width=6)
    table.add_column("New", justify="right", width=6)
    table.add_column("Delta", justify="right", width=7)
    table.add_column("Source", style="dim", width=16)

    for u in results:
        delta = u.new_count - u.old_count
        delta_str = f"[green]+{delta}[/green]" if delta > 0 else ("0" if u.updated else "—")
        table.add_row(
            u.title[:60],
            str(u.old_count),
            str(u.new_count) if u.updated else "?",
            delta_str,
            u.source,
        )
    console.print(table)


@app.command("telemetry")
def show_telemetry(
    period: str = typer.Option(
        "week",
        "--period",
        "-p",
        help="Focus period for operation breakdown & call filter: today, week, month, or all.",
    ),
    last: int = typer.Option(10, "--last", "-n", help="Number of most recent LLM calls to show."),
    operation: Optional[str] = typer.Option(
        None, "--operation", "-o", help="Filter by operation (e.g. curate_radar, generate_skim)."
    ),
    as_json: bool = typer.Option(False, "--json", help="Emit telemetry as JSON."),
    vault_config_path: Optional[Path] = typer.Option(
        None, "--vault-config", help="Custom path to vault.yaml."
    ),
) -> None:
    """Explore LLM token usage (today, weekly, all-time) and inspect the last N calls."""
    period_low = period.lower()
    if period_low not in {"today", "week", "month", "all"}:
        console.print("[red]--period must be one of: today, week, month, all.[/red]")
        raise typer.Exit(code=1)

    vcfg = load_vault_config(vault_config_path)
    now = datetime.now(timezone.utc)
    since_map: dict[str, datetime | None] = {
        "today": now.replace(hour=0, minute=0, second=0, microsecond=0),
        "week": now - timedelta(days=7),
        "month": now - timedelta(days=30),
        "all": None,
    }
    since = since_map[period_low]

    with RadarStore(vcfg.resolve_db_path()) as store:
        windows = store.llm_window_summary(now=now)
        focused = store.summarize_llm_usage(since=since, operation=operation)
        recent = store.recent_llm_calls(limit=last, since=since, operation=operation)

    if as_json:
        print(
            json.dumps(
                {
                    "windows": windows,
                    "focused_period": period_low,
                    "focused": focused,
                    "recent_calls": [c.model_dump(mode="json") for c in recent],
                },
                indent=2,
            )
        )
        return

    rollup = Table(title="LLM Telemetry Summary")
    rollup.add_column("Window", style="bold")
    rollup.add_column("Calls", justify="right")
    rollup.add_column("Input", justify="right")
    rollup.add_column("Output", justify="right")
    rollup.add_column("Thinking", justify="right")
    rollup.add_column("Total Tokens", justify="right", style="bold cyan")
    rollup.add_column("Avg Time", justify="right")

    for label, key in (
        ("Today (UTC)", "today"),
        ("Last 7 Days", "week"),
        ("Last 30 Days", "month"),
        ("All Time", "all"),
    ):
        w = windows[key]
        calls = int(w["calls"])  # type: ignore[arg-type]
        avg_s = (int(w["total_duration_ms"]) / 1000.0 / calls) if calls else 0.0  # type: ignore[arg-type]
        rollup.add_row(
            label,
            str(calls),
            f"{int(w['input_tokens']):,}",  # type: ignore[arg-type]
            f"{int(w['output_tokens']):,}",  # type: ignore[arg-type]
            f"{int(w['thinking_tokens']):,}",  # type: ignore[arg-type]
            f"{int(w['total_tokens']):,}",  # type: ignore[arg-type]
            f"{avg_s:.1f}s" if calls else "—",
        )
    console.print(rollup)

    by_op = focused.get("by_operation") or []
    if by_op:
        op_table = Table(title=f"Breakdown by Operation ({period_low})")
        op_table.add_column("Operation", style="bold")
        op_table.add_column("Provider")
        op_table.add_column("Calls", justify="right")
        op_table.add_column("Input", justify="right")
        op_table.add_column("Output", justify="right")
        op_table.add_column("Total", justify="right", style="cyan")
        for row in by_op:  # type: ignore[union-attr]
            op_table.add_row(
                str(row["operation"]),
                str(row["provider"]),
                str(row["calls"]),
                f"{int(row['input_tokens']):,}",
                f"{int(row['output_tokens']):,}",
                f"{int(row['total_tokens']):,}",
            )
        console.print(op_table)

    if not recent:
        console.print(f"[dim]No LLM calls recorded in period '{period_low}'.[/dim]")
        return

    calls_table = Table(title=f"Last {len(recent)} LLM Calls ({period_low})", show_lines=False)
    calls_table.add_column("Timestamp (UTC)", style="dim", width=19)
    calls_table.add_column("Operation", style="bold")
    calls_table.add_column("Provider", width=8)
    calls_table.add_column("Status", width=7)
    calls_table.add_column("In", justify="right")
    calls_table.add_column("Out", justify="right")
    calls_table.add_column("Think", justify="right")
    calls_table.add_column("Total", justify="right", style="cyan")
    calls_table.add_column("Time", justify="right", width=6)
    calls_table.add_column("Context", style="dim")

    for c in recent:
        ts_short = (c.created_at or "")[:19].replace("T", " ")
        st_str = "[green]ok[/green]" if c.status == "success" else f"[red]{c.status}[/red]"
        est_mark = "~" if c.estimated else ""
        calls_table.add_row(
            ts_short,
            c.operation,
            c.provider,
            st_str,
            f"{est_mark}{c.input_tokens:,}",
            f"{est_mark}{c.output_tokens:,}",
            f"{c.thinking_tokens:,}",
            f"{est_mark}{c.total_tokens:,}",
            f"{c.duration_ms / 1000:.1f}s",
            (c.context_label or c.error_message or "")[:36],
        )
    console.print(calls_table)



@notebooklm_app.command("push")
def notebooklm_push(
    paper_id: str = typer.Argument(..., help="Paper ID to push or stage for NotebookLM."),
    notebook_id: Optional[str] = typer.Option(
        None, "--notebook-id", help="Existing NotebookLM notebook ID (when using `nlm` CLI)."
    ),
    notebook: Optional[str] = typer.Option(
        None, "--notebook", help="Notebook title to create if --notebook-id is omitted."
    ),
    no_pdf: bool = typer.Option(False, "--no-pdf", help="Skip PDF download and push URL only."),
    vault_config_path: Optional[Path] = typer.Option(
        None, "--vault-config", help="Custom path to vault.yaml."
    ),
) -> None:
    """Push a paper on-demand to NotebookLM (or stage a clean upload bundle in vault `.data`)."""
    vcfg = load_vault_config(vault_config_path)
    with RadarStore(vcfg.resolve_db_path()) as store:
        paper = store.get_paper(paper_id) or fetch_paper_by_id(paper_id)
    if paper is None:
        console.print(f"[red]Could not find '{paper_id}'.[/red]")
        raise typer.Exit(code=1)

    res = push_to_notebooklm(
        paper,
        vcfg,
        notebook_id=notebook_id,
        notebook_title=notebook,
        fetch_pdf=not no_pdf,
    )
    style = "green" if res.pushed_via_cli else "yellow"
    console.print(f"[{style}]{res.message}[/{style}]")


@topics_app.command("list")
def topics_list() -> None:
    """List configured research topics."""
    tcfg = load_topics_config()
    table = Table(title=f"Topics ({default_topics_config_path()})")
    table.add_column("Key", style="bold cyan")
    table.add_column("Name")
    table.add_column("Enabled", width=8)
    table.add_column("Queries")
    table.add_column("Venues")

    for key, topic in tcfg.topics.items():
        table.add_row(
            key,
            topic.name,
            "yes" if topic.enabled else "no",
            ", ".join(topic.queries),
            ", ".join(topic.preferred_venues[:4])
            + ("…" if len(topic.preferred_venues) > 4 else ""),
        )
    console.print(table)



@topics_app.command("add")
def topics_add(
    key: str = typer.Argument(..., help="Short slug key, e.g. 'neuroscience'."),
    name: str = typer.Option(..., "--name", help="Human-readable topic name."),
    query: list[str] = typer.Option(..., "--query", "-q", help="Search query (repeatable)."),
    arxiv_cat: Optional[list[str]] = typer.Option(
        None, "--arxiv-cat", help="arXiv category, e.g. q-bio.NC (repeatable)."
    ),
    venue: Optional[list[str]] = typer.Option(
        None, "--venue", help="Preferred journal/conference name (repeatable)."
    ),
) -> None:
    """Add or update a research topic in config/topics.yaml."""
    tcfg = load_topics_config()
    tcfg.topics[key] = TopicConfig(
        name=name,
        enabled=True,
        queries=list(query),
        arxiv_categories=list(arxiv_cat or []),
        preferred_venues=list(venue or []),
    )
    save_topics_config(tcfg)
    console.print(f"[green]Saved topic '{key}' ({name}).[/green]")


@topics_app.command("remove")
def topics_remove(key: str = typer.Argument(..., help="Topic key to remove.")) -> None:
    """Remove a research topic from config/topics.yaml."""
    tcfg = load_topics_config()
    if key not in tcfg.topics:
        console.print(f"[red]Topic '{key}' not found.[/red]")
        raise typer.Exit(code=1)
    removed = tcfg.topics.pop(key)
    save_topics_config(tcfg)
    console.print(f"[green]Removed topic '{key}' ({removed.name}).[/green]")
