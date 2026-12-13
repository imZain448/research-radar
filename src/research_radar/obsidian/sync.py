"""Room 1 <-> Room 2 progressive-depth funnel sync and cognitive-load auto-aging."""

from __future__ import annotations

import re
import shutil
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Callable

from research_radar.config import TopicsFileConfig, VaultConfig
from research_radar.llm.skim import generate_skim_sheet
from research_radar.models import FunnelStage, Paper
from research_radar.obsidian.frontmatter import (
    render_note_with_frontmatter,
    split_frontmatter,
)
from research_radar.obsidian.skim_note import slugify_title, write_skim_note
from research_radar.sources.aggregator import fetch_paper_by_id
from research_radar.sources.pdf import download_pdf, extract_pdf_text
from research_radar.store import RadarStore

_PROMOTE_CHECKED_RE = re.compile(
    r"^\s*(?:>\s*)*-\s*\[[xX]\]\s+.*?<!--\s*radar:promote:([^\s>]+)\s*-->",
    flags=re.MULTILINE,
)
_NOTEBOOKLM_CHECKED_RE = re.compile(
    r"^\s*(?:>\s*)*-\s*\[[xX]\]\s+.*?<!--\s*radar:notebooklm:([^\s>]+)\s*-->",
    flags=re.MULTILINE,
)


@dataclass
class SyncReport:
    promoted_to_skim: list[tuple[str, Path]] = field(default_factory=list)
    graduated_to_deep: list[tuple[str, Path]] = field(default_factory=list)
    graduated_to_build: list[tuple[str, Path]] = field(default_factory=list)
    dropped: list[tuple[str, Path]] = field(default_factory=list)
    expired_radars: list[Path] = field(default_factory=list)
    archived_stale_skims: list[Path] = field(default_factory=list)
    notebooklm_requested: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _parse_iso_date(value: object) -> date | None:
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, str):
        try:
            return date.fromisoformat(value.strip()[:10])
        except ValueError:
            return None
    return None


def _unique_dest(dest_dir: Path, filename: str) -> Path:
    dest_dir.mkdir(parents=True, exist_ok=True)
    candidate = dest_dir / filename
    if not candidate.exists():
        return candidate
    stem, suffix = Path(filename).stem, Path(filename).suffix
    idx = 2
    while True:
        alt = dest_dir / f"{stem}-{idx}{suffix}"
        if not alt.exists():
            return alt
        idx += 1


def _append_section_if_missing(body: str, heading: str, prompt: str) -> str:
    if heading.lower() in body.lower():
        return body
    return body.rstrip() + f"\n\n{heading}\n\n{prompt}\n"


def promote_paper_to_skim(
    paper: Paper,
    vault_config: VaultConfig,
    topics_config: TopicsFileConfig,
    store: RadarStore,
    *,
    provider: str | None = None,
    fetch_pdf: bool = True,
    pdf_cache_dir: Path | None = None,
    today: date | None = None,
    dry_run: bool = False,
) -> tuple[Path | None, str]:
    """Generate a just-in-time Stage 1 Skim sheet and write it into the vault's Skim folder."""
    full_text: str | None = None
    pdf_local_path: str | None = None

    if fetch_pdf and paper.pdf_url and not dry_run:
        # Stage 1: download ONLY into hidden `.data/pdf-tmp/` for full-text skim extraction.
        # The PDF is NOT brought into the visible vault (`Research/PDFs/`) until Stage 2 (`deep`/`build`).
        tmp_cache = pdf_cache_dir or (vault_config.resolve_data_dir() / "pdf-tmp")
        year = paper.published_date.year if paper.published_date else (today or date.today()).year
        stem = f"{year}-{slugify_title(paper.title)}"
        local_pdf = download_pdf(paper, tmp_cache, filename_stem=stem)
        if local_pdf is not None:
            full_text = extract_pdf_text(local_pdf)

    skim_sheet, gen_info = generate_skim_sheet(
        paper,
        topics_config,
        full_text=full_text,
        pdf_local_path=pdf_local_path,
        provider=provider,
        telemetry_sink=None if dry_run else store.record_llm_call,
    )

    if dry_run:
        return None, gen_info

    out_path = write_skim_note(
        paper,
        skim_sheet,
        vault_config,
        promoted_date=today,
        generator_info=gen_info,
    )
    store.upsert_paper(paper, stage=FunnelStage.SKIM)
    store.set_stage(paper.paper_id, FunnelStage.SKIM, note=f"Promoted to {out_path.name}")
    return out_path, gen_info


def _attach_vault_pdf_for_library(
    fm: dict,
    body: str,
    paper: Paper | None,
    vault_config: VaultConfig,
    *,
    fetch_pdf: bool,
    today: date,
) -> tuple[dict, str]:
    """Bring the PDF into `Research/PDFs/` ONLY on Stage 2 (`deep`) / Stage 3 (`build`) and link for PDF++."""
    if not fetch_pdf:
        return fm, body
    pdf_url = (paper.pdf_url if paper else None) or fm.get("pdf_url")
    title = (paper.title if paper else None) or str(fm.get("title") or "paper")
    paper_id = (paper.paper_id if paper else None) or str(fm.get(vault_config.frontmatter.paper_id_field) or "paper")
    pub_year = (
        paper.published_date.year
        if paper and paper.published_date
        else (int(str(fm.get("published"))[:4]) if fm.get("published") else today.year)
    )
    stem = f"{pub_year}-{slugify_title(title)}"
    vault_pdf_dir = vault_config.resolve_pdf_cache_dir()
    vault_pdf_dir.mkdir(parents=True, exist_ok=True)
    target_pdf = vault_pdf_dir / f"{stem}.pdf"

    # Reuse PDF already cached in hidden `.data/pdf-tmp/` from Stage 1 if present
    tmp_pdf = vault_config.resolve_data_dir() / "pdf-tmp" / f"{stem}.pdf"
    if not target_pdf.exists() and tmp_pdf.exists() and tmp_pdf.stat().st_size > 1024:
        shutil.move(str(tmp_pdf), str(target_pdf))
    elif not target_pdf.exists() and pdf_url:
        stub = paper or Paper(paper_id=paper_id, title=title, pdf_url=str(pdf_url))
        downloaded = download_pdf(stub, vault_pdf_dir, filename_stem=stem)
        if downloaded is not None:
            target_pdf = downloaded

    if not target_pdf.exists():
        return fm, body

    try:
        rel = target_pdf.resolve().relative_to(vault_config.vault_path.expanduser().resolve()).as_posix()
    except ValueError:
        return fm, body

    fm["pdf"] = f"[[{rel}]]"
    pdf_callout = f"> [!quote] (compact) Read in Obsidian (PDF++)\n> 📄 [[{rel}|Open PDF in Obsidian]]"
    if rel not in body:
        # Insert right after the H1 heading if present, else at top
        lines = body.splitlines()
        insert_at = 1 if lines and lines[0].startswith("# ") else 0
        lines.insert(insert_at, "")
        lines.insert(insert_at + 1, pdf_callout)
        body = "\n".join(lines)
    return fm, body


def _recover_paper_from_radar_markdown(radar_text: str, paper_id: str) -> Paper | None:
    """Offline fallback: parse title, URL, and abstract directly from a Radar card."""
    # Support both Special Callouts cards (`> [!info] (...) 1. Title`) and legacy `## 1. Title`
    blocks = re.split(
        r"(?m)^(?:##\s+\d+\.\s+|>\s*\[!info\][^\n]*?\s+\d+\.\s+)", radar_text
    )
    for sec in blocks[1:]:
        if paper_id not in sec:
            continue
        lines = [re.sub(r"^(?:>\s*)+", "", ln).strip() for ln in sec.splitlines()]
        title = lines[0] if lines else paper_id
        url_match = re.search(r"\[Paper\]\((https?://[^)]+)\)", sec)
        pdf_match = re.search(r"\[PDF\]\((https?://[^)]+)\)", sec)
        desc_lines = [
            ln
            for ln in lines[1:]
            if ln
            and not ln.startswith(
                ("**", "*", "- [", "[Paper]", "---", "<sub>", "[!")
            )
        ]
        return Paper(
            paper_id=paper_id,
            title=title,
            abstract=" ".join(desc_lines[:4]),
            url=url_match.group(1) if url_match else "",
            pdf_url=pdf_match.group(1) if pdf_match else None,
            source="radar-markdown",
            is_open_access=bool(pdf_match),
        )
    return None


def sync_vault(
    vault_config: VaultConfig,
    topics_config: TopicsFileConfig,
    store: RadarStore,
    *,
    provider: str | None = None,
    fetch_pdf: bool = True,
    today: date | None = None,
    dry_run: bool = False,
    on_progress: Callable[[str], None] | None = None,
) -> SyncReport:
    """Run all 4 idempotent funnel sync steps across Room 1 and Room 2."""
    report = SyncReport()
    current_date = today or date.today()
    fm_cfg = vault_config.frontmatter
    statuses = fm_cfg.statuses

    radar_dir = vault_config.resolve_folder("radar")
    skim_dir = vault_config.resolve_folder("skim")
    library_dir = vault_config.resolve_folder("library")
    archive_dir = vault_config.resolve_folder("archive")

    # 1. Scan Room 1 Radar notes for checked promotions & NotebookLM requests
    if radar_dir.exists():
        for md_path in sorted(radar_dir.glob("*.md")):
            text = md_path.read_text(encoding="utf-8")
            for pid in _NOTEBOOKLM_CHECKED_RE.findall(text):
                if pid not in report.notebooklm_requested:
                    report.notebooklm_requested.append(pid)

            for pid in _PROMOTE_CHECKED_RE.findall(text):
                stage = store.get_stage(pid)
                if stage in {
                    FunnelStage.SKIM,
                    FunnelStage.DEEP,
                    FunnelStage.BUILD,
                    FunnelStage.DROPPED,
                }:
                    continue
                paper = store.get_paper(pid)
                if paper is None:
                    if on_progress:
                        on_progress(f"Paper '{pid}' not in DB — looking up metadata...")
                    paper = fetch_paper_by_id(pid) or _recover_paper_from_radar_markdown(text, pid)
                if paper is None:
                    report.warnings.append(
                        f"Checked paper '{pid}' in {md_path.name} could not be resolved."
                    )
                    continue
                if on_progress:
                    on_progress(f"Promoting to Skim: {paper.title[:50]}...")
                out_path, _ = promote_paper_to_skim(
                    paper,
                    vault_config,
                    topics_config,
                    store,
                    provider=provider,
                    fetch_pdf=fetch_pdf,
                    today=current_date,
                    dry_run=dry_run,
                )
                report.promoted_to_skim.append((pid, out_path or (skim_dir / f"{pid}.md")))

    # 2. Scan Room 2 Skim notes for status transitions (deep / build / dropped) & stale aging
    if skim_dir.exists():
        for md_path in sorted(skim_dir.glob("*.md")):
            text = md_path.read_text(encoding="utf-8")
            fm, body = split_frontmatter(text)
            pid = str(fm.get(fm_cfg.paper_id_field) or "").strip()
            status = str(fm.get(fm_cfg.status_field) or "").strip().lower()
            if not pid:
                continue

            if status == statuses.deep.lower():
                dest = _unique_dest(library_dir, md_path.name)
                if not dry_run:
                    fm[fm_cfg.stage_field] = 2
                    fm["graduated_deep_on"] = current_date.isoformat()
                    paper_obj = store.get_paper(pid)
                    fm, body = _attach_vault_pdf_for_library(
                        fm, body, paper_obj, vault_config, fetch_pdf=fetch_pdf, today=current_date
                    )
                    updated_body = _append_section_if_missing(
                        body,
                        "## Deep Study Notes",
                        "- Key insights in my own words:\n- Connections to existing vault notes (`[[...]]`):\n",
                    )
                    dest.write_text(
                        render_note_with_frontmatter(fm, updated_body), encoding="utf-8"
                    )
                    md_path.unlink()
                    store.set_stage(pid, FunnelStage.DEEP, note=f"Graduated to {dest.name}")
                report.graduated_to_deep.append((pid, dest))

            elif status == statuses.build.lower():
                dest = _unique_dest(library_dir, md_path.name)
                if not dry_run:
                    fm[fm_cfg.stage_field] = 3
                    fm["graduated_build_on"] = current_date.isoformat()
                    paper_obj = store.get_paper(pid)
                    fm, body = _attach_vault_pdf_for_library(
                        fm, body, paper_obj, vault_config, fetch_pdf=fetch_pdf, today=current_date
                    )
                    updated_body = _append_section_if_missing(
                        body,
                        "## Build / Implementation Notes",
                        "- How I plan to apply or build on this:\n",
                    )
                    dest.write_text(
                        render_note_with_frontmatter(fm, updated_body), encoding="utf-8"
                    )
                    md_path.unlink()
                    store.set_stage(pid, FunnelStage.BUILD, note=f"Graduated to {dest.name}")
                report.graduated_to_build.append((pid, dest))

            elif status == statuses.dropped.lower():
                dest = _unique_dest(archive_dir / "Dropped", md_path.name)
                if not dry_run:
                    fm["dropped_on"] = current_date.isoformat()
                    dest.write_text(render_note_with_frontmatter(fm, body), encoding="utf-8")
                    md_path.unlink()
                    store.set_stage(pid, FunnelStage.DROPPED, note="Dropped from Skim")
                report.dropped.append((pid, dest))

            elif status == statuses.skim.lower():
                pinned = bool(fm.get("pinned", False))
                promoted_on = _parse_iso_date(fm.get("promoted_on"))
                if (
                    not pinned
                    and promoted_on is not None
                    and (current_date - promoted_on).days >= vault_config.retention.skim_stale_days
                ):
                    dest = _unique_dest(archive_dir / "Stale-Skim", md_path.name)
                    if not dry_run:
                        fm["archived_reason"] = "stale_skim"
                        fm["archived_on"] = current_date.isoformat()
                        dest.write_text(render_note_with_frontmatter(fm, body), encoding="utf-8")
                        md_path.unlink()
                    report.archived_stale_skims.append(dest)

    # 3. Scan Room 2 Library notes for deep -> build or deep -> dropped transitions
    if library_dir.exists():
        for md_path in sorted(library_dir.glob("*.md")):
            text = md_path.read_text(encoding="utf-8")
            fm, body = split_frontmatter(text)
            pid = str(fm.get(fm_cfg.paper_id_field) or "").strip()
            status = str(fm.get(fm_cfg.status_field) or "").strip().lower()
            if not pid:
                continue
            current_stage = store.get_stage(pid)

            if status == statuses.build.lower() and current_stage != FunnelStage.BUILD:
                if not dry_run:
                    fm[fm_cfg.stage_field] = 3
                    fm["graduated_build_on"] = current_date.isoformat()
                    updated_body = _append_section_if_missing(
                        body,
                        "## Build / Implementation Notes",
                        "- How I plan to apply or build on this:\n",
                    )
                    md_path.write_text(
                        render_note_with_frontmatter(fm, updated_body), encoding="utf-8"
                    )
                    store.set_stage(pid, FunnelStage.BUILD, note="Graduated from Deep to Build")
                report.graduated_to_build.append((pid, md_path))

            elif status == statuses.dropped.lower():
                dest = _unique_dest(archive_dir / "Dropped", md_path.name)
                if not dry_run:
                    fm["dropped_on"] = current_date.isoformat()
                    dest.write_text(render_note_with_frontmatter(fm, body), encoding="utf-8")
                    md_path.unlink()
                    store.set_stage(pid, FunnelStage.DROPPED, note="Dropped from Library")
                report.dropped.append((pid, dest))

    # 4. Auto-expire old Room 1 Radar notes (zero-guilt cleanup)
    if radar_dir.exists():
        for md_path in sorted(radar_dir.glob("*.md")):
            text = md_path.read_text(encoding="utf-8")
            fm, _ = split_frontmatter(text)
            expires = _parse_iso_date(fm.get("expires"))
            note_date = _parse_iso_date(fm.get("date")) or _parse_iso_date(md_path.stem)

            is_expired = False
            if expires is not None and current_date >= expires:
                is_expired = True
            elif (
                expires is None
                and note_date is not None
                and (current_date - note_date).days >= vault_config.retention.radar_expire_days
            ):
                is_expired = True

            if is_expired:
                dest = _unique_dest(archive_dir / "Radar", md_path.name)
                if not dry_run:
                    shutil.move(str(md_path), str(dest))
                report.expired_radars.append(dest)

    return report
