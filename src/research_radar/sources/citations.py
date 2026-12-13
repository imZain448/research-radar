"""Live citation count lookup (OpenAlex + Semantic Scholar) and vault note updater."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Callable, Literal

import httpx

from research_radar.config import VaultConfig
from research_radar.obsidian.frontmatter import (
    render_note_with_frontmatter,
    split_frontmatter,
)
from research_radar.sources.openalex import (
    fetch_openalex_by_doi,
    fetch_openalex_by_id,
    search_openalex,
)
from research_radar.store import RadarStore

S2_PAPER_URL = "https://api.semanticscholar.org/graph/v1/paper"
USER_AGENT = "research-radar/0.1 (mailto:research-radar@localhost)"


@dataclass
class CitationUpdate:
    paper_id: str
    title: str
    note_path: Path
    old_count: int
    new_count: int
    source: str
    updated: bool


def _norm_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def _fetch_s2_citations(identifier: str, timeout: float = 12.0) -> int | None:
    try:
        with httpx.Client(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
            resp = client.get(
                f"{S2_PAPER_URL}/{identifier}",
                params={"fields": "citationCount"},
            )
            if resp.status_code != 200:
                return None
            val = resp.json().get("citationCount")
            return int(val) if val is not None else None
    except Exception:
        return None


def lookup_citation_count(
    paper_id: str,
    *,
    title: str = "",
) -> tuple[int | None, str]:
    """Fetch fresh citation count via OpenAlex (DOI / arXiv DOI / ID / title) or Semantic Scholar."""
    pid = paper_id.strip()
    low = pid.lower()

    # 1. Direct DOI lookup in OpenAlex (works for both journal DOIs and arXiv DOIs)
    if low.startswith("doi:"):
        doi = pid.split(":", 1)[1].strip()
        work = fetch_openalex_by_doi(doi)
        if work is not None:
            return work.citation_count, "openalex"
        s2 = _fetch_s2_citations(f"DOI:{doi}")
        if s2 is not None:
            return s2, "semantic-scholar"

    # 2. arXiv ID -> try OpenAlex arXiv DOI (`10.48550/arXiv.<id>`) then Semantic Scholar `ARXIV:<id>`
    if low.startswith("arxiv:"):
        arxiv_id = re.sub(r"v\d+$", "", pid.split(":", 1)[1].strip())
        work = fetch_openalex_by_doi(f"10.48550/arxiv.{arxiv_id}")
        if work is not None:
            return work.citation_count, "openalex"
        s2 = _fetch_s2_citations(f"ARXIV:{arxiv_id}")
        if s2 is not None:
            return s2, "semantic-scholar"

    # 3. Direct OpenAlex work ID
    if low.startswith("openalex:"):
        work = fetch_openalex_by_id(pid.split(":", 1)[1].strip())
        if work is not None:
            return work.citation_count, "openalex"

    # 4. Title match fallback in OpenAlex
    if title.strip():
        try:
            candidates = search_openalex(title, days=None, limit=5)
            target_norm = _norm_title(title)
            for cand in candidates:
                if _norm_title(cand.title) == target_norm:
                    return cand.citation_count, "openalex-title"
        except Exception:
            pass

    return None, "unresolved"


def update_vault_citations(
    vault_config: VaultConfig,
    store: RadarStore,
    *,
    scope: Literal["skim", "library", "all"] = "skim",
    dry_run: bool = False,
    today: date | None = None,
    lookup_fn: Callable[[str, str], tuple[int | None, str]] | None = None,
    on_progress: Callable[[str], None] | None = None,
) -> list[CitationUpdate]:
    """Refresh citation counts for notes in `Research/Skim/` (and/or `Research/Library/`)."""
    current_date = today or date.today()
    fm_cfg = vault_config.frontmatter
    folders: list[Path] = []
    if scope in ("skim", "all"):
        folders.append(vault_config.resolve_folder("skim"))
    if scope in ("library", "all"):
        folders.append(vault_config.resolve_folder("library"))

    resolver = lookup_fn or (lambda pid, title: lookup_citation_count(pid, title=title))
    updates: list[CitationUpdate] = []

    for folder in folders:
        if not folder.exists():
            continue
        for md_path in sorted(folder.glob("*.md")):
            raw = md_path.read_text(encoding="utf-8")
            fm, body = split_frontmatter(raw)
            pid = str(fm.get(fm_cfg.paper_id_field) or "").strip()
            if not pid:
                continue
            title = str(fm.get("title") or md_path.stem)
            old_count = int(fm.get("citations") or 0)

            if on_progress:
                on_progress(f"Checking citations: {title[:45]}...")

            new_count, src = resolver(pid, title)
            if new_count is None:
                updates.append(
                    CitationUpdate(
                        paper_id=pid,
                        title=title,
                        note_path=md_path,
                        old_count=old_count,
                        new_count=old_count,
                        source=src,
                        updated=False,
                    )
                )
                continue

            if not dry_run:
                fm["citations"] = new_count
                fm["citations_updated"] = current_date.isoformat()
                md_path.write_text(render_note_with_frontmatter(fm, body), encoding="utf-8")
                store.update_citation_count(pid, new_count)

            updates.append(
                CitationUpdate(
                    paper_id=pid,
                    title=title,
                    note_path=md_path,
                    old_count=old_count,
                    new_count=new_count,
                    source=src,
                    updated=True,
                )
            )

    return updates
