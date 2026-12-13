"""OpenAlex API connector (covers journals & conferences across AI, psych, learning sciences, physics)."""

from __future__ import annotations

from datetime import date, timedelta

import httpx

from research_radar.models import Paper

OPENALEX_WORKS_URL = "https://api.openalex.org/works"
USER_AGENT = "research-radar/0.1 (mailto:research-radar@localhost)"


def _reconstruct_abstract(inverted_index: dict[str, list[int]] | None) -> str:
    if not inverted_index:
        return ""
    positions: list[tuple[int, str]] = []
    for word, idxs in inverted_index.items():
        for idx in idxs:
            positions.append((idx, word))
    positions.sort(key=lambda pair: pair[0])
    return " ".join(word for _, word in positions)


def _clean_doi(doi: str | None) -> str | None:
    if not doi:
        return None
    doi = doi.strip()
    for prefix in ("https://doi.org/", "http://doi.org/", "doi:"):
        if doi.lower().startswith(prefix):
            doi = doi[len(prefix) :]
    return doi.lower() or None


def _parse_work(item: dict, topic_key: str | None = None) -> Paper | None:
    title = (item.get("display_name") or item.get("title") or "").strip()
    if not title:
        return None

    doi = _clean_doi(item.get("doi"))
    openalex_id = (item.get("id") or "").rsplit("/", 1)[-1]
    paper_id = f"doi:{doi}" if doi else f"openalex:{openalex_id}"

    authors = []
    for authorship in item.get("authorships") or []:
        name = (authorship.get("author") or {}).get("display_name")
        if name:
            authors.append(name)

    pub_date: date | None = None
    raw_date = item.get("publication_date")
    if raw_date:
        try:
            pub_date = date.fromisoformat(raw_date[:10])
        except ValueError:
            pub_date = None

    primary_loc = item.get("primary_location") or {}
    source_obj = primary_loc.get("source") or {}
    venue = source_obj.get("display_name")

    oa = item.get("open_access") or {}
    best_oa = item.get("best_oa_location") or {}
    pdf_url = best_oa.get("pdf_url") or primary_loc.get("pdf_url")
    landing_url = (
        primary_loc.get("landing_page_url")
        or oa.get("oa_url")
        or (f"https://doi.org/{doi}" if doi else item.get("id", ""))
    )

    abstract = _reconstruct_abstract(item.get("abstract_inverted_index"))

    return Paper(
        paper_id=paper_id,
        title=title,
        authors=authors,
        abstract=abstract,
        published_date=pub_date,
        venue=venue,
        url=landing_url or "",
        pdf_url=pdf_url,
        doi=doi,
        source="openalex",
        citation_count=int(item.get("cited_by_count") or 0),
        matched_topics=[topic_key] if topic_key else [],
        is_open_access=bool(oa.get("is_oa") or pdf_url),
    )


def search_openalex(
    query: str,
    *,
    days: int | None = 30,
    limit: int = 15,
    topic_key: str | None = None,
    timeout: float = 20.0,
) -> list[Paper]:
    """Search OpenAlex works by query and optional recency window."""
    filters = ["has_abstract:true", "type:article|preprint"]
    if days is not None and days > 0:
        since = (date.today() - timedelta(days=days)).isoformat()
        filters.append(f"from_publication_date:{since}")

    params = {
        "search": query,
        "filter": ",".join(filters),
        "sort": "relevance_score:desc",
        "per-page": min(limit, 50),
    }

    with httpx.Client(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
        resp = client.get(OPENALEX_WORKS_URL, params=params)
        resp.raise_for_status()
        payload = resp.json()

    papers: list[Paper] = []
    for item in payload.get("results") or []:
        paper = _parse_work(item, topic_key=topic_key)
        if paper is not None:
            papers.append(paper)
    return papers


def fetch_openalex_by_doi(doi: str, *, timeout: float = 15.0) -> Paper | None:
    """Exact lookup of a single work by DOI via OpenAlex."""
    clean = _clean_doi(doi)
    if not clean:
        return None
    url = f"{OPENALEX_WORKS_URL}/https://doi.org/{clean}"
    try:
        with httpx.Client(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
            resp = client.get(url)
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            return _parse_work(resp.json())
    except Exception:
        return None


def fetch_openalex_by_id(openalex_id: str, *, timeout: float = 15.0) -> Paper | None:
    """Exact lookup of a single work by OpenAlex work ID (e.g. W123456789)."""
    clean = openalex_id.strip().rsplit("/", 1)[-1]
    if not clean:
        return None
    try:
        with httpx.Client(timeout=timeout, headers={"User-Agent": USER_AGENT}) as client:
            resp = client.get(f"{OPENALEX_WORKS_URL}/{clean}")
            if resp.status_code == 404:
                return None
            resp.raise_for_status()
            return _parse_work(resp.json())
    except Exception:
        return None
