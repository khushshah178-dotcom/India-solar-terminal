"""
Persistent SQLite + FTS5 Searchable Memory Store (v1.3)
Stores:
- documents & chunks_fts (chunked concalls, ARs, Reg 33 notes, policy docs, research papers)
- topic_entries (normalized 12-category institutional concall rubric for apples-to-apples
  cross-company & quarter-by-quarter queries)
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from period_utils import period_matches_fy, sort_periods_desc, sort_rows_by_period_desc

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
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS topic_entries (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            quarter TEXT NOT NULL,
            category TEXT NOT NULL,
            metric_basis TEXT DEFAULT 'ACTUAL',
            period_type TEXT DEFAULT 'QUARTERLY',
            summary TEXT NOT NULL,
            key_numbers TEXT,
            citation TEXT,
            logged_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_topic_co_qtr ON topic_entries(company_id, quarter)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_topic_cat ON topic_entries(category)"
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS filing_deep_notes (
            doc_id TEXT PRIMARY KEY,
            company_id TEXT NOT NULL,
            quarter TEXT NOT NULL,
            doc_type TEXT NOT NULL,
            direction_tag TEXT DEFAULT 'FLAT',
            driver_tags TEXT DEFAULT '',
            pnl_ebitda_pat_drivers TEXT DEFAULT '',
            bs_wc_cf_notes TEXT DEFAULT '',
            one_offs_accounting TEXT DEFAULT '',
            logged_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS management_promises (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            doc_id TEXT NOT NULL,
            company_id TEXT NOT NULL,
            quarter TEXT NOT NULL,
            promise TEXT NOT NULL,
            target_date TEXT DEFAULT '',
            category TEXT DEFAULT 'Execution',
            status TEXT DEFAULT 'OPEN',
            citation TEXT DEFAULT '',
            logged_at TEXT NOT NULL
        )
        """
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_deep_co_qtr ON filing_deep_notes(company_id, quarter)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_prom_co_qtr ON management_promises(company_id, quarter)"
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


def insert_topic_entries(
    doc_id: str,
    company_id: str,
    quarter: str,
    entries: list[dict[str, Any]],
) -> int:
    """Stores normalized 12-category concall topic entries (append-only per doc/category)."""
    if not entries:
        return 0
    conn = get_conn()
    now_iso = datetime.utcnow().isoformat(timespec="seconds") + "Z"
    try:
        # Remove prior entries for the exact same doc_id so re-ingesting same PDF doesn't duplicate
        conn.execute("DELETE FROM topic_entries WHERE doc_id = ?", (doc_id,))
        rows = [
            (
                doc_id,
                company_id,
                quarter,
                str(e.get("category", "General")).strip(),
                str(e.get("metric_basis", "ACTUAL")).strip().upper(),
                str(e.get("period_type", "QUARTERLY")).strip().upper(),
                str(e.get("summary", "")).strip(),
                str(e.get("key_numbers", "")).strip(),
                str(e.get("citation", "")).strip(),
                now_iso,
            )
            for e in entries
            if str(e.get("summary", "")).strip()
        ]
        conn.executemany(
            """
            INSERT INTO topic_entries
            (doc_id, company_id, quarter, category, metric_basis, period_type, summary, key_numbers, citation, logged_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            rows,
        )
        conn.commit()
        return len(rows)
    finally:
        conn.close()


def query_topic_entries(
    company_id: str | None = None,
    category: str | None = None,
) -> list[dict[str, Any]]:
    """Fast SQL lookup across companies and quarters for apples-to-apples comparisons."""
    conn = get_conn()
    try:
        where: list[str] = []
        params: list[Any] = []
        if company_id and company_id != "ALL":
            where.append("company_id = ?")
            params.append(company_id)
        if category and category != "ALL":
            where.append("category = ?")
            params.append(category)
        sql = "SELECT * FROM topic_entries"
        if where:
            sql += " WHERE " + " AND ".join(where)
        sql += " ORDER BY quarter DESC, company_id ASC, category ASC"
        rows = conn.execute(sql, params).fetchall()
        return [dict(r) for r in rows]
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
    period: str | None = None,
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

def save_filing_deep_notes(
    doc_id: str,
    company_id: str,
    quarter: str,
    doc_type: str,
    direction_tag: str = "FLAT",
    driver_tags: list[str] | str = "",
    pnl_ebitda_pat_drivers: str = "",
    bs_wc_cf_notes: str = "",
    one_offs_accounting: str = "",
) -> None:
    """Saves un-boxed deep variance & driver tags alongside the 12-category matrix."""
    conn = get_conn()
    now_iso = datetime.utcnow().isoformat(timespec="seconds") + "Z"
    tags_str = ", ".join(str(x).strip() for x in driver_tags if str(x).strip()) if isinstance(driver_tags, list) else str(driver_tags or "").strip()
    try:
        conn.execute(
            """
            INSERT OR REPLACE INTO filing_deep_notes
            (doc_id, company_id, quarter, doc_type, direction_tag, driver_tags,
             pnl_ebitda_pat_drivers, bs_wc_cf_notes, one_offs_accounting, logged_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                doc_id,
                company_id,
                quarter,
                doc_type,
                str(direction_tag or "FLAT").strip().upper(),
                tags_str,
                str(pnl_ebitda_pat_drivers or "").strip(),
                str(bs_wc_cf_notes or "").strip(),
                str(one_offs_accounting or "").strip(),
                now_iso,
            ),
        )
        conn.commit()
    finally:
        conn.close()


def get_filing_deep_notes(company_id: str | None = None) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        if company_id and company_id != "ALL":
            rows = conn.execute(
                "SELECT * FROM filing_deep_notes WHERE company_id = ? ORDER BY quarter DESC, logged_at DESC",
                (company_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM filing_deep_notes ORDER BY quarter DESC, company_id ASC"
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def save_management_promises(
    doc_id: str,
    company_id: str,
    quarter: str,
    promises: list[dict[str, Any]],
) -> int:
    if not promises:
        return 0
    conn = get_conn()
    now_iso = datetime.utcnow().isoformat(timespec="seconds") + "Z"
    try:
        conn.execute("DELETE FROM management_promises WHERE doc_id = ?", (doc_id,))
        rows = [
            (
                doc_id,
                company_id,
                quarter,
                str(p.get("promise", "")).strip(),
                str(p.get("target_date", "")).strip(),
                str(p.get("category", "Execution")).strip(),
                str(p.get("status", "OPEN")).strip().upper(),
                str(p.get("citation", "")).strip(),
                now_iso,
            )
            for p in promises
            if str(p.get("promise", "")).strip()
        ]
        if rows:
            conn.executemany(
                """
                INSERT INTO management_promises
                (doc_id, company_id, quarter, promise, target_date, category, status, citation, logged_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                rows,
            )
            conn.commit()
        return len(rows)
    finally:
        conn.close()


def get_management_promises(company_id: str | None = None) -> list[dict[str, Any]]:
    conn = get_conn()
    try:
        if company_id and company_id != "ALL":
            rows = conn.execute(
                "SELECT * FROM management_promises WHERE company_id = ? ORDER BY quarter DESC, id DESC",
                (company_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM management_promises ORDER BY quarter DESC, company_id ASC, id DESC"
            ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_ingested_periods(company_id: str, doc_type: str | None = None) -> set[str]:
    """Returns normalized period strings (e.g. 'Q1 FY27') already stored for this company."""
    conn = get_conn()
    try:
        periods: set[str] = set()
        if doc_type:
            rows = conn.execute(
                "SELECT DISTINCT period FROM documents WHERE company_id = ? AND doc_type = ?",
                (company_id, doc_type),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT DISTINCT period FROM documents WHERE company_id = ?",
                (company_id,),
            ).fetchall()
        for r in rows:
            if r["period"]:
                periods.add(str(r["period"]).strip())
        if not doc_type:
            t_rows = conn.execute(
                "SELECT DISTINCT quarter FROM topic_entries WHERE company_id = ?",
                (company_id,),
            ).fetchall()
            for r in t_rows:
                if r["quarter"]:
                    periods.add(str(r["quarter"]).strip())
        return periods
    finally:
        conn.close()


def get_company_doc_count(company_id: str, thesis_docs_count: int = 0) -> int:
    """Accurate count of ingested filings/quarters across SQLite documents, topic_entries, and thesis memory."""
    conn = get_conn()
    try:
        d_cnt = conn.execute("SELECT COUNT(DISTINCT doc_id) AS c FROM documents WHERE company_id = ?", (company_id,)).fetchone()["c"]
        t_cnt = conn.execute("SELECT COUNT(DISTINCT doc_id) AS c FROM topic_entries WHERE company_id = ?", (company_id,)).fetchone()["c"]
        return max(int(d_cnt or 0), int(t_cnt or 0), int(thesis_docs_count or 0))
    finally:
        conn.close()

def get_available_quarters(company_id: str | None = None) -> list[str]:
    """Returns distinct quarters/periods sorted strictly chronologically (newest first)."""
    conn = get_conn()
    try:
        vals: set[str] = set()
        if company_id and company_id != "ALL":
            for tbl, col in [("documents", "period"), ("topic_entries", "quarter"), ("filing_deep_notes", "quarter")]:
                for r in conn.execute(f"SELECT DISTINCT {col} FROM {tbl} WHERE company_id = ?", (company_id,)).fetchall():
                    if r[0]:
                        vals.add(str(r[0]).strip())
        else:
            for tbl, col in [("documents", "period"), ("topic_entries", "quarter"), ("filing_deep_notes", "quarter")]:
                for r in conn.execute(f"SELECT DISTINCT {col} FROM {tbl}").fetchall():
                    if r[0]:
                        vals.add(str(r[0]).strip())
        return sort_periods_desc(list(vals))
    finally:
        conn.close()


def get_sector_period_summary(period_filter: str | None = None) -> dict[str, Any]:
    """
    Live 0%-AI sector aggregation across all ingested companies for ALL quarters,
    a single quarter (e.g. 'Q2 FY27'), or an entire FY (e.g. 'FY26').
    """
    all_deep = get_filing_deep_notes(company_id="ALL")
    pf = (period_filter or "").strip()
    if not pf or pf.upper() == "ALL":
        matched = list(all_deep)
    elif pf.upper().startswith("FY") and "Q" not in pf.upper():
        matched = [r for r in all_deep if period_matches_fy(r.get("quarter"), pf)]
    else:
        matched = [r for r in all_deep if str(r.get("quarter", "")).strip().upper() == pf.upper()]
    matched = sort_rows_by_period_desc(matched, key="quarter")

    # Deduplicate to latest filing per company for scoreboard counts
    latest_by_co: dict[str, dict[str, Any]] = {}
    for r in matched:
        cid = r.get("company_id", "")
        if cid and cid not in latest_by_co:
            latest_by_co[cid] = r

    dir_counts = {"UP": 0, "FLAT": 0, "DOWN": 0}
    driver_counts: dict[str, int] = {}
    for cid, r in latest_by_co.items():
        d = str(r.get("direction_tag", "FLAT")).strip().upper()
        if d not in dir_counts:
            d = "FLAT"
        dir_counts[d] += 1
        for tg in [x.strip() for x in str(r.get("driver_tags", "")).split(",") if x.strip()]:
            driver_counts[tg] = driver_counts.get(tg, 0) + 1

    top_drivers = sorted(driver_counts.items(), key=lambda x: (-x[1], x[0]))[:12]
    companies_list = sorted(latest_by_co.keys())
    return {
        "period": pf or "ALL",
        "companies_count": len(companies_list),
        "companies_covered": companies_list,
        "total_docs": len(matched),
        "direction_counts": dir_counts,
        "top_drivers": top_drivers,
        "rows": matched,
        "latest_by_company": latest_by_co,
    }


def update_promise_status(promise_id: int, new_status: str, evidence_note: str | None = None) -> None:
    """Update a management promise's status (and append evidence note if provided)."""
    conn = get_conn()
    try:
        if evidence_note:
            row = conn.execute("SELECT citation FROM management_promises WHERE id = ?", (promise_id,)).fetchone()
            old_cit = str(row["citation"] or "").strip() if row else ""
            new_cit = f"{old_cit} · {evidence_note}".strip(" ·") if evidence_note not in old_cit else old_cit
            conn.execute(
                "UPDATE management_promises SET status = ?, citation = ? WHERE id = ?",
                (new_status, new_cit, promise_id),
            )
        else:
            conn.execute(
                "UPDATE management_promises SET status = ? WHERE id = ?",
                (new_status, promise_id),
            )
        conn.commit()
    finally:
        conn.close()
