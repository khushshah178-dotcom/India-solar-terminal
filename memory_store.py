"""
Persistent SQLite + FTS5 Searchable Memory Store (v1.3)
Stores:
- documents & chunks_fts (chunked concalls, ARs, Reg 33 notes, policy docs, research papers)
- topic_entries (normalized 12-category institutional concall rubric for apples-to-apples
  cross-company & quarter-by-quarter queries)
"""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
IST = timezone(timedelta(hours=5, minutes=30))
from pathlib import Path
from typing import Any

from period_utils import period_matches_fy, sort_periods_desc, sort_rows_by_period_desc

ROOT = Path(__file__).resolve().parent
DB_PATH = ROOT / "data" / "solar_memory.db"
DATA_DIR = str(ROOT / "data")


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


def _fts_shard_paths() -> list[Path]:
    """Returns main DB plus any FY-split solar_fts_*.db archive shards."""
    paths = [DB_PATH]
    data_dir = DB_PATH.parent
    if data_dir.exists():
        paths.extend(sorted(data_dir.glob("solar_fts_*.db")))
    return paths


def search_memory(
    query: str,
    doc_types: list[str] | None = None,
    company_id: str | None = None,
    period: str | None = None,
    limit: int = 10,
) -> list[dict[str, Any]]:
    """Searches indexed transcripts and solar research papers across main DB + FY-split FTS shards."""
    fts_q = _safe_fts_query(query)
    if not fts_q:
        return []
    where = ["chunks_fts MATCH ?"]
    base_params: list[Any] = [fts_q]
    if doc_types:
        placeholders = ",".join("?" for _ in doc_types)
        where.append(f"doc_type IN ({placeholders})")
        base_params.extend(doc_types)
    if company_id and company_id != "ALL":
        where.append("company_id = ?")
        base_params.append(company_id)
    if period and period != "ALL":
        where.append("period = ?")
        base_params.append(period)
    sql = f"""
        SELECT doc_id, doc_type, company_id, period, title, page_num, content,
               bm25(chunks_fts) AS rank
        FROM chunks_fts
        WHERE {' AND '.join(where)}
        ORDER BY rank
        LIMIT ?
    """
    results: list[dict[str, Any]] = []
    for db_p in _fts_shard_paths():
        if not db_p.exists():
            continue
        conn = sqlite3.connect(str(db_p))
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(sql, base_params + [limit]).fetchall()
            results.extend(dict(r) for r in rows)
        except sqlite3.DatabaseError:
            pass
        finally:
            conn.close()
    results.sort(key=lambda r: float(r.get("rank") or 0.0))
    return results[:limit]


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


# ==============================================================================
# v1.8 UPGRADES: Structured Financials, Identity Checks, Undo/Delete,
# Duplicate Hash Guard, Consolidated Scorecard, Data Health & Cross-Tab Diagnosis
# ==============================================================================

def ensure_v18_schema() -> None:
    """Idempotently creates financials_extracted table & doc_hash column on documents."""
    conn = get_conn()
    try:
        cols = [r["name"] for r in conn.execute("PRAGMA table_info(documents)").fetchall()]
        if "doc_hash" not in cols:
            conn.execute("ALTER TABLE documents ADD COLUMN doc_hash TEXT DEFAULT ''")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS financials_extracted (
                doc_id TEXT PRIMARY KEY,
                company_id TEXT NOT NULL,
                period TEXT NOT NULL,
                period_type TEXT DEFAULT 'ANNUAL',
                doc_type TEXT NOT NULL,
                basis TEXT DEFAULT 'CONSOLIDATED',
                units_original TEXT DEFAULT 'INR Cr',
                revenue_cr REAL,
                rm_cost_cr REAL,
                gross_profit_cr REAL,
                other_income_cr REAL,
                op_ebitda_cr REAL,
                ebitda_margin_pct REAL,
                da_cr REAL,
                finance_cost_cr REAL,
                pbt_cr REAL,
                tax_cr REAL,
                pat_cr REAL,
                eps REAL,
                equity_cr REAL,
                total_debt_cr REAL,
                cash_cr REAL,
                net_debt_cr REAL,
                receivables_cr REAL,
                inventory_cr REAL,
                payables_cr REAL,
                cwip_cr REAL,
                gross_block_cr REAL,
                total_assets_cr REAL,
                total_eq_liab_cr REAL,
                cfo_cr REAL,
                capex_cr REAL,
                fcf_cr REAL,
                export_pct REAL,
                order_book_cr REAL,
                contingent_liab_cr REAL,
                dso_days REAL,
                dio_days REAL,
                dpo_days REAL,
                net_debt_ebitda REAL,
                cfo_ebitda_pct REAL,
                rm_pct_sales REAL,
                rpt_summary TEXT DEFAULT '',
                auditor_remarks TEXT DEFAULT '',
                segment_summary TEXT DEFAULT '',
                mda_kpi_summary TEXT DEFAULT '',
                identity_status TEXT DEFAULT 'PASS',
                identity_note TEXT DEFAULT '',
                citation TEXT DEFAULT '',
                logged_at TEXT NOT NULL
            )
            """
        )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS idx_fin_co_per ON financials_extracted(company_id, period)"
        )
        conn.commit()
    finally:
        conn.close()


def _to_float(v: Any) -> float | None:
    if v is None or v == "" or str(v).strip().lower() in ("none", "n/a", "na", "null", "—", "-"):
        return None
    try:
        s = re.sub(r"[₹$,%\s,]", "", str(v))
        if not s:
            return None
        return float(s)
    except Exception:
        return None


def normalize_to_cr(val: Any, units_original: str = "INR Cr") -> float | None:
    """Converts INR Lakhs / Millions / Billions / Thousands to INR Crores (0% AI)."""
    num = _to_float(val)
    if num is None:
        return None
    u = (units_original or "INR Cr").lower()
    if "lakh" in u or "lac" in u:
        return round(num / 100.0, 2)
    if "million" in u or " mn" in u or u.endswith("mn"):
        return round(num / 10.0, 2)
    if "billion" in u or " bn" in u or u.endswith("bn"):
        return round(num * 100.0, 2)
    if "thousand" in u:
        return round(num / 10000.0, 4)
    return round(num, 2)


def run_accounting_identity_check(row: dict[str, Any], tol_pct: float = 2.0) -> tuple[str, str]:
    """
    0%-AI ±2% accounting identity, period-isolation & basis verification gate.
    Returns (status: 'PASS'|'WARN'|'PARTIAL', note).
    """
    issues: list[str] = []
    basis = str(row.get("basis", "CONSOLIDATED")).upper()
    if "STANDALONE" in basis:
        issues.append("Standalone-only basis (verify if Consolidated exists)")

    # v1.9.6: Period duration guard (reject 6M/9M/12M inside quarterly rows)
    p_type = str(row.get("period_type") or "").upper()
    p_months = row.get("period_months")
    if p_type == "QUARTERLY" and p_months is not None:
        try:
            pm = int(float(p_months))
            if pm != 3:
                issues.append(f"Period duration mismatch: {pm}M row inside QUARTERLY slot (must be 3M)")
        except Exception:
            pass

    # v1.9.6: Empty & partial extraction guards
    rev_chk = _to_float(row.get("revenue_cr"))
    ebitda_chk = _to_float(row.get("op_ebitda_cr"))
    pat_chk = _to_float(row.get("pat_cr"))
    if rev_chk is None and ebitda_chk is None and pat_chk is None:
        return "PARTIAL", "Empty extraction (no Revenue, EBITDA, or PAT) — needs re-run"
    if rev_chk is not None and ebitda_chk is None and pat_chk is None:
        return "PARTIAL", "Partial extraction (Revenue only; missing EBITDA & PAT) — needs re-run"

    assets = _to_float(row.get("total_assets_cr"))
    eq_liab = _to_float(row.get("total_eq_liab_cr"))
    if assets and eq_liab and max(abs(assets), abs(eq_liab)) > 0:
        diff_pct = abs(assets - eq_liab) / max(abs(assets), abs(eq_liab)) * 100.0
        if diff_pct > tol_pct:
            issues.append(f"BS mismatch: Assets ₹{assets:,.1f} vs Eq+Liab ₹{eq_liab:,.1f} ({diff_pct:.1f}% > ±{tol_pct:.0f}%)")

    cfo = _to_float(row.get("cfo_cr"))
    capex = _to_float(row.get("capex_cr"))
    fcf = _to_float(row.get("fcf_cr"))
    if cfo is not None and capex is not None and fcf is not None:
        exp_fcf = cfo - abs(capex)
        denom = max(abs(exp_fcf), abs(fcf), 1.0)
        diff_pct = abs(exp_fcf - fcf) / denom * 100.0
        if diff_pct > tol_pct and abs(exp_fcf - fcf) > 5.0:
            issues.append(f"FCF mismatch: CFO−Capex={exp_fcf:,.1f} vs FCF={fcf:,.1f}")

    rev = _to_float(row.get("revenue_cr"))
    ebitda = _to_float(row.get("op_ebitda_cr"))
    other_inc = _to_float(row.get("other_income_cr"))
    if rev and ebitda and ebitda > rev * 1.05:
        issues.append(f"EBITDA (₹{ebitda:,.1f}) exceeds Revenue (₹{rev:,.1f}) — check units/signs")
    if ebitda and other_inc and abs(other_inc) > abs(ebitda) * 0.5:
        issues.append("Other Income >50% of Operating EBITDA — verify non-operating items")

    if issues:
        return "WARN", " | ".join(issues)
    return "PASS", "Accounting identities within ±2%."


def save_financials_extracted(
    doc_id: str,
    company_id: str,
    period: str,
    doc_type: str,
    data: dict[str, Any],
) -> tuple[str, str]:
    """Normalizes units to INR Cr, computes ratios & runs ±2% identity check before saving."""
    ensure_v18_schema()
    if not isinstance(data, dict) or not any(data.get(k) is not None for k in ("revenue", "op_ebitda", "pat", "revenue_cr", "op_ebitda_cr", "pat_cr")):
        return ("EMPTY_SKIPPED", "All core P&L lines None — skipped to prevent blank DB rows")
    units = str(data.get("units_original") or "INR Cr").strip()
    is_annual = doc_type == "annual_report" or ("FY" in str(period).upper() and "Q" not in str(period).upper())
    period_type = "ANNUAL" if is_annual else "QUARTERLY"
    days_base = 365.0 if is_annual else 91.25

    def n(k: str) -> float | None:
        return normalize_to_cr(data.get(k), units)

    rev = n("revenue")
    rm = n("rm_cost")
    gp = n("gross_profit")
    if gp is None and rev is not None and rm is not None:
        gp = round(rev - rm, 2)
    other_inc = n("other_income")
    ebitda = n("op_ebitda")
    if ebitda is None:
        try:
            from v197_engine import backfill_ebitda_deterministic as _bf_eb
            ebitda = _bf_eb({"pbt": n("pbt"), "pat": n("pat"), "tax": n("tax"), "da": n("da"), "finance_cost": n("finance_cost"), "other_income": n("other_income")})
        except Exception:
            pass
    da = n("da")
    fin_cost = n("finance_cost")
    pbt = n("pbt")
    tax = n("tax")
    pat = n("pat")
    eps = _to_float(data.get("eps"))

    equity = n("equity")
    debt = n("total_debt")
    cash = n("cash")
    net_debt = n("net_debt")
    if net_debt is None and debt is not None and cash is not None:
        net_debt = round(debt - cash, 2)
    rec = n("receivables")
    inv = n("inventory")
    pay = n("payables")
    cwip = n("cwip")
    gb = n("gross_block")
    assets = n("total_assets")
    eq_liab = n("total_eq_liab")

    cfo = n("cfo")
    capex = n("capex")
    fcf = n("fcf")
    if fcf is None and cfo is not None and capex is not None:
        fcf = round(cfo - abs(capex), 2)

    export_pct = _to_float(data.get("export_pct"))
    order_book = n("order_book")
    cont_liab = n("contingent_liab")

    # Computed ratios (0% AI)
    ebitda_margin = round(ebitda / rev * 100.0, 2) if rev and ebitda is not None else _to_float(data.get("ebitda_margin_pct"))
    rm_pct = round(rm / rev * 100.0, 2) if rev and rm is not None else None
    dso = round(rec / rev * days_base, 1) if rev and rec is not None else None
    dio = round(inv / rm * days_base, 1) if rm and inv is not None else (round(inv / rev * days_base, 1) if rev and inv is not None else None)
    dpo = round(pay / rm * days_base, 1) if rm and pay is not None else (round(pay / rev * days_base, 1) if rev and pay is not None else None)
    nd_ebitda = round(net_debt / ebitda, 2) if ebitda and ebitda > 0 and net_debt is not None else None
    cfo_ebitda = round(cfo / ebitda * 100.0, 1) if ebitda and ebitda > 0 and cfo is not None else None

    # v1.9.6: Normalize period label & enforce quarterly period guard
    try:
        from solar_analytics_v192 import normalize_period_label as _npl
        period = _npl(period) or str(period or "").strip()
    except Exception:
        period = str(period or "").strip()

    _pm_raw = data.get("period_months")
    if _pm_raw is None:
        _pm_raw = 12 if period_type == "ANNUAL" else 3
    try:
        _pm_int = int(float(_pm_raw))
    except Exception:
        _pm_int = 12 if period_type == "ANNUAL" else 3

    row = {
        "basis": str(data.get("basis") or "CONSOLIDATED").strip().upper(),
        "period_type": period_type,
        "period_months": _pm_int,
        "revenue_cr": rev,
        "op_ebitda_cr": ebitda,
        "pat_cr": pat,
        "other_income_cr": other_inc,
        "total_assets_cr": assets,
        "total_eq_liab_cr": eq_liab,
        "cfo_cr": cfo,
        "capex_cr": capex,
        "fcf_cr": fcf,
    }
    # v1.9.6: Refuse to save empty STANDALONE rows
    if "STANDALONE" in row["basis"] and rev is None and ebitda is None and pat is None and assets is None:
        return "PARTIAL", "Skipped empty STANDALONE row (no financial figures extracted)."
    id_status, id_note = run_accounting_identity_check(row)
    try:
        from v197_engine import run_four_digit_checks as _r4d
        _qa_st, _qa_nt = _r4d(row)
        if _qa_st == "NEEDS_RERUN":
            id_status = "PARTIAL"
            id_note = _qa_nt
        elif _qa_st == "NEEDS_CHECK" and id_status == "PASS":
            id_status = "WARN"
            id_note = _qa_nt
    except Exception:
        pass
    # v1.9.6: Never slot 6M/9M/12M duration inside a QUARTERLY period_type
    if period_type == "QUARTERLY" and _pm_int != 3:
        period_type = f"OTHER_{_pm_int}M"
        id_status = "WARN"

    conn = get_conn()
    now_iso = datetime.utcnow().isoformat(timespec="seconds") + "Z"
    try:
            # v2.0 Permanent Guard A: Same-quarter dedup (keep latest doc_id only)
        try:
            conn.execute(
                "DELETE FROM financials_extracted WHERE company_id=? AND UPPER(period)=UPPER(?) AND doc_type=? AND doc_id<>?",
                (company_id, period, doc_type, doc_id),
            )
        except Exception:
            pass
        # v2.0 Permanent Guard B: Cross-period 12M-in-Q4 & Q2 6M-vs-3M check
        try:
            _p_up = str(period or "").upper().strip()
            if "Q4" in _p_up and "FY" in _p_up and rev is not None and rev > 0:
                _fy_tok = _p_up.split("FY")[-1].strip()[:2]
                _fy_row = conn.execute(
                    "SELECT revenue_cr FROM financials_extracted WHERE company_id=? AND UPPER(period)=? AND period_type='ANNUAL' AND revenue_cr>0 LIMIT 1",
                    (company_id, f"FY{_fy_tok}"),
                ).fetchone()
                if _fy_row and _fy_row[0] and rev >= 0.85 * float(_fy_row[0]):
                    period_type = "OTHER_12M"
                    id_status = "WARN"
                    id_note = f"{id_note}; 12M-in-Q4 guard: rev >= 0.85x FY{_fy_tok}" if id_note else f"12M-in-Q4 guard: rev >= 0.85x FY{_fy_tok}"
            elif "Q2" in _p_up and rev is not None and rev > 0:
                _q_revs = [
                    float(x[0]) for x in conn.execute(
                        "SELECT revenue_cr FROM financials_extracted WHERE company_id=? AND period_type='QUARTERLY' AND UPPER(period)<>? AND revenue_cr>0",
                        (company_id, _p_up),
                    ).fetchall()
                ]
                if len(_q_revs) >= 2:
                    _q_revs.sort()
                    _med = _q_revs[len(_q_revs) // 2]
                    if _med > 0 and 1.85 <= (rev / _med) <= 2.35:
                        id_status = "WARN"
                        id_note = f"{id_note}; Possible 6M H1 figure in Q2 slot ({rev/_med:.2f}x median)" if id_note else f"Possible 6M H1 figure in Q2 slot ({rev/_med:.2f}x median)"
        except Exception:
            pass
        conn.execute(
            """
            INSERT OR REPLACE INTO financials_extracted (
                doc_id, company_id, period, period_type, doc_type, basis, units_original,
                revenue_cr, rm_cost_cr, gross_profit_cr, other_income_cr, op_ebitda_cr,
                ebitda_margin_pct, da_cr, finance_cost_cr, pbt_cr, tax_cr, pat_cr, eps,
                equity_cr, total_debt_cr, cash_cr, net_debt_cr, receivables_cr, inventory_cr,
                payables_cr, cwip_cr, gross_block_cr, total_assets_cr, total_eq_liab_cr,
                cfo_cr, capex_cr, fcf_cr, export_pct, order_book_cr, contingent_liab_cr,
                dso_days, dio_days, dpo_days, net_debt_ebitda, cfo_ebitda_pct, rm_pct_sales,
                rpt_summary, auditor_remarks, segment_summary, mda_kpi_summary,
                identity_status, identity_note, citation, logged_at
            ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            """,
            (
                doc_id, company_id, period, period_type, doc_type, row["basis"], units,
                rev, rm, gp, other_inc, ebitda, ebitda_margin, da, fin_cost, pbt, tax, pat, eps,
                equity, debt, cash, net_debt, rec, inv, pay, cwip, gb, assets, eq_liab,
                cfo, capex, fcf, export_pct, order_book, cont_liab,
                dso, dio, dpo, nd_ebitda, cfo_ebitda, rm_pct,
                str(data.get("rpt_summary") or "").strip(),
                str(data.get("auditor_remarks") or "").strip(),
                str(data.get("segment_summary") or "").strip(),
                str(data.get("mda_kpi_summary") or "").strip(),
                id_status, id_note,
                str(data.get("citation") or "").strip(),
                now_iso,
            ),
        )
        conn.commit()
    finally:
        conn.close()
    return id_status, id_note


def get_financials_extracted(company_id: str | None = None, period_type: str | None = None) -> list[dict[str, Any]]:
    ensure_v18_schema()
    conn = get_conn()
    try:
        where: list[str] = []
        params: list[Any] = []
        if company_id and company_id != "ALL":
            where.append("company_id = ?")
            params.append(company_id)
        if period_type and period_type != "ALL":
            where.append("period_type = ?")
            params.append(period_type.upper())
        sql = "SELECT * FROM financials_extracted"
        if where:
            sql += " WHERE " + " AND ".join(where)
        rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
        return sort_rows_by_period_desc(rows, key="period")
    finally:
        conn.close()


def set_document_hash(doc_id: str, doc_hash: str) -> None:
    ensure_v18_schema()
    conn = get_conn()
    try:
        conn.execute("UPDATE documents SET doc_hash = ? WHERE doc_id = ?", (doc_hash, doc_id))
        conn.commit()
    finally:
        conn.close()


def find_document_by_hash(doc_hash: str) -> dict[str, Any] | None:
    if not doc_hash:
        return None
    ensure_v18_schema()
    conn = get_conn()
    try:
        row = conn.execute("SELECT * FROM documents WHERE doc_hash = ? LIMIT 1", (doc_hash,)).fetchone()
        return dict(row) if row else None
    finally:
        conn.close()


def get_doc_full_text_pages(doc_id: str) -> list[tuple[int, str]]:
    """Reconstructs cached pages from chunks_fts across main DB + FY-split FTS shards."""
    by_page: dict[int, list[str]] = {}
    for db_p in _fts_shard_paths():
        if not db_p.exists():
            continue
        conn = sqlite3.connect(str(db_p))
        conn.row_factory = sqlite3.Row
        try:
            rows = conn.execute(
                "SELECT page_num, content FROM chunks_fts WHERE doc_id = ? ORDER BY page_num ASC",
                (doc_id,),
            ).fetchall()
            for r in rows:
                pg = int(r["page_num"] or 0)
                by_page.setdefault(pg, []).append(str(r["content"] or ""))
        except sqlite3.DatabaseError:
            pass
        finally:
            conn.close()
    return [(pg, " ".join(parts)) for pg, parts in sorted(by_page.items())]


def delete_document_records(doc_id: str) -> dict[str, int]:
    """Cleanly removes all records tied to a single doc_id across every table (Undo / Remove Data)."""
    ensure_v18_schema()
    conn = get_conn()
    counts: dict[str, int] = {}
    try:
        for tbl in ("chunks_fts", "topic_entries", "filing_deep_notes", "management_promises", "financials_extracted", "documents"):
            cur = conn.execute(f"DELETE FROM {tbl} WHERE doc_id = ?", (doc_id,))
            counts[tbl] = cur.rowcount if cur.rowcount is not None else 0
        conn.commit()
        return counts
    finally:
        conn.close()


def get_scorecard_consolidated(period_filter: str | None = None) -> list[dict[str, Any]]:
    """
    Returns strictly 1 row per (company_id, quarter) across all ingested documents.
    Flags conflict=True if two documents in the same quarter disagree (e.g., UP vs DOWN).
    """
    raw = get_filing_deep_notes(company_id="ALL")
    pf = (period_filter or "").strip()
    if pf and pf.upper() != "ALL":
        if pf.upper().startswith("FY") and "Q" not in pf.upper():
            raw = [r for r in raw if period_matches_fy(r.get("quarter"), pf)]
        else:
            raw = [r for r in raw if str(r.get("quarter", "")).strip().upper() == pf.upper()]

    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in raw:
        key = (str(r.get("company_id", "")), str(r.get("quarter", "")))
        grouped.setdefault(key, []).append(r)

    # Priority: reg33_result / annual_report > concall_transcript > investor_presentation
    prio = {"reg33_result": 4, "annual_report": 3, "concall_transcript": 2, "investor_presentation": 1}
    out: list[dict[str, Any]] = []
    for (cid, qtr), rows in grouped.items():
        rows_sorted = sorted(rows, key=lambda x: (-prio.get(x.get("doc_type", ""), 0), x.get("logged_at", "")))
        primary = rows_sorted[0]
        from solar_analytics_v192 import normalize_direction as _nd
        dirs = {_nd(x.get("direction_tag", "FLAT")) for x in rows}
        conflict = len(dirs) > 1
        sources = sorted({str(x.get("doc_type", "")).replace("_", " ").title() for x in rows if x.get("doc_type")})
        tags_set: list[str] = []
        seen_t: set[str] = set()
        for x in rows_sorted:
            for t in [y.strip() for y in str(x.get("driver_tags", "")).split(",") if y.strip()]:
                if t.lower() not in seen_t:
                    seen_t.add(t.lower())
                    tags_set.append(t)
        out.append(
            {
                "company_id": cid,
                "quarter": qtr,
                "direction_tag": _nd(primary.get("direction_tag", "FLAT")),
                "conflict": conflict,
                "all_directions": "/".join(sorted(dirs)),
                "sources": ", ".join(sources),
                "doc_count": len(rows),
                "driver_tags": ", ".join(tags_set[:7]),
                "pnl_drivers": primary.get("pnl_ebitda_pat_drivers", ""),
                "bs_wc_cf": primary.get("bs_wc_cf_notes", ""),
                "one_offs": primary.get("one_offs_accounting", ""),
            }
        )
    return sort_rows_by_period_desc(out, key="quarter")


def get_data_health_matrix(companies: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Single glanceable Data Health & Coverage grid for Tab 8."""
    ensure_v18_schema()
    docs = list_documents()
    fin_rows = get_financials_extracted(company_id="ALL")
    sc = get_scorecard_consolidated(period_filter="ALL")

    docs_by_co: dict[str, list[dict[str, Any]]] = {}
    for d in docs:
        docs_by_co.setdefault(str(d.get("company_id", "")), []).append(d)
    fin_by_co: dict[str, list[dict[str, Any]]] = {}
    for f in fin_rows:
        fin_by_co.setdefault(str(f.get("company_id", "")), []).append(f)
    conf_by_co: dict[str, int] = {}
    for r in sc:
        if r.get("conflict"):
            conf_by_co[r["company_id"]] = conf_by_co.get(r["company_id"], 0) + 1

    rows: list[dict[str, Any]] = []
    for c in companies:
        cid = c["id"]
        c_docs = docs_by_co.get(cid, [])
        c_fin = fin_by_co.get(cid, [])
        n_cc = sum(1 for d in c_docs if d.get("doc_type") in ("concall_transcript", "investor_presentation"))
        n_ar = sum(1 for d in c_docs if d.get("doc_type") == "annual_report")
        n_r33 = sum(1 for d in c_docs if d.get("doc_type") == "reg33_result")
        n_warn = sum(1 for f in c_fin if f.get("identity_status") != "PASS")
        n_conf = conf_by_co.get(cid, 0)

        if n_warn > 0 or n_conf > 0:
            health = "⚠️ Needs Check"
        elif n_cc > 0 and (n_ar > 0 or n_r33 > 0):
            health = "✅ Linked"
        elif n_cc > 0 or n_ar > 0 or n_r33 > 0:
            health = "🟡 Partial"
        else:
            health = "⏭️ Missing"

        rows.append(
            {
                "Company": cid,
                "Layer": c.get("layer", ""),
                "Health": health,
                "Concalls/PPT": n_cc,
                "Annual Reports": n_ar,
                "Reg 33": n_r33,
                "Fin Checks Warn": n_warn,
                "Scorecard Conflicts": n_conf,
                "Latest Period": sort_periods_desc([d.get("period", "") for d in c_docs if d.get("period")])[0] if c_docs else "—",
            }
        )
    return rows


def build_cross_tab_diagnosis(company_id: str, period: str) -> dict[str, Any]:
    """
    0%-AI cross-tab join connecting:
      Layer 1: Audited Numbers (financials_extracted)
      Layer 2: Management Narrative (filing_deep_notes + topic_entries)
      Layer 3: Sector Peer Comparison (same period across all peers)
    """
    ensure_v18_schema()
    all_fin = get_financials_extracted(company_id="ALL")
    co_fin = next((f for f in all_fin if f["company_id"] == company_id and f["period"] == period), None)
    if not co_fin:
        co_fin = next((f for f in all_fin if f["company_id"] == company_id), None)

    peer_fins = [f for f in all_fin if f["company_id"] != company_id and f["period"] == period and f.get("ebitda_margin_pct") is not None]
    peer_med_ebitda = None
    if peer_fins:
        vals = sorted(float(f["ebitda_margin_pct"]) for f in peer_fins)
        mid = len(vals) // 2
        peer_med_ebitda = vals[mid] if len(vals) % 2 else round((vals[mid - 1] + vals[mid]) / 2.0, 2)

    all_deep = get_filing_deep_notes(company_id="ALL")
    co_deep = [d for d in all_deep if d["company_id"] == company_id and d["quarter"] == period]
    peer_deep = [d for d in all_deep if d["company_id"] != company_id and d["quarter"] == period]

    peer_dirs = {"UP": 0, "FLAT": 0, "DOWN": 0}
    for d in peer_deep:
        tg = str(d.get("direction_tag", "FLAT")).upper()
        peer_dirs[tg if tg in peer_dirs else "FLAT"] += 1

    co_dir = str(co_deep[0].get("direction_tag", "FLAT")).upper() if co_deep else "N/A"
    total_peers = sum(peer_dirs.values())
    sector_label = "Insufficient peer data"
    if total_peers >= 2:
        if co_dir == "DOWN" and peer_dirs["DOWN"] / total_peers >= 0.5:
            sector_label = "Sector-Wide Headwind"
        elif co_dir == "DOWN" and peer_dirs["UP"] / total_peers >= 0.5:
            sector_label = "Company-Specific Pressure"
        elif co_dir == "UP" and peer_dirs["UP"] / total_peers >= 0.5:
            sector_label = "Sector-Wide Tailwind"
        elif co_dir == "UP" and peer_dirs["DOWN"] / total_peers >= 0.5:
            sector_label = "Outperforming Peers"
        else:
            sector_label = "Mixed Sector Backdrop"

    return {
        "company_id": company_id,
        "period": period,
        "company_direction": co_dir,
        "signal_label": sector_label,
        "financials": co_fin,
        "deep_notes": co_deep,
        "peer_count": total_peers,
        "peer_direction_counts": peer_dirs,
        "peer_median_ebitda_pct": peer_med_ebitda,
    }


# ==============================================================================
# v1.9 SCHEMA: QUALITY FLAGS, ANNUAL REPORT 4-PASS DEEP STORE & COVERAGE MATRIX
# ==============================================================================

def ensure_v19_schema() -> None:
    """Adds quality_flag column on documents + annual_report_deep table safely."""
    ensure_v18_schema()
    with get_conn() as conn:
        cols = [r[1] for r in conn.execute("PRAGMA table_info(documents)").fetchall()]
        if "quality_flag" not in cols:
            conn.execute("ALTER TABLE documents ADD COLUMN quality_flag TEXT DEFAULT 'OK'")
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS annual_report_deep (
                doc_id TEXT PRIMARY KEY,
                company_id TEXT NOT NULL,
                fy TEXT NOT NULL,
                pass1_json TEXT,
                pass2_json TEXT,
                pass3_json TEXT,
                pass4_json TEXT,
                questions_json TEXT,
                status TEXT DEFAULT 'IN_PROGRESS',
                updated_at TEXT
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_ar_deep_co_fy ON annual_report_deep(company_id, fy)")


def set_document_quality_flag(doc_id: str, flag: str) -> None:
    ensure_v19_schema()
    with get_conn() as conn:
        conn.execute("UPDATE documents SET quality_flag = ? WHERE doc_id = ?", (str(flag or "OK"), doc_id))


def save_ar_deep_pass(
    doc_id: str,
    company_id: str,
    fy: str,
    pass_num: int,
    payload: dict[str, Any] | list[Any],
    status: str | None = None,
) -> None:
    """Saves a single pass (1..4 or 5=questions) atomically for resume-safe AR extraction."""
    ensure_v19_schema()
    col_map = {
        1: "pass1_json",
        2: "pass2_json",
        3: "pass3_json",
        4: "pass4_json",
        5: "questions_json",
    }
    col = col_map.get(pass_num)
    if not col:
        return
    now = datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")
    js = json.dumps(payload, ensure_ascii=False)
    with get_conn() as conn:
        conn.execute(
            """
            INSERT OR IGNORE INTO annual_report_deep (doc_id, company_id, fy, status, updated_at)
            VALUES (?, ?, ?, 'IN_PROGRESS', ?)
            """,
            (doc_id, company_id, fy, now),
        )
        if status:
            conn.execute(
                f"UPDATE annual_report_deep SET {col} = ?, status = ?, updated_at = ? WHERE doc_id = ?",
                (js, status, now, doc_id),
            )
        else:
            conn.execute(
                f"UPDATE annual_report_deep SET {col} = ?, updated_at = ? WHERE doc_id = ?",
                (js, now, doc_id),
            )


def get_ar_deep(company_id: str, fy: str | None = None) -> dict[str, Any] | None:
    ensure_v19_schema()
    with get_conn() as conn:
        if fy:
            row = conn.execute(
                "SELECT * FROM annual_report_deep WHERE company_id = ? AND fy = ? ORDER BY updated_at DESC LIMIT 1",
                (company_id, fy),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT * FROM annual_report_deep WHERE company_id = ? ORDER BY updated_at DESC LIMIT 1",
                (company_id,),
            ).fetchone()
    if not row:
        return None
    d = dict(row)
    def _pj(s: Any, default: Any) -> Any:
        if not s:
            return default
        try:
            return json.loads(s)
        except Exception:
            return default
    return {
        "doc_id": d["doc_id"],
        "company_id": d["company_id"],
        "fy": d["fy"],
        "status": d.get("status", "IN_PROGRESS"),
        "updated_at": d.get("updated_at", ""),
        "pass1_meta_audit": _pj(d.get("pass1_json"), {}),
        "pass2_financials": _pj(d.get("pass2_json"), {}),
        "pass3_footnotes": _pj(d.get("pass3_json"), {}),
        "pass4_ops_brsr": _pj(d.get("pass4_json"), {}),
        "questions": _pj(d.get("questions_json"), []),
    }


def list_ar_deep(company_id: str | None = None) -> list[dict[str, Any]]:
    ensure_v19_schema()
    with get_conn() as conn:
        if company_id and company_id != "ALL":
            rows = conn.execute(
                "SELECT doc_id, company_id, fy, status, updated_at FROM annual_report_deep WHERE company_id = ? ORDER BY fy DESC",
                (company_id,),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT doc_id, company_id, fy, status, updated_at FROM annual_report_deep ORDER BY company_id, fy DESC"
            ).fetchall()
    return [dict(r) for r in rows]


def delete_document_and_claims(doc_id: str, title_hint: str = "") -> dict[str, int]:
    """Deletes a document across SQLite tables AND removes linked claims in research_claims.json."""
    res = delete_document_records(doc_id)
    removed_claims = 0
    claims_path = os.path.join(DATA_DIR, "research_claims.json")
    if os.path.exists(claims_path):
        try:
            with open(claims_path, "r", encoding="utf-8") as f:
                cdata = json.load(f)
            if isinstance(cdata, dict) and isinstance(cdata.get("claims"), list):
                before = len(cdata["claims"])
                cdata["claims"] = [
                    c for c in cdata["claims"]
                    if c.get("doc_id") != doc_id and (not title_hint or title_hint.lower() not in str(c.get("source", "")).lower())
                ]
                removed_claims = before - len(cdata["claims"])
                if removed_claims > 0:
                    with open(claims_path, "w", encoding="utf-8") as f:
                        json.dump(cdata, f, indent=2, ensure_ascii=False)
        except Exception:
            pass
    if isinstance(res, dict):
        res["claims_removed"] = removed_claims
        return res
    return {"deleted": int(bool(res)), "claims_removed": removed_claims}


def get_coverage_matrix(companies: list[dict[str, Any]], as_of_fy: int = 27, as_of_q: int = 2) -> list[dict[str, Any]]:
    """
    Returns 1-row-per-company coverage matrix: Concalls saved, ARs saved, Reg 33 saved,
    Quality Flags / Needs Retry, and Missing Since Listing.
    """
    ensure_v19_schema()
    with get_conn() as conn:
        docs = conn.execute(
            "SELECT doc_id, company_id, period, doc_type, COALESCE(quality_flag, 'OK') as qf FROM documents"
        ).fetchall()
        fins = conn.execute(
            "SELECT doc_id, revenue_cr FROM financials_extracted"
        ).fetchall()
    fin_rev = {r[0]: r[1] for r in fins}
    by_co: dict[str, dict[str, Any]] = {}
    for doc_id, cid, q, dtype, qf in docs:
        rec = by_co.setdefault(cid, {"concall": set(), "ar": set(), "reg33": set(), "retry": []})
        if dtype == "concall_transcript":
            rec["concall"].add(str(q))
        elif dtype == "annual_report":
            rec["ar"].add(str(q))
        elif dtype == "reg33_result":
            rec["reg33"].add(str(q))
            if fin_rev.get(doc_id) is None:
                rec["retry"].append(f"{q} (Empty Reg33)")
        if qf and qf != "OK":
            rec["retry"].append(f"{q} ({qf})")

    rows: list[dict[str, Any]] = []
    for c in companies:
        cid = c.get("id") or c.get("symbol", "")
        rec = by_co.get(cid, {"concall": set(), "ar": set(), "reg33": set(), "retry": []})
        if not (rec["concall"] or rec["ar"] or rec["reg33"]):
            continue
        listed = str(c.get("listing_date") or "")
        rows.append({
            "Company": cid,
            "Listed": listed if listed else "Pre-2024",
            "Concalls": f"{len(rec['concall'])} saved" + (f" ({', '.join(sorted(rec['concall'])[-3:])})" if rec["concall"] else ""),
            "Annual Reports": ", ".join(sorted(rec["ar"])) if rec["ar"] else "—",
            "Reg 33": f"{len(rec['reg33'])} saved" if rec["reg33"] else "—",
            "Needs Retry": ", ".join(rec["retry"][:3]) if rec["retry"] else "✅ OK",
        })
    return rows


# ==============================================================================
# v1.9.1 SCHEMA & HELPERS (Reg 33 Deep, Concall Deep, IR Pres Deep, Lineage)
# ==============================================================================
def ensure_v191_schema() -> None:
    """Create v1.9.1 deep extraction tables and add lineage columns safely."""
    conn = get_conn()
    try:
        try:
            cols = {row[1] for row in conn.execute("PRAGMA table_info(documents)").fetchall()}
        except sqlite3.DatabaseError:
            cols = set()
        for col_name, col_ddl in (
            ("is_latest", "ALTER TABLE documents ADD COLUMN is_latest INTEGER DEFAULT 1"),
            ("filing_date_time", "ALTER TABLE documents ADD COLUMN filing_date_time TEXT DEFAULT ''"),
            ("priority_rank", "ALTER TABLE documents ADD COLUMN priority_rank INTEGER DEFAULT 4"),
        ):
            if col_name not in cols:
                try:
                    conn.execute(col_ddl)
                except sqlite3.DatabaseError:
                    pass

        conn.execute("""
            CREATE TABLE IF NOT EXISTS reg33_deep (
                doc_id TEXT PRIMARY KEY,
                company_id TEXT,
                period TEXT,
                quality_flag TEXT,
                payload_json TEXT,
                updated_at TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS concall_deep (
                doc_id TEXT PRIMARY KEY,
                company_id TEXT,
                period TEXT,
                deflection_pct REAL,
                tone_score REAL,
                payload_json TEXT,
                updated_at TEXT
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS ir_pres_deep (
                doc_id TEXT PRIMARY KEY,
                company_id TEXT,
                period TEXT,
                payload_json TEXT,
                updated_at TEXT
            )
        """)
        conn.commit()
    finally:
        conn.close()


def list_documents_by_company(company_id: str) -> list[dict[str, Any]]:
    """Return documents filtered by company_id while keeping list_documents() 0-arg intact."""
    cid = str(company_id or "").strip().upper()
    return [d for d in list_documents() if str(d.get("company_id") or "").strip().upper() == cid]


def mark_superseded_documents(company_id: str, doc_type: str, period: str, latest_doc_id: str) -> None:
    """Keep only latest_doc_id marked is_latest=1 for (company_id, doc_type, period)."""
    ensure_v191_schema()
    conn = get_conn()
    try:
        conn.execute(
            "UPDATE documents SET is_latest = 0 WHERE company_id = ? AND doc_type = ? AND period = ? AND doc_id != ?",
            (company_id, doc_type, period, latest_doc_id),
        )
        conn.execute("UPDATE documents SET is_latest = 1 WHERE doc_id = ?", (latest_doc_id,))
        conn.commit()
    finally:
        conn.close()


def save_reg33_deep(doc_id: str, company_id: str, period: str, quality_flag: str, payload: dict[str, Any]) -> None:
    ensure_v191_schema()
    conn = get_conn()
    try:
        conn.execute(
            """INSERT OR REPLACE INTO reg33_deep (doc_id, company_id, period, quality_flag, payload_json, updated_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (doc_id, company_id, period, quality_flag, json.dumps(payload, ensure_ascii=False), datetime.now(IST).isoformat()),
        )
        conn.commit()
    finally:
        conn.close()


def get_reg33_deep(company_id: str) -> list[dict[str, Any]]:
    ensure_v191_schema()
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT doc_id, company_id, period, quality_flag, payload_json, updated_at FROM reg33_deep WHERE company_id = ? ORDER BY updated_at DESC",
            (company_id,),
        ).fetchall()
        out = []
        for r in rows:
            try:
                p = json.loads(r[4] or "{}")
            except Exception:
                p = {}
            out.append({"doc_id": r[0], "company_id": r[1], "period": r[2], "quality_flag": r[3], "payload": p, "updated_at": r[5]})
        return out
    finally:
        conn.close()


def save_concall_deep(
    doc_id: str,
    company_id: str,
    period: str,
    deflection_pct: float,
    tone_score: float | None,
    payload: dict[str, Any],
) -> None:
    ensure_v191_schema()
    conn = get_conn()
    try:
        conn.execute(
            """INSERT OR REPLACE INTO concall_deep (doc_id, company_id, period, deflection_pct, tone_score, payload_json, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (doc_id, company_id, period, deflection_pct, tone_score, json.dumps(payload, ensure_ascii=False), datetime.now(IST).isoformat()),
        )
        conn.commit()
    finally:
        conn.close()


def get_concall_deep(company_id: str) -> list[dict[str, Any]]:
    try:
        ensure_v191_schema()
    except sqlite3.DatabaseError:
        return []
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT doc_id, company_id, period, deflection_pct, tone_score, payload_json, updated_at FROM concall_deep WHERE company_id = ? ORDER BY updated_at DESC",
            (company_id,),
        ).fetchall()
        out = []
        for r in rows:
            try:
                p = json.loads(r[5] or "{}")
            except Exception:
                p = {}
            out.append({"doc_id": r[0], "company_id": r[1], "period": r[2], "deflection_pct": r[3], "tone_score": r[4], "payload": p, "updated_at": r[6]})
        return out
    finally:
        conn.close()


def save_ir_pres_deep(doc_id: str, company_id: str, period: str, payload: dict[str, Any]) -> None:
    ensure_v191_schema()
    conn = get_conn()
    try:
        conn.execute(
            """INSERT OR REPLACE INTO ir_pres_deep (doc_id, company_id, period, payload_json, updated_at)
               VALUES (?, ?, ?, ?, ?)""",
            (doc_id, company_id, period, json.dumps(payload, ensure_ascii=False), datetime.now(IST).isoformat()),
        )
        conn.commit()
    finally:
        conn.close()


def get_ir_pres_deep(company_id: str) -> list[dict[str, Any]]:
    ensure_v191_schema()
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT doc_id, company_id, period, payload_json, updated_at FROM ir_pres_deep WHERE company_id = ? ORDER BY updated_at DESC",
            (company_id,),
        ).fetchall()
        out = []
        for r in rows:
            try:
                p = json.loads(r[3] or "{}")
            except Exception:
                p = {}
            out.append({"doc_id": r[0], "company_id": r[1], "period": r[2], "payload": p, "updated_at": r[4]})
        return out
    finally:
        conn.close()


# ==============================================================================
# v1.9.6: Upfront Duplicate Blocker, Reconcile DB -> Inbox & Re-Run Queue
# ==============================================================================

def _norm_period_safe(raw: str | None) -> str:
    try:
        from solar_analytics_v192 import normalize_period_label
        return normalize_period_label(raw) or str(raw or "").strip().upper()
    except Exception:
        return str(raw or "").strip().upper()


def check_doc_duplicate(
    company_id: str,
    period: str,
    doc_type: str,
    doc_hash: str | None = None,
) -> dict[str, Any] | None:
    """
    v1.9.6: Checks BOTH synced and unsynced rows in solar_memory.db.
    Returns matching doc dict if duplicate (by SHA-256 hash or normalized company+period+doc_type), else None.
    """
    if doc_hash:
        h_hit = find_document_by_hash(doc_hash)
        if h_hit:
            return {"reason": "sha256", **h_hit}
    cid = str(company_id or "").strip().upper()
    per = _norm_period_safe(period)
    dt = str(doc_type or "").strip().lower()
    if not cid or not per or not dt:
        return None
    conn = get_conn()
    try:
        rows = conn.execute(
            "SELECT doc_id, company_id, period, doc_type, title, ingested_at FROM documents WHERE UPPER(company_id) = ? AND LOWER(doc_type) = ?",
            (cid, dt),
        ).fetchall()
    finally:
        conn.close()
    for r in rows:
        r_per = _norm_period_safe(r["period"])
        if r_per == per:
            return {
                "reason": "period_match",
                "doc_id": r["doc_id"],
                "company_id": r["company_id"],
                "period": r["period"],
                "doc_type": r["doc_type"],
                "title": r["title"],
                "ingested_at": r["ingested_at"],
            }
    return None


def get_partial_or_empty_reg33_docs() -> list[dict[str, Any]]:
    """v1.9.6: Returns Reg 33 / financial rows that are empty, partial, or duration-mismatched (Needs Re-Run)."""
    ensure_v18_schema()
    conn = get_conn()
    try:
        rows = conn.execute(
            """
            SELECT doc_id, company_id, period, period_type, doc_type, basis,
                   revenue_cr, op_ebitda_cr, pat_cr, identity_status, identity_note, logged_at
            FROM financials_extracted
            WHERE identity_status = 'PARTIAL'
               OR (revenue_cr IS NULL AND op_ebitda_cr IS NULL AND pat_cr IS NULL)
               OR (revenue_cr IS NOT NULL AND op_ebitda_cr IS NULL AND pat_cr IS NULL)
               OR period_type LIKE 'OTHER_%'
            ORDER BY logged_at DESC
            """
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def reconcile_db_to_inbox(data_dir: Path | None = None) -> dict[str, Any]:
    """
    v1.9.6: Deterministic 0%-AI Reconcile DB -> Inbox scanner.
    Compares latest solar_memory.db records against data/capacity_gw.json & data/forensics.json,
    and retroactively stages any missing or newer metrics into data/pending_updates.json
    (skipping anything already PENDING / APPROVED / REJECTED with the same key).
    """
    import json
    import uuid
    from datetime import timedelta, timezone

    d_dir = Path(data_dir) if data_dir is not None else (Path(__file__).resolve().parent / "data")
    pending_path = d_dir / "pending_updates.json"
    cap_path = d_dir / "capacity_gw.json"
    for_path = d_dir / "forensics.json"

    def _rj(path: Path, default: Any) -> Any:
        try:
            return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default
        except Exception:
            return default

    pending = _rj(pending_path, {"schema_version": "1.4", "proposed_updates": [], "contradictions": [], "suggested_charts": []})
    existing = pending.get("proposed_updates", [])
    existing_keys = {
        (
            str(x.get("target_file") or ""),
            str(x.get("entity_id") or "").upper(),
            str(x.get("field") or ""),
            str(x.get("proposed_value") or ""),
        )
        for x in existing
    }

    forensics_db = _rj(for_path, {})
    for_rows = forensics_db.get("companies", {}) if isinstance(forensics_db, dict) and "companies" in forensics_db else (forensics_db if isinstance(forensics_db, dict) else {})
    cap_db = _rj(cap_path, {})
    cap_rows = cap_db.get("companies", []) if isinstance(cap_db, dict) else []
    cap_by_id = {str(r.get("id") or r.get("company_id") or "").upper(): r for r in cap_rows if isinstance(r, dict)}

    now_ist = (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d %H:%M IST")
    new_props: list[dict[str, Any]] = []

    fin_rows = get_financials_extracted()
    # Group latest valid row per company (sorted by period string desc fallback)
    def _sort_key(r: dict[str, Any]) -> tuple[int, int]:
        try:
            from period_utils import parse_period_rank
            return parse_period_rank(str(r.get("period") or ""))
        except Exception:
            return (0, 0)

    latest_by_co: dict[str, dict[str, Any]] = {}
    for r in fin_rows:
        cid = str(r.get("company_id") or "").upper()
        if not cid or str(r.get("identity_status") or "").upper() == "PARTIAL":
            continue
        if cid not in latest_by_co or _sort_key(r) > _sort_key(latest_by_co[cid]):
            latest_by_co[cid] = r

    for cid, r in latest_by_co.items():
        per = str(r.get("period") or "")
        # Stage CFO/EBITDA forensic check if present & different from forensics.json
        cfo_e = r.get("cfo_ebitda_pct")
        if cfo_e is not None:
            cur_val = None
            if isinstance(for_rows.get(cid), dict):
                cur_val = for_rows[cid].get("cfo_to_ebitda")
            key = ("forensics.json", cid, "cfo_to_ebitda", str(round(float(cfo_e), 1)))
            if key not in existing_keys and (cur_val is None or str(cur_val) != str(round(float(cfo_e), 1))):
                new_props.append({
                    "id": f"rec_for_{cid}_{uuid.uuid4().hex[:6]}",
                    "created_at_ist": now_ist,
                    "quarter": per,
                    "origin_tab": "Tab 5",
                    "item_type": "FORENSICS_UPDATE",
                    "priority": "MEDIUM",
                    "status": "PENDING",
                    "target_file": "forensics.json",
                    "entity_id": cid,
                    "field": "cfo_to_ebitda",
                    "current_value": cur_val if cur_val is not None else "Unverified",
                    "proposed_value": round(float(cfo_e), 1),
                    "citation": f"[{cid} | {per} | DB Reconcile]",
                    "note": "Retroactively staged from solar_memory.db (0% AI reconcile).",
                })
                existing_keys.add(key)

        # Stage order_book_cr if present in DB & missing/different in capacity_gw.json
        ob = r.get("order_book_cr")
        if ob is not None and cid in cap_by_id:
            cur_ob = cap_by_id[cid].get("order_book_cr")
            key = ("capacity_gw.json", cid, "order_book_cr", str(round(float(ob), 1)))
            if key not in existing_keys and (cur_ob is None or abs(float(cur_ob or 0) - float(ob)) > 1.0):
                new_props.append({
                    "id": f"rec_cap_{cid}_{uuid.uuid4().hex[:6]}",
                    "created_at_ist": now_ist,
                    "quarter": per,
                    "origin_tab": "Tab 7",
                    "item_type": "CAPACITY_UPDATE",
                    "priority": "HIGH",
                    "status": "PENDING",
                    "target_file": "capacity_gw.json",
                    "entity_id": cid,
                    "field": "order_book_cr",
                    "current_value": cur_ob if cur_ob is not None else "Missing",
                    "proposed_value": round(float(ob), 1),
                    "citation": f"[{cid} | {per} | DB Reconcile]",
                    "note": "Order book delta found in solar_memory.db vs capacity_gw.json.",
                })
                existing_keys.add(key)

    if new_props:
        pending.setdefault("proposed_updates", []).extend(new_props)
        pending_path.write_text(json.dumps(pending, indent=2, ensure_ascii=False), encoding="utf-8")

    return {
        "scanned_companies": len(latest_by_co),
        "staged_count": len(new_props),
        "total_pending": sum(1 for x in pending.get("proposed_updates", []) if x.get("status") == "PENDING"),
    }


def has_verified_filing(company_id: str, period: str, doc_type: str) -> bool:
    """v2.0 pre-flight check: returns True if (company_id, period, doc_type) already has a saved row."""
    cid = str(company_id or "").upper().strip()
    per = str(period or "").upper().strip()
    dt_s = str(doc_type or "").lower().strip()
    try:
        conn = get_conn()
        hit = conn.execute(
            "SELECT 1 FROM documents WHERE UPPER(company_id)=? AND UPPER(period)=? AND LOWER(doc_type)=? LIMIT 1",
            (cid, per, dt_s),
        ).fetchone()
        conn.close()
        return bool(hit)
    except Exception:
        return False
