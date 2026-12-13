"""Local SQLite store for deduplication, funnel state, and recommender signals."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from research_radar.models import FunnelStage, LLMCallMetrics, Paper


SCHEMA = """
CREATE TABLE IF NOT EXISTS papers (
    paper_id TEXT PRIMARY KEY,
    title TEXT NOT NULL,
    authors_json TEXT NOT NULL,
    abstract TEXT NOT NULL,
    published_date TEXT,
    venue TEXT,
    url TEXT NOT NULL,
    pdf_url TEXT,
    doi TEXT,
    arxiv_id TEXT,
    source TEXT NOT NULL,
    citation_count INTEGER NOT NULL DEFAULT 0,
    matched_topics_json TEXT NOT NULL,
    is_open_access INTEGER NOT NULL DEFAULT 0,
    stage TEXT NOT NULL DEFAULT 'radar',
    first_seen_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS radar_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_date TEXT NOT NULL,
    paper_ids_json TEXT NOT NULL,
    output_path TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS stage_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    paper_id TEXT NOT NULL,
    from_stage TEXT,
    to_stage TEXT NOT NULL,
    note TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (paper_id) REFERENCES papers(paper_id)
);

CREATE TABLE IF NOT EXISTS llm_calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    operation TEXT NOT NULL,
    provider TEXT NOT NULL,
    model TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'success',
    input_tokens INTEGER NOT NULL DEFAULT 0,
    output_tokens INTEGER NOT NULL DEFAULT 0,
    thinking_tokens INTEGER NOT NULL DEFAULT 0,
    cache_read_tokens INTEGER NOT NULL DEFAULT 0,
    total_tokens INTEGER NOT NULL DEFAULT 0,
    estimated INTEGER NOT NULL DEFAULT 0,
    duration_ms INTEGER NOT NULL DEFAULT 0,
    context_label TEXT NOT NULL DEFAULT '',
    error_message TEXT,
    created_at TEXT NOT NULL
);
"""


def _utcnow_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class RadarStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(db_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> RadarStore:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def seen_paper_ids(self) -> set[str]:
        rows = self._conn.execute("SELECT paper_id FROM papers").fetchall()
        return {row["paper_id"] for row in rows}

    def upsert_paper(self, paper: Paper, stage: FunnelStage = FunnelStage.RADAR) -> bool:
        """Insert a paper if new, or update metadata. Returns True if newly inserted."""
        now = _utcnow_iso()
        existing = self._conn.execute(
            "SELECT paper_id FROM papers WHERE paper_id = ?", (paper.paper_id,)
        ).fetchone()
        if existing is None:
            self._conn.execute(
                """
                INSERT INTO papers (
                    paper_id, title, authors_json, abstract, published_date, venue,
                    url, pdf_url, doi, arxiv_id, source, citation_count,
                    matched_topics_json, is_open_access, stage, first_seen_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    paper.paper_id,
                    paper.title,
                    json.dumps(paper.authors),
                    paper.abstract,
                    paper.published_date.isoformat() if paper.published_date else None,
                    paper.venue,
                    paper.url,
                    paper.pdf_url,
                    paper.doi,
                    paper.arxiv_id,
                    paper.source,
                    paper.citation_count,
                    json.dumps(paper.matched_topics),
                    int(paper.is_open_access),
                    stage.value,
                    now,
                    now,
                ),
            )
            self._conn.commit()
            return True

        self._conn.execute(
            """
            UPDATE papers
            SET citation_count = MAX(citation_count, ?),
                pdf_url = COALESCE(pdf_url, ?),
                venue = COALESCE(venue, ?),
                updated_at = ?
            WHERE paper_id = ?
            """,
            (paper.citation_count, paper.pdf_url, paper.venue, now, paper.paper_id),
        )
        self._conn.commit()
        return False

    def set_stage(self, paper_id: str, new_stage: FunnelStage, note: str = "") -> None:
        row = self._conn.execute(
            "SELECT stage FROM papers WHERE paper_id = ?", (paper_id,)
        ).fetchone()
        old_stage = row["stage"] if row else None
        now = _utcnow_iso()
        self._conn.execute(
            "UPDATE papers SET stage = ?, updated_at = ? WHERE paper_id = ?",
            (new_stage.value, now, paper_id),
        )
        self._conn.execute(
            """
            INSERT INTO stage_events (paper_id, from_stage, to_stage, note, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            (paper_id, old_stage, new_stage.value, note, now),
        )
        self._conn.commit()

    def record_radar_run(
        self, run_date: str, paper_ids: list[str], output_path: str | None = None
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO radar_runs (run_date, paper_ids_json, output_path, created_at)
            VALUES (?, ?, ?, ?)
            """,
            (run_date, json.dumps(paper_ids), output_path, _utcnow_iso()),
        )
        self._conn.commit()

    def _row_to_paper(self, row: sqlite3.Row) -> Paper:
        pub = date.fromisoformat(row["published_date"]) if row["published_date"] else None
        return Paper(
            paper_id=row["paper_id"],
            title=row["title"],
            authors=json.loads(row["authors_json"]),
            abstract=row["abstract"],
            published_date=pub,
            venue=row["venue"],
            url=row["url"],
            pdf_url=row["pdf_url"],
            doi=row["doi"],
            arxiv_id=row["arxiv_id"],
            source=row["source"],
            citation_count=int(row["citation_count"]),
            matched_topics=json.loads(row["matched_topics_json"]),
            is_open_access=bool(row["is_open_access"]),
        )

    def get_paper(self, paper_id: str) -> Paper | None:
        row = self._conn.execute(
            "SELECT * FROM papers WHERE paper_id = ?", (paper_id,)
        ).fetchone()
        return self._row_to_paper(row) if row else None

    def get_stage(self, paper_id: str) -> FunnelStage | None:
        row = self._conn.execute(
            "SELECT stage FROM papers WHERE paper_id = ?", (paper_id,)
        ).fetchone()
        return FunnelStage(row["stage"]) if row else None

    def list_by_stage(self, stage: FunnelStage) -> list[Paper]:
        rows = self._conn.execute(
            "SELECT * FROM papers WHERE stage = ? ORDER BY updated_at DESC",
            (stage.value,),
        ).fetchall()
        return [self._row_to_paper(r) for r in rows]

    def stage_counts(self) -> dict[str, int]:
        counts = {stage.value: 0 for stage in FunnelStage}
        rows = self._conn.execute(
            "SELECT stage, COUNT(*) AS cnt FROM papers GROUP BY stage"
        ).fetchall()
        for row in rows:
            counts[row["stage"]] = int(row["cnt"])
        return counts

    def update_citation_count(self, paper_id: str, citation_count: int) -> None:
        self._conn.execute(
            "UPDATE papers SET citation_count = ?, updated_at = ? WHERE paper_id = ?",
            (int(citation_count), _utcnow_iso(), paper_id),
        )
        self._conn.commit()

    def record_llm_call(self, metrics: LLMCallMetrics) -> None:
        ts = metrics.created_at or _utcnow_iso()
        self._conn.execute(
            """
            INSERT INTO llm_calls (
                operation, provider, model, status,
                input_tokens, output_tokens, thinking_tokens, cache_read_tokens, total_tokens,
                estimated, duration_ms, context_label, error_message, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                metrics.operation,
                metrics.provider,
                metrics.model,
                metrics.status,
                metrics.input_tokens,
                metrics.output_tokens,
                metrics.thinking_tokens,
                metrics.cache_read_tokens,
                metrics.total_tokens,
                int(metrics.estimated),
                metrics.duration_ms,
                metrics.context_label,
                metrics.error_message,
                ts,
            ),
        )
        self._conn.commit()

    def _row_to_llm_metrics(self, row: sqlite3.Row) -> LLMCallMetrics:
        return LLMCallMetrics(
            operation=row["operation"],
            provider=row["provider"],
            model=row["model"],
            status=row["status"],
            input_tokens=int(row["input_tokens"]),
            output_tokens=int(row["output_tokens"]),
            thinking_tokens=int(row["thinking_tokens"]),
            cache_read_tokens=int(row["cache_read_tokens"]),
            total_tokens=int(row["total_tokens"]),
            estimated=bool(row["estimated"]),
            duration_ms=int(row["duration_ms"]),
            context_label=row["context_label"],
            error_message=row["error_message"],
            created_at=row["created_at"],
        )

    def recent_llm_calls(
        self,
        *,
        limit: int = 10,
        since: datetime | None = None,
        operation: str | None = None,
    ) -> list[LLMCallMetrics]:
        clauses: list[str] = []
        params: list[object] = []
        if since is not None:
            clauses.append("created_at >= ?")
            params.append(since.isoformat())
        if operation:
            clauses.append("operation = ?")
            params.append(operation)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(limit)
        rows = self._conn.execute(
            f"SELECT * FROM llm_calls {where} ORDER BY id DESC LIMIT ?",
            params,
        ).fetchall()
        return [self._row_to_llm_metrics(r) for r in rows]

    def summarize_llm_usage(
        self,
        *,
        since: datetime | None = None,
        operation: str | None = None,
    ) -> dict[str, object]:
        clauses: list[str] = []
        params: list[object] = []
        if since is not None:
            clauses.append("created_at >= ?")
            params.append(since.isoformat())
        if operation:
            clauses.append("operation = ?")
            params.append(operation)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""

        row = self._conn.execute(
            f"""
            SELECT
                COUNT(*) AS calls,
                SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS ok_calls,
                COALESCE(SUM(input_tokens), 0) AS input_tokens,
                COALESCE(SUM(output_tokens), 0) AS output_tokens,
                COALESCE(SUM(thinking_tokens), 0) AS thinking_tokens,
                COALESCE(SUM(cache_read_tokens), 0) AS cache_read_tokens,
                COALESCE(SUM(total_tokens), 0) AS total_tokens,
                COALESCE(SUM(duration_ms), 0) AS total_duration_ms
            FROM llm_calls {where}
            """,
            params,
        ).fetchone()

        by_op_rows = self._conn.execute(
            f"""
            SELECT
                operation,
                provider,
                COUNT(*) AS calls,
                COALESCE(SUM(input_tokens), 0) AS input_tokens,
                COALESCE(SUM(output_tokens), 0) AS output_tokens,
                COALESCE(SUM(thinking_tokens), 0) AS thinking_tokens,
                COALESCE(SUM(total_tokens), 0) AS total_tokens,
                COALESCE(SUM(duration_ms), 0) AS duration_ms
            FROM llm_calls {where}
            GROUP BY operation, provider
            ORDER BY total_tokens DESC
            """,
            params,
        ).fetchall()

        return {
            "calls": int(row["calls"]),
            "ok_calls": int(row["ok_calls"] or 0),
            "input_tokens": int(row["input_tokens"]),
            "output_tokens": int(row["output_tokens"]),
            "thinking_tokens": int(row["thinking_tokens"]),
            "cache_read_tokens": int(row["cache_read_tokens"]),
            "total_tokens": int(row["total_tokens"]),
            "total_duration_ms": int(row["total_duration_ms"]),
            "by_operation": [dict(r) for r in by_op_rows],
        }

    def llm_window_summary(self, now: datetime | None = None) -> dict[str, dict[str, object]]:
        """Return today, 7-day (weekly), 30-day, and all-time usage rollups."""
        ref = now or datetime.now(timezone.utc)
        start_today = ref.replace(hour=0, minute=0, second=0, microsecond=0)
        return {
            "today": self.summarize_llm_usage(since=start_today),
            "week": self.summarize_llm_usage(since=ref - timedelta(days=7)),
            "month": self.summarize_llm_usage(since=ref - timedelta(days=30)),
            "all": self.summarize_llm_usage(),
        }
