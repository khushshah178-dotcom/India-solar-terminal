"""
Persistent SQLite + FTS5 Searchable Memory Store
Stores chunked concall transcripts, Reg 33 notes, policy circulars, and
solar-sector research papers permanently for fast, zero-dependency recall.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "data" / "solar_memory.db"


def get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH))
    conn.row_factory = sqlite3.Row
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS documents (
            doc_id TEXT PRIMARY KEY,
            doc_type TEXT NOT NULL,
            title TEXT NOT NULL,
            company_id TEXT,
            period TEXT,
            source TEXT,
            page_count INTEGER,
            ingested_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
            doc_id UNINDEXED,
            doc_type,
            company_id,
            period,
            title,
            page_num UNINDEXED,
            content
        )
        """
    )
    return conn


def chunk_pages(pages: list[tuple[int, str]], max_chars: int = 1400, overlap: int = 200) -> list[tuple[int, str]]:
    chunks: list[tuple[int, str]] = []
    for page_num, text in pages:
        cleaned = re.sub(r"\s+", " ", text or "").strip()
        if not cleaned:
            continue
        start = 0
        while start < len(cleaned):
            end = min(len(cleaned), start + max_chars)
            chunks.append((page_num, cleaned[start:end]))
            if end == len(cleaned):
                break
            start = max(0, end - overlap)
    return chunks


def index_document(
    doc_id: str,
    doc_type: str,
    title: str,
    pages: list[tuple[int, str]],
    company_id: str = "SECTOR",
    period: str = "UNKNOWN",
    source: str = "Uploaded PDF",
) -> int:
    """Indexes a document's pages permanently into SQLite FTS5. Returns chunk count."""
    conn = get_conn()
    try:
        conn.execute("DELETE FROM chunks_fts WHERE doc_id = ?", (doc_id,))
        conn.execute(
            """
            INSERT OR REPLACE INTO documents
            (doc_id, doc_type, title, company_id, period, source, page_count, ingested_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                doc_id,
                doc_type,
                title,
                company_id,
                period,
                source,
                len(pages),
                datetime.utcnow().isoformat(timespec="seconds") + "Z",
            ),
        )
        chunks = chunk_pages(pages)
        conn.executemany(
            """
            INSERT INTO chunks_fts (doc_id, doc_type, company_id, period, title, page_num, content)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            [(doc_id, doc_type, company_id, period, title, p, txt) for p, txt in chunks],
        )
        conn.commit()
        return len(chunks)
    finally:
        conn.close()


def _safe_fts_query(query: str) -> str:
    tokens = [t for t in re.findall(r"[A-Za-z0-9]+", query) if len(t) >= 2]
    if not tokens:
        return ""
    return " OR ".join(f'"{t}"' for t in tokens[:10])


def search_memory(
    query: str,
    doc_types: list[str] | None = None,
    company_id: str | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Searches indexed transcripts and solar research papers using FTS5 BM25 ranking."""
    fts_q = _safe_fts_query(query)
    if not fts_q:
        return []
    conn = get_conn()
    try:
        where = ["chunks_fts MATCH ?"]
        params: list[Any] = [fts_q]
        if doc_types:
            placeholders = ",".join("?" for _ in doc_types)
            where.append(f"doc_type IN ({placeholders})")
            params.extend(doc_types)
        if company_id and company_id != "ALL":
            where.append("company_id = ?")
            params.append(company_id)
        sql = f"""
            SELECT doc_id, doc_type, company_id, period, title, page_num, content,
                   bm25(chunks_fts) AS rank
            FROM chunks_fts
            WHERE {' AND '.join(where)}
            ORDER BY rank
            LIMIT ?
        """
        params.append(limit)
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def list_documents() -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT * FROM documents ORDER BY ingested_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()
