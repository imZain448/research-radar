"""arXiv Atom API connector (fast preprints for AI, Physics, Cognitive/Neuro)."""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from datetime import date, timedelta

import httpx

from research_radar.models import Paper

ARXIV_API_URL = "https://export.arxiv.org/api/query"
ATOM_NS = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}


def _extract_arxiv_id(raw_id: str) -> str:
    # e.g., http://arxiv.org/abs/2601.12345v1 -> 2601.12345
    tail = raw_id.rstrip("/").rsplit("/", 1)[-1]
    return re.sub(r"v\d+$", "", tail)


def _clean_whitespace(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip()


def _parse_atom_entries(
    xml_text: str, *, days: int | None = None, topic_key: str | None = None
) -> list[Paper]:
    root = ET.fromstring(xml_text)
    cutoff = date.today() - timedelta(days=days) if days and days > 0 else None

    papers: list[Paper] = []
    for entry in root.findall("atom:entry", ATOM_NS):
        raw_id = entry.findtext("atom:id", default="", namespaces=ATOM_NS)
        title = _clean_whitespace(entry.findtext("atom:title", default="", namespaces=ATOM_NS))
        abstract = _clean_whitespace(entry.findtext("atom:summary", default="", namespaces=ATOM_NS))
        if not title or not raw_id:
            continue

        published_raw = entry.findtext("atom:published", default="", namespaces=ATOM_NS)
        pub_date: date | None = None
        if published_raw:
            try:
                pub_date = date.fromisoformat(published_raw[:10])
            except ValueError:
                pub_date = None

        if cutoff and pub_date and pub_date < cutoff:
            continue

        arxiv_id = _extract_arxiv_id(raw_id)
        authors = [
            _clean_whitespace(a.findtext("atom:name", default="", namespaces=ATOM_NS))
            for a in entry.findall("atom:author", ATOM_NS)
        ]
        authors = [a for a in authors if a]

        doi_raw = entry.findtext("arxiv:doi", default="", namespaces=ATOM_NS).strip()
        doi = doi_raw.lower() if doi_raw else None

        primary_cat_el = entry.find("arxiv:primary_category", ATOM_NS)
        primary_cat = primary_cat_el.attrib.get("term") if primary_cat_el is not None else None
        venue = f"arXiv ({primary_cat})" if primary_cat else "arXiv"

        pdf_url = f"https://arxiv.org/pdf/{arxiv_id}.pdf"
        url = f"https://arxiv.org/abs/{arxiv_id}"
        paper_id = f"doi:{doi}" if doi else f"arxiv:{arxiv_id}"

        papers.append(
            Paper(
                paper_id=paper_id,
                title=title,
                authors=authors,
                abstract=abstract,
                published_date=pub_date,
                venue=venue,
                url=url,
                pdf_url=pdf_url,
                doi=doi,
                arxiv_id=arxiv_id,
                source="arxiv",
                matched_topics=[topic_key] if topic_key else [],
                is_open_access=True,
            )
        )
    return papers


def search_arxiv(
    query: str,
    *,
    categories: list[str] | None = None,
    days: int | None = 30,
    limit: int = 15,
    topic_key: str | None = None,
    timeout: float = 20.0,
) -> list[Paper]:
    """Search arXiv via its public Atom API."""
    terms = [f'all:"{query}"' if " " in query else f"all:{query}"]
    if categories:
        cat_expr = " OR ".join(f"cat:{c}" for c in categories)
        terms.append(f"({cat_expr})")
    search_query = " AND ".join(terms)

    params = {
        "search_query": search_query,
        "start": 0,
        "max_results": min(limit, 50),
        "sortBy": "submittedDate",
        "sortOrder": "descending",
    }

    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        resp = client.get(ARXIV_API_URL, params=params)
        resp.raise_for_status()

    return _parse_atom_entries(resp.text, days=days, topic_key=topic_key)


def fetch_arxiv_by_id(arxiv_id: str, *, timeout: float = 15.0) -> Paper | None:
    """Exact lookup of a single paper using arXiv's `id_list` parameter."""
    clean_id = re.sub(r"v\d+$", "", arxiv_id.strip())
    if not clean_id:
        return None
    with httpx.Client(timeout=timeout, follow_redirects=True) as client:
        resp = client.get(ARXIV_API_URL, params={"id_list": clean_id})
        resp.raise_for_status()
    papers = _parse_atom_entries(resp.text, days=None)
    return papers[0] if papers else None
