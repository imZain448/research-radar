"""Standalone SQLite embeddings index stored at `vault_config.resolve_index_path()`."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path

from research_radar.recommender.embeddings import Vector

INDEX_SCHEMA = """
CREATE TABLE IF NOT EXISTS indexed_items (
    item_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    cluster TEXT NOT NULL,
    weight REAL NOT NULL,
    updated_at TEXT NOT NULL,
    provider TEXT NOT NULL,
    content_hash TEXT NOT NULL,
    vector_json TEXT NOT NULL
);
"""


@dataclass
class IndexedItem:
    item_id: str
    kind: str
    title: str
    cluster: str
    weight: float
    updated_at: str
    provider: str
    vector: Vector


def text_hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="ignore")).hexdigest()[:16]


class EmbeddingIndex:
    """Isolated embeddings database (can live at a separate `index_path` outside the vault)."""

    def __init__(self, index_path: Path) -> None:
        self.index_path = index_path
        self.index_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(index_path))
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(INDEX_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> EmbeddingIndex:
        return self

    def __exit__(self, *args: object) -> None:
        self.close()

    def get_hash(self, item_id: str, provider: str) -> str | None:
        row = self._conn.execute(
            "SELECT content_hash FROM indexed_items WHERE item_id = ? AND provider = ?",
            (item_id, provider),
        ).fetchone()
        return str(row["content_hash"]) if row else None

    def upsert(
        self,
        *,
        item_id: str,
        kind: str,
        title: str,
        cluster: str,
        weight: float,
        updated_at: str,
        provider: str,
        content_hash: str,
        vector: Vector,
    ) -> None:
        self._conn.execute(
            """
            INSERT INTO indexed_items (
                item_id, kind, title, cluster, weight, updated_at, provider, content_hash, vector_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(item_id) DO UPDATE SET
                kind = excluded.kind,
                title = excluded.title,
                cluster = excluded.cluster,
                weight = excluded.weight,
                updated_at = excluded.updated_at,
                provider = excluded.provider,
                content_hash = excluded.content_hash,
                vector_json = excluded.vector_json
            """,
            (
                item_id,
                kind,
                title,
                cluster,
                weight,
                updated_at,
                provider,
                content_hash,
                json.dumps(vector),
            ),
        )
        self._conn.commit()

    def prune_missing(self, valid_ids: set[str]) -> int:
        rows = self._conn.execute("SELECT item_id FROM indexed_items").fetchall()
        stale = [r["item_id"] for r in rows if r["item_id"] not in valid_ids]
        if stale:
            self._conn.executemany(
                "DELETE FROM indexed_items WHERE item_id = ?", [(sid,) for sid in stale]
            )
            self._conn.commit()
        return len(stale)

    def list_items(self, provider: str | None = None) -> list[IndexedItem]:
        if provider:
            rows = self._conn.execute(
                "SELECT * FROM indexed_items WHERE provider = ?", (provider,)
            ).fetchall()
        else:
            rows = self._conn.execute("SELECT * FROM indexed_items").fetchall()
        items: list[IndexedItem] = []
        for r in rows:
            items.append(
                IndexedItem(
                    item_id=r["item_id"],
                    kind=r["kind"],
                    title=r["title"],
                    cluster=r["cluster"],
                    weight=float(r["weight"]),
                    updated_at=r["updated_at"],
                    provider=r["provider"],
                    vector=json.loads(r["vector_json"]),
                )
            )
        return items

    def count(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) AS cnt FROM indexed_items").fetchone()
        return int(row["cnt"]) if row else 0
