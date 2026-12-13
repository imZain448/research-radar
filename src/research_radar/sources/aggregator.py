"""Multi-source paper aggregation, deduplication, and lightweight heuristic scoring."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import re
from typing import Callable

from research_radar.config import TopicsFileConfig
from research_radar.models import Paper
from research_radar.sources.arxiv import fetch_arxiv_by_id, search_arxiv
from research_radar.sources.openalex import (
    fetch_openalex_by_doi,
    fetch_openalex_by_id,
    search_openalex,
)


def _normalize_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", title.lower()).strip()


def deduplicate_papers(papers: list[Paper]) -> list[Paper]:
    """Merge duplicates across OpenAlex and arXiv by paper_id, DOI, or normalized title."""
    by_key: dict[str, Paper] = {}
    title_to_key: dict[str, str] = {}

    for paper in papers:
        norm_title = _normalize_title(paper.title)
        existing_key = None
        if paper.paper_id in by_key:
            existing_key = paper.paper_id
        elif norm_title and norm_title in title_to_key:
            existing_key = title_to_key[norm_title]

        if existing_key is None:
            by_key[paper.paper_id] = paper.model_copy(deep=True)
            if norm_title:
                title_to_key[norm_title] = paper.paper_id
        else:
            existing = by_key[existing_key]
            # Merge matched topics & enrich missing fields
            for topic in paper.matched_topics:
                if topic not in existing.matched_topics:
                    existing.matched_topics.append(topic)
            if not existing.pdf_url and paper.pdf_url:
                existing.pdf_url = paper.pdf_url
                existing.is_open_access = True
            if not existing.doi and paper.doi:
                existing.doi = paper.doi
            if not existing.arxiv_id and paper.arxiv_id:
                existing.arxiv_id = paper.arxiv_id
            if (not existing.venue or existing.venue.startswith("arXiv")) and paper.venue:
                if not paper.venue.startswith("arXiv"):
                    existing.venue = paper.venue
            if len(paper.abstract) > len(existing.abstract):
                existing.abstract = paper.abstract
            existing.citation_count = max(existing.citation_count, paper.citation_count)

    return list(by_key.values())


def _is_excluded(paper: Paper, exclude_terms: list[str]) -> bool:
    haystack = f"{paper.title} {paper.abstract}".lower()
    return any(term.lower() in haystack for term in exclude_terms)


def heuristic_score(paper: Paper, config: TopicsFileConfig) -> float:
    """Fast zero-cost score used to pre-filter candidates before LLM curation."""
    score = 0.0
    # Cross-topic match is a strong signal for cross-disciplinary discovery
    score += 0.35 * min(len(paper.matched_topics), 3)

    # Preferred venue boost
    if paper.venue:
        venue_lower = paper.venue.lower()
        for topic_key in paper.matched_topics or list(config.topics.keys()):
            topic = config.topics.get(topic_key)
            if topic and any(v.lower() in venue_lower for v in topic.preferred_venues):
                score += 0.35
                break

    # Abstract quality & open access bonus
    if len(paper.abstract) >= 200:
        score += 0.15
    if paper.is_open_access:
        score += 0.05
    if paper.citation_count > 0:
        score += min(0.20, 0.04 * paper.citation_count)

    return round(min(score, 1.0), 4)


def search_papers(
    query: str,
    *,
    days: int | None = 30,
    limit: int = 15,
    sources: list[str] | None = None,
    arxiv_categories: list[str] | None = None,
    topic_key: str | None = None,
) -> list[Paper]:
    """Ad-hoc search across configured academic sources."""
    enabled = set(sources or ["openalex", "arxiv"])
    collected: list[Paper] = []

    if "openalex" in enabled:
        try:
            collected.extend(
                search_openalex(query, days=days, limit=limit, topic_key=topic_key)
            )
        except Exception:
            pass

    if "arxiv" in enabled:
        try:
            collected.extend(
                search_arxiv(
                    query,
                    categories=arxiv_categories,
                    days=days,
                    limit=limit,
                    topic_key=topic_key,
                )
            )
        except Exception:
            pass

    deduped = deduplicate_papers(collected)
    deduped.sort(
        key=lambda p: (p.published_date.toordinal() if p.published_date else 0, p.citation_count),
        reverse=True,
    )
    return deduped[:limit]


def fetch_for_topics(
    config: TopicsFileConfig,
    *,
    topic_keys: list[str] | None = None,
    days: int | None = None,
    per_query_limit: int = 8,
    on_progress: Callable[[str], None] | None = None,
) -> list[Paper]:
    """Fetch recent candidate papers in parallel for all enabled topics (or a selected subset)."""
    lookback = days if days is not None else config.radar.lookback_days
    selected = topic_keys or [k for k, t in config.topics.items() if t.enabled]
    tasks: list[tuple[str, str, str, list[str] | None]] = []

    for key in selected:
        topic = config.topics.get(key)
        if not topic or not topic.enabled:
            continue
        for query in topic.queries:
            tasks.append(("openalex", key, query, None))
            if topic.arxiv_categories:
                tasks.append(("arxiv", key, query, topic.arxiv_categories))

    def _run_task(task: tuple[str, str, str, list[str] | None]) -> list[Paper]:
        source, key, query, cats = task
        try:
            if source == "openalex":
                return search_openalex(
                    query, days=lookback, limit=per_query_limit, topic_key=key, timeout=10.0
                )
            return search_arxiv(
                query,
                categories=cats,
                days=lookback,
                limit=per_query_limit,
                topic_key=key,
                timeout=10.0,
            )
        except Exception:
            return []

    collected: list[Paper] = []
    completed = 0
    total = len(tasks)
    with ThreadPoolExecutor(max_workers=4) as pool:
        future_map = {pool.submit(_run_task, task): task for task in tasks}
        for future in as_completed(future_map):
            completed += 1
            batch = future.result()
            collected.extend(batch)
            if on_progress:
                source, key, _, _ = future_map[future]
                on_progress(f"Fetched {completed}/{total} ({source}:{key}, +{len(batch)})")

    deduped = [
        p for p in deduplicate_papers(collected) if not _is_excluded(p, config.global_exclude)
    ]
    deduped.sort(key=lambda p: heuristic_score(p, config), reverse=True)
    return deduped


def fetch_paper_by_id(paper_id: str) -> Paper | None:
    """Fetch a single paper directly by `arxiv:<id>`, `doi:<doi>`, or `openalex:<id>`."""
    pid = paper_id.strip()
    low = pid.lower()

    # Handle arXiv IDs directly (`arxiv:2612.16837`)
    if low.startswith("arxiv:"):
        arxiv_id = pid.split(":", 1)[1].strip()
        try:
            paper = fetch_arxiv_by_id(arxiv_id)
            if paper is not None:
                paper.paper_id = pid
                return paper
        except Exception:
            pass
        return None

    # Handle arXiv DOIs (`doi:10.48550/arxiv.2612.14193`) via arXiv exact lookup first!
    arxiv_doi_match = re.match(r"^doi:10\.48550/arxiv\.(.+)$", low)
    if arxiv_doi_match:
        arxiv_id = arxiv_doi_match.group(1).strip()
        try:
            paper = fetch_arxiv_by_id(arxiv_id)
            if paper is not None:
                paper.paper_id = pid
                paper.doi = pid.split(":", 1)[1].strip().lower()
                return paper
        except Exception:
            pass

    if low.startswith("doi:"):
        doi = pid.split(":", 1)[1].strip()
        paper = fetch_openalex_by_doi(doi)
        if paper is not None:
            paper.paper_id = pid
            return paper
        try:
            results = search_openalex(doi, days=None, limit=5)
            for p in results:
                if p.doi and p.doi.lower() == doi.lower():
                    p.paper_id = pid
                    return p
            if results:
                results[0].paper_id = pid
                return results[0]
        except Exception:
            pass
        return None

    if low.startswith("openalex:"):
        oid = pid.split(":", 1)[1].strip()
        paper = fetch_openalex_by_id(oid)
        if paper is not None:
            paper.paper_id = pid
            return paper

    return None
