"""Just-in-time PDF download and text extraction for promoted Stage 1 papers."""

from __future__ import annotations

import re
from pathlib import Path

import httpx
from pypdf import PdfReader

from research_radar.models import Paper

USER_AGENT = "research-radar/0.1 (mailto:research-radar@localhost)"


def safe_filename_stem(paper_id: str) -> str:
    return re.sub(r"[^a-zA-Z0-9._-]+", "_", paper_id).strip("_")[:100] or "paper"


def download_pdf(
    paper: Paper,
    dest_dir: Path,
    *,
    filename_stem: str | None = None,
    timeout: float = 30.0,
) -> Path | None:
    """Download an open-access PDF if available. Returns local Path or None on failure/paywall."""
    if not paper.pdf_url:
        return None

    dest_dir.mkdir(parents=True, exist_ok=True)
    stem = filename_stem or safe_filename_stem(paper.paper_id)
    target = dest_dir / f"{stem}.pdf"
    if target.exists() and target.stat().st_size > 1024:
        return target

    try:
        with httpx.Client(
            timeout=timeout,
            follow_redirects=True,
            headers={"User-Agent": USER_AGENT},
        ) as client:
            resp = client.get(paper.pdf_url)
            resp.raise_for_status()
            content = resp.content
    except Exception:
        return None

    # Guard against HTML paywall/interstitial pages served at a PDF URL
    if not content.startswith(b"%PDF") or len(content) < 1024:
        return None

    target.write_bytes(content)
    return target


def extract_pdf_text(pdf_path: Path, *, max_chars: int = 18000) -> str:
    """Extract readable text from a PDF, prioritizing intro/methods and closing limitations."""
    try:
        reader = PdfReader(str(pdf_path))
    except Exception:
        return ""

    num_pages = len(reader.pages)
    if num_pages == 0:
        return ""

    # Read up to first 10 pages + last 2 pages (for discussion/limitations) if long
    if num_pages <= 12:
        page_indices = list(range(num_pages))
    else:
        page_indices = list(range(10)) + [num_pages - 2, num_pages - 1]

    chunks: list[str] = []
    total = 0
    for idx in page_indices:
        try:
            raw = reader.pages[idx].extract_text() or ""
        except Exception:
            continue
        cleaned = re.sub(r"[ \t]+", " ", raw)
        cleaned = re.sub(r"\n{3,}", "\n\n", cleaned).strip()
        if not cleaned:
            continue
        remaining = max_chars - total
        if remaining <= 0:
            break
        piece = cleaned[:remaining]
        chunks.append(f"--- Page {idx + 1} ---\n{piece}")
        total += len(piece)

    return "\n\n".join(chunks)
