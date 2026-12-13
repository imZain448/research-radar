"""Optional on-demand NotebookLM integration for Stage 2 Deep Study papers.

Uses the community `nlm` CLI (`notebooklm-mcp-cli`) with `--json` when installed,
reusing matching notebooks by title before creating new ones, and gracefully stages
a clean bundle (PDF + structured context Markdown) inside the vault's `.data` folder.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from research_radar.config import VaultConfig
from research_radar.models import Paper
from research_radar.sources.pdf import download_pdf, safe_filename_stem

_UUID_RE = re.compile(
    r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b"
)


@dataclass
class NotebookLMPushResult:
    pushed_via_cli: bool
    notebook: str
    bundle_dir: Path | None = None
    message: str = ""


def extract_notebook_id(raw_output: str) -> str | None:
    """Extract a notebook ID from `nlm ... --json` (or fallback UUID scan)."""
    text = raw_output.strip()
    if not text:
        return None
    try:
        data: Any = json.loads(text)
        if isinstance(data, dict):
            for key in ("id", "notebook_id", "notebookId"):
                if data.get(key):
                    return str(data[key]).strip()
            nb = data.get("notebook")
            if isinstance(nb, dict):
                for key in ("id", "notebook_id", "notebookId"):
                    if nb.get(key):
                        return str(nb[key]).strip()
    except json.JSONDecodeError:
        pass
    match = _UUID_RE.search(text)
    return match.group(0) if match else None


def find_existing_notebook_id(nlm_bin: str, title: str) -> str | None:
    """Search existing NotebookLM notebooks via `nlm notebook list --json` by exact title (case-insensitive)."""
    proc = subprocess.run(
        [nlm_bin, "notebook", "list", "--json"],
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=45,
        check=False,
    )
    if proc.returncode != 0 or not proc.stdout.strip():
        return None

    target_lower = title.strip().lower()
    try:
        payload: Any = json.loads(proc.stdout)
    except json.JSONDecodeError:
        return None

    items = payload if isinstance(payload, list) else payload.get("notebooks") or payload.get("items") or []
    for item in items:
        if not isinstance(item, dict):
            continue
        item_title = str(item.get("title") or item.get("name") or "").strip().lower()
        if item_title == target_lower:
            for key in ("id", "notebook_id", "notebookId"):
                if item.get(key):
                    return str(item[key]).strip()
    return None


def _stage_bundle(paper: Paper, vault_config: VaultConfig, fetch_pdf: bool) -> tuple[Path, Path | None]:
    bundle_dir = (
        vault_config.resolve_data_dir()
        / "notebooklm_bundles"
        / safe_filename_stem(paper.paper_id)
    )
    bundle_dir.mkdir(parents=True, exist_ok=True)
    context_md = bundle_dir / "context.md"
    context_md.write_text(
        "\n".join(
            [
                f"# {paper.title}",
                "",
                f"- **Authors:** {paper.short_authors(8)}",
                f"- **Venue:** {paper.venue or paper.source}",
                f"- **Published:** {paper.published_date.isoformat() if paper.published_date else 'n.d.'}",
                f"- **Paper ID:** `{paper.paper_id}`",
                f"- **URL:** {paper.url}",
                f"- **Topics:** {', '.join(paper.matched_topics) or 'general'}",
                "",
                "## Abstract",
                "",
                paper.abstract or "(No abstract available)",
                "",
            ]
        ),
        encoding="utf-8",
    )

    pdf_path: Path | None = None
    if fetch_pdf and paper.pdf_url:
        pdf_path = download_pdf(paper, bundle_dir)

    return bundle_dir, pdf_path


def push_to_notebooklm(
    paper: Paper,
    vault_config: VaultConfig,
    *,
    notebook_id: str | None = None,
    notebook_title: str | None = None,
    fetch_pdf: bool = True,
) -> NotebookLMPushResult:
    """Push a paper on-demand to NotebookLM via `nlm` CLI, or stage a clean drag-and-drop bundle."""
    bundle_dir, pdf_path = _stage_bundle(paper, vault_config, fetch_pdf=fetch_pdf)
    nlm_bin = shutil.which("nlm")
    target_label = notebook_id or notebook_title or "Research Deep Dive"

    if not nlm_bin:
        return NotebookLMPushResult(
            pushed_via_cli=False,
            notebook=target_label,
            bundle_dir=bundle_dir,
            message=(
                "`nlm` CLI not found on PATH. Staged ready-to-upload bundle in "
                f"{bundle_dir}. To enable direct CLI push, install `notebooklm-mcp-cli` (`nlm`)."
            ),
        )

    target_id = notebook_id
    reused = False
    if not target_id:
        existing_id = find_existing_notebook_id(nlm_bin, target_label)
        if existing_id:
            target_id = existing_id
            reused = True
        else:
            create_proc = subprocess.run(
                [nlm_bin, "notebook", "create", target_label, "--json"],
                stdin=subprocess.DEVNULL,
                capture_output=True,
                text=True,
                timeout=60,
                check=False,
            )
            detail = (create_proc.stderr or create_proc.stdout or "").strip()
            if create_proc.returncode != 0:
                return NotebookLMPushResult(
                    pushed_via_cli=False,
                    notebook=target_label,
                    bundle_dir=bundle_dir,
                    message=(
                        f"`nlm notebook create` failed (session cookie may need `nlm login`): "
                        f"{detail}. Staged bundle at {bundle_dir}."
                    ),
                )
            target_id = extract_notebook_id(create_proc.stdout)
            if not target_id:
                return NotebookLMPushResult(
                    pushed_via_cli=False,
                    notebook=target_label,
                    bundle_dir=bundle_dir,
                    message=(
                        f"Could not parse notebook ID from `nlm notebook create` output: "
                        f"{create_proc.stdout.strip()}. Staged bundle at {bundle_dir}."
                    ),
                )

    source_cmd = (
        [nlm_bin, "source", "add", target_id, "--file", str(pdf_path), "--wait", "--json"]
        if pdf_path
        else [nlm_bin, "source", "add", target_id, "--url", paper.url, "--wait", "--json"]
    )
    add_proc = subprocess.run(
        source_cmd,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    if add_proc.returncode != 0:
        detail = (add_proc.stderr or add_proc.stdout or f"exit {add_proc.returncode}").strip()
        return NotebookLMPushResult(
            pushed_via_cli=False,
            notebook=target_id,
            bundle_dir=bundle_dir,
            message=(
                f"`nlm source add` failed: {detail}. "
                f"Staged bundle at {bundle_dir}."
            ),
        )

    nb_desc = f"existing notebook '{target_label}'" if reused else f"notebook '{target_label}'"
    return NotebookLMPushResult(
        pushed_via_cli=True,
        notebook=target_id,
        bundle_dir=bundle_dir,
        message=f"Pushed {'PDF' if pdf_path else 'URL'} to {nb_desc} ({target_id}).",
    )
