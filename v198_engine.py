"""
India Solar Intelligence Terminal — v1.9.8 Engine
- 3 new additive SQLite tables (never deletes or overwrites existing data):
    1. thesis_variant_views    (Variant View + Live Kill-Switch per stock)
    2. filing_sequence         (Time-stamped Reporting-Order Advantage)
    3. thesis_revision_log     (Append-only Price-Stamped Revision Post-Mortem)
  Plus 1 helper table:
    4. company_exposure_overrides (User-verified us_export / captive_cell / dcr_mix
       so data/companies.json is never mutated on disk during deploys).
- 0%-AI deterministic logic throughout.
"""
from __future__ import annotations

import datetime as dt
import io
import json
import sqlite3
import zipfile
from pathlib import Path
from typing import Any

from memory_store import get_conn, DB_PATH

IST = dt.timezone(dt.timedelta(hours=5, minutes=30))
DATA_DIR = Path(__file__).parent / "data"

CANONICAL_EXPOSURE_LEVELS = ("Unknown", "Low", "Med", "High")
CANONICAL_KILL_METRICS = (
    "ebitda_margin_pct",
    "revenue_cr",
    "op_ebitda_cr",
    "pat_cr",
    "dso_days",
    "net_debt_ebitda",
    "capex_slip_qtrs",
)
CANONICAL_KILL_OPS = ("<", ">", "<=", ">=", "==")
CANONICAL_STANCES = ("Constructive", "Neutral", "Cautious", "Avoid")
EXPOSURE_TO_SHOCK = {
    "us_export": ("US Tariff", "45X", "FEOC", "Export"),
    "captive_cell": ("ALMM", "Cell", "Utilization"),
    "dcr_mix": ("DCR", "DCR Mix", "Silver/Copper"),
}


def _now_ist_iso() -> str:
    return dt.datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")


def _today_ist() -> str:
    return dt.datetime.now(IST).strftime("%Y-%m-%d")


def _to_float(v: Any) -> float | None:
    if v is None or v == "":
        return None
    try:
        s = str(v).replace(",", "").replace("%", "").replace("₹", "").strip()
        if s in ("—", "-", "N/A", "NA", "None"):
            return None
        return float(s)
    except Exception:
        return None


def ensure_v198_schema() -> None:
    """Creates all v1.9.8 tables additively. Safe on fresh or existing DBs."""
    try:
        conn = get_conn()
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS thesis_variant_views (
                company_id TEXT PRIMARY KEY,
                updated_at_ist TEXT,
                stance TEXT DEFAULT 'Neutral',
                consensus_view TEXT DEFAULT '',
                variant_view TEXT DEFAULT '',
                kill_switch_metric TEXT DEFAULT 'ebitda_margin_pct',
                kill_switch_op TEXT DEFAULT '<',
                kill_switch_threshold REAL,
                kill_switch_period TEXT DEFAULT '3M',
                status TEXT DEFAULT 'ACTIVE',
                last_live_value REAL,
                last_checked_period TEXT DEFAULT ''
            );

            CREATE TABLE IF NOT EXISTS filing_sequence (
                company_id TEXT,
                period TEXT,
                doc_type TEXT,
                filed_at_ist TEXT,
                date_source TEXT DEFAULT 'UPLOAD_FALLBACK',
                direction TEXT DEFAULT 'FLAT',
                key_shock_tags TEXT DEFAULT '[]',
                PRIMARY KEY (company_id, period, doc_type)
            );

            CREATE TABLE IF NOT EXISTS thesis_revision_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT,
                event_date_ist TEXT,
                event_type TEXT,
                old_value TEXT,
                new_value TEXT,
                trigger_note TEXT DEFAULT '',
                source_ref TEXT DEFAULT '',
                price_at_event REAL,
                solar_index_at_event REAL
            );

            CREATE TABLE IF NOT EXISTS company_exposure_overrides (
                company_id TEXT PRIMARY KEY,
                us_export TEXT DEFAULT 'Unknown',
                captive_cell TEXT DEFAULT 'Unknown',
                dcr_mix TEXT DEFAULT 'Unknown',
                source TEXT DEFAULT '',
                updated_at_ist TEXT
            );
            """
        )
        conn.commit()
        conn.close()
    except sqlite3.DatabaseError:
        pass


# ==============================================================================
# PRICE & SOLAR INDEX LOOKUP (for Price-Stamped Revision Log)
# ==============================================================================
def _lookup_close_and_index(company_id: str, event_date: str, prices_db: dict[str, Any] | None) -> tuple[float | None, float | None]:
    """Returns (nearest_close, solar_index_level) on or before event_date from prices_daily.json."""
    if not prices_db:
        return None, None
    cid = str(company_id).upper()
    close_val: float | None = None
    for s in prices_db.get("stocks", []):
        if str(s.get("id", "")).upper() == cid:
            hist = s.get("history") or s.get("series") or []
            if isinstance(hist, list) and hist:
                best = None
                for pt in hist:
                    d = str(pt.get("date", ""))[:10]
                    if d and d <= event_date:
                        best = _to_float(pt.get("close", pt.get("price")))
                if best is not None:
                    close_val = best
            if close_val is None:
                close_val = _to_float(s.get("price", s.get("close", s.get("last_price"))))
            break

    idx_val: float | None = None
    idx_series = prices_db.get("index_series") or []
    if isinstance(idx_series, list) and idx_series:
        for pt in idx_series:
            d = str(pt.get("date", ""))[:10]
            if d and d <= event_date:
                v = _to_float(pt.get("all_22", pt.get("index", pt.get("value"))))
                if v is not None:
                    idx_val = v
    return close_val, idx_val


def _lookup_latest_and_offset(company_id: str, start_date: str, prices_db: dict[str, Any] | None, days_ahead: int | None = None) -> tuple[float | None, float | None]:
    """Finds (stock_close, index_val) at start_date + days_ahead (or latest if days_ahead is None)."""
    if not prices_db:
        return None, None
    cid = str(company_id).upper()
    target_d = None
    if days_ahead is not None:
        try:
            target_d = (dt.date.fromisoformat(start_date[:10]) + dt.timedelta(days=days_ahead)).isoformat()
            if target_d > _today_ist():
                return None, None
        except Exception:
            return None, None

    close_val: float | None = None
    for s in prices_db.get("stocks", []):
        if str(s.get("id", "")).upper() == cid:
            if days_ahead is None:
                close_val = _to_float(s.get("price", s.get("close", s.get("last_price"))))
            else:
                hist = s.get("history") or s.get("series") or []
                for pt in hist:
                    d = str(pt.get("date", ""))[:10]
                    if d and d <= target_d:
                        close_val = _to_float(pt.get("close", pt.get("price")))
            break

    idx_val: float | None = None
    idx_series = prices_db.get("index_series") or []
    if isinstance(idx_series, list) and idx_series:
        for pt in idx_series:
            d = str(pt.get("date", ""))[:10]
            if not d:
                continue
            if target_d is None or d <= target_d:
                v = _to_float(pt.get("all_22", pt.get("index", pt.get("value"))))
                if v is not None:
                    idx_val = v
    return close_val, idx_val


# ==============================================================================
# 1. APPEND-ONLY PRICE-STAMPED REVISION LOG (with same-day dedup)
# ==============================================================================
def append_revision_log(
    company_id: str,
    event_type: str,
    old_value: str,
    new_value: str,
    trigger_note: str = "",
    source_ref: str = "",
    event_date_ist: str | None = None,
    prices_db: dict[str, Any] | None = None,
) -> bool:
    """Appends 1 immutable revision row with price + Solar Index stamp. Dedups same-day identical flips."""
    ensure_v198_schema()
    cid = str(company_id).upper()
    ev_date = (event_date_ist or _today_ist())[:10]
    ev_type = str(event_type).upper()
    old_s, new_s = str(old_value or ""), str(new_value or "")
    if old_s == new_s:
        return False
    px, idx = _lookup_close_and_index(cid, ev_date, prices_db)
    try:
        conn = get_conn()
        dup = conn.execute(
            """
            SELECT 1 FROM thesis_revision_log
            WHERE company_id=? AND event_date_ist=? AND event_type=? AND old_value=? AND new_value=?
            LIMIT 1
            """,
            (cid, ev_date, ev_type, old_s, new_s),
        ).fetchone()
        if dup:
            conn.close()
            return False
        conn.execute(
            """
            INSERT INTO thesis_revision_log
                (company_id, event_date_ist, event_type, old_value, new_value, trigger_note, source_ref, price_at_event, solar_index_at_event)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (cid, ev_date, ev_type, old_s, new_s, trigger_note[:300], source_ref[:160], px, idx),
        )
        conn.commit()
        conn.close()
        return True
    except sqlite3.DatabaseError:
        return False


def get_revision_log_with_returns(
    company_id: str | None = None,
    prices_db: dict[str, Any] | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    """Reads revision log and computes 30D / 90D / Since / Alpha dynamically at read time (0% AI)."""
    ensure_v198_schema()
    try:
        conn = get_conn()
        if company_id:
            rows = conn.execute(
                """
                SELECT id, company_id, event_date_ist, event_type, old_value, new_value,
                       trigger_note, source_ref, price_at_event, solar_index_at_event
                FROM thesis_revision_log
                WHERE company_id=?
                ORDER BY event_date_ist DESC, id DESC LIMIT ?
                """,
                (str(company_id).upper(), limit),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT id, company_id, event_date_ist, event_type, old_value, new_value,
                       trigger_note, source_ref, price_at_event, solar_index_at_event
                FROM thesis_revision_log
                ORDER BY event_date_ist DESC, id DESC LIMIT ?
                """,
                (limit,),
            ).fetchall()
        conn.close()
    except sqlite3.DatabaseError:
        return []

    out: list[dict[str, Any]] = []
    for r in rows:
        rid, cid, ev_d, ev_t, ov, nv, note, sref, px0, idx0 = r
        px_30, _ = _lookup_latest_and_offset(cid, ev_d, prices_db, 30)
        px_90, _ = _lookup_latest_and_offset(cid, ev_d, prices_db, 90)
        px_now, idx_now = _lookup_latest_and_offset(cid, ev_d, prices_db, None)

        def _pct(a: float | None, b: float | None) -> float | None:
            if a and b and a > 0:
                return round((b / a - 1.0) * 100.0, 2)
            return None

        r30 = _pct(px0, px_30)
        r90 = _pct(px0, px_90)
        r_since = _pct(px0, px_now)
        idx_since = _pct(idx0, idx_now)
        alpha = round(r_since - idx_since, 2) if (r_since is not None and idx_since is not None) else None

        out.append({
            "id": rid,
            "company_id": cid,
            "event_date_ist": ev_d,
            "event_type": ev_t,
            "old_value": ov,
            "new_value": nv,
            "trigger_note": note,
            "source_ref": sref,
            "price_at_event": px0,
            "ret_30d_pct": r30,
            "ret_90d_pct": r90,
            "ret_since_pct": r_since,
            "alpha_since_pct": alpha,
        })
    return out


# ==============================================================================
# 2. VARIANT VIEW + LIVE KILL-SWITCH
# ==============================================================================
def get_variant_view(company_id: str) -> dict[str, Any] | None:
    ensure_v198_schema()
    try:
        conn = get_conn()
        row = conn.execute(
            """
            SELECT company_id, updated_at_ist, stance, consensus_view, variant_view,
                   kill_switch_metric, kill_switch_op, kill_switch_threshold,
                   kill_switch_period, status, last_live_value, last_checked_period
            FROM thesis_variant_views WHERE company_id=?
            """,
            (str(company_id).upper(),),
        ).fetchone()
        conn.close()
    except sqlite3.DatabaseError:
        return None
    if not row:
        return None
    keys = (
        "company_id", "updated_at_ist", "stance", "consensus_view", "variant_view",
        "kill_switch_metric", "kill_switch_op", "kill_switch_threshold",
        "kill_switch_period", "status", "last_live_value", "last_checked_period",
    )
    return dict(zip(keys, row))


def upsert_variant_view(
    company_id: str,
    stance: str,
    consensus_view: str,
    variant_view: str,
    kill_switch_metric: str,
    kill_switch_op: str,
    kill_switch_threshold: float | None,
    kill_switch_period: str = "3M",
    trigger_note: str = "",
    prices_db: dict[str, Any] | None = None,
) -> dict[str, Any]:
    ensure_v198_schema()
    cid = str(company_id).upper()
    prev = get_variant_view(cid)
    old_stance = prev["stance"] if prev else ""
    now_s = _now_ist_iso()
    try:
        conn = get_conn()
        conn.execute(
            """
            INSERT INTO thesis_variant_views
                (company_id, updated_at_ist, stance, consensus_view, variant_view,
                 kill_switch_metric, kill_switch_op, kill_switch_threshold, kill_switch_period, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'ACTIVE')
            ON CONFLICT(company_id) DO UPDATE SET
                updated_at_ist=excluded.updated_at_ist,
                stance=excluded.stance,
                consensus_view=excluded.consensus_view,
                variant_view=excluded.variant_view,
                kill_switch_metric=excluded.kill_switch_metric,
                kill_switch_op=excluded.kill_switch_op,
                kill_switch_threshold=excluded.kill_switch_threshold,
                kill_switch_period=excluded.kill_switch_period,
                status=CASE WHEN thesis_variant_views.kill_switch_threshold != excluded.kill_switch_threshold
                                 OR thesis_variant_views.kill_switch_metric != excluded.kill_switch_metric
                            THEN 'ACTIVE' ELSE thesis_variant_views.status END
            """,
            (
                cid, now_s, stance, consensus_view.strip(), variant_view.strip(),
                kill_switch_metric, kill_switch_op, kill_switch_threshold, kill_switch_period,
            ),
        )
        conn.commit()
        conn.close()
    except sqlite3.DatabaseError:
        pass
    if prev and old_stance and old_stance != stance:
        append_revision_log(
            company_id=cid,
            event_type="STANCE_CHANGE",
            old_value=old_stance,
            new_value=stance,
            trigger_note=trigger_note or "Updated in Tab 10 Data Hub",
            source_ref="Variant View Card",
            prices_db=prices_db,
        )
    return get_variant_view(cid) or {}


def _check_op(val: float, op: str, thr: float) -> bool:
    if op == "<":
        return val < thr
    if op == "<=":
        return val <= thr
    if op == ">":
        return val > thr
    if op == ">=":
        return val >= thr
    if op == "==":
        return abs(val - thr) < 1e-6
    return False


def evaluate_kill_switches(prices_db: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """
    Compares latest PASS value (strictly matching kill_switch_period 3M vs 12M) against threshold.
    Transition-only: fires revision log + alert ONLY when status flips ACTIVE -> TRIGGERED.
    """
    ensure_v198_schema()
    triggered: list[dict[str, Any]] = []
    try:
        conn = get_conn()
        views = conn.execute(
            """
            SELECT company_id, stance, kill_switch_metric, kill_switch_op,
                   kill_switch_threshold, kill_switch_period, status
            FROM thesis_variant_views
            """
        ).fetchall()
        for cid, stance, metric, op, thr, per, status in views:
            if thr is None or not metric:
                continue
            pm = 3 if str(per or "3M").upper() == "3M" else 12
            val: float | None = None
            q_lbl = ""
            # Strict PASS-only lookup from financials_quarterly (normalized table)
            if metric in ("ebitda_margin_pct", "revenue_cr", "op_ebitda_cr", "pat_cr"):
                try:
                    row = conn.execute(
                        f"""
                        SELECT period, {metric}, revenue_cr, op_ebitda_cr
                        FROM financials_quarterly
                        WHERE company_id=? AND qa_status='PASS' AND period_months=?
                        ORDER BY rowid DESC LIMIT 1
                        """,
                        (cid, pm),
                    ).fetchone()
                    if row:
                        q_lbl = str(row[0] or "")
                        val = _to_float(row[1])
                        if val is None and metric == "ebitda_margin_pct":
                            rev_v, eb_v = _to_float(row[2]), _to_float(row[3])
                            if rev_v and rev_v > 0 and eb_v is not None:
                                val = round(eb_v / rev_v * 100.0, 2)
                except sqlite3.DatabaseError:
                    val = None

            if val is None:
                continue

            breached = _check_op(val, str(op or "<"), float(thr))
            new_status = "TRIGGERED" if breached else ("ACTIVE" if status != "REVIEWED" else "REVIEWED")
            conn.execute(
                """
                UPDATE thesis_variant_views
                SET status=?, last_live_value=?, last_checked_period=?
                WHERE company_id=?
                """,
                (new_status, round(val, 2), q_lbl, cid),
            )
            if breached and status != "TRIGGERED":
                conn.commit()
                append_revision_log(
                    company_id=cid,
                    event_type="KILL_SWITCH",
                    old_value=f"{status}",
                    new_value="TRIGGERED",
                    trigger_note=f"{metric} = {val:.2f} ({op} {thr}) in {q_lbl}",
                    source_ref=f"{q_lbl} PASS",
                    prices_db=prices_db,
                )
            if new_status == "TRIGGERED":
                triggered.append({
                    "company_id": cid,
                    "metric": metric,
                    "op": op,
                    "threshold": thr,
                    "live_value": round(val, 2),
                    "period": q_lbl,
                    "stance": stance,
                })
        conn.commit()
        conn.close()
    except sqlite3.DatabaseError:
        return []
    return triggered


def format_variant_context_for_cio(company_id: str) -> str:
    v = get_variant_view(company_id)
    if not v or (not v.get("consensus_view") and not v.get("variant_view")):
        return ""
    ks_val = v.get("last_live_value")
    ks_line = (
        f"{v.get('kill_switch_metric')} {v.get('kill_switch_op')} {v.get('kill_switch_threshold')} "
        f"({v.get('kill_switch_period')}) — Live: {ks_val if ks_val is not None else 'N/A'} [{v.get('status')}]"
    )
    return (
        f"Stance: {v.get('stance')}\n"
        f"Consensus Expects: {v.get('consensus_view') or '—'}\n"
        f"My Variant View: {v.get('variant_view') or '—'}\n"
        f"Kill-Switch: {ks_line}"
    )


# ==============================================================================
# 3. COMPANY EXPOSURE OVERRIDES (protects live data/companies.json!)
# ==============================================================================
def get_exposure_overrides() -> dict[str, dict[str, str]]:
    ensure_v198_schema()
    out: dict[str, dict[str, str]] = {}
    try:
        conn = get_conn()
        rows = conn.execute(
            "SELECT company_id, us_export, captive_cell, dcr_mix, source, updated_at_ist FROM company_exposure_overrides"
        ).fetchall()
        conn.close()
        for cid, ue, cc, dm, src, upd in rows:
            out[str(cid).upper()] = {
                "us_export": ue or "Unknown",
                "captive_cell": cc or "Unknown",
                "dcr_mix": dm or "Unknown",
                "source": src or "",
                "updated_at_ist": upd or "",
            }
    except sqlite3.DatabaseError:
        pass
    return out


def save_exposure_override(
    company_id: str,
    us_export: str,
    captive_cell: str,
    dcr_mix: str,
    source: str,
) -> None:
    ensure_v198_schema()
    cid = str(company_id).upper()
    conn = get_conn()
    conn.execute(
        """
        INSERT INTO company_exposure_overrides (company_id, us_export, captive_cell, dcr_mix, source, updated_at_ist)
        VALUES (?, ?, ?, ?, ?, ?)
        ON CONFLICT(company_id) DO UPDATE SET
            us_export=excluded.us_export,
            captive_cell=excluded.captive_cell,
            dcr_mix=excluded.dcr_mix,
            source=excluded.source,
            updated_at_ist=excluded.updated_at_ist
        """,
        (cid, us_export, captive_cell, dcr_mix, source.strip(), _now_ist_iso()),
    )
    conn.commit()
    conn.close()


# ==============================================================================
# 4. REPORTING-ORDER ADVANTAGE (Earnings Sequence + Read-Through Watchlist)
# ==============================================================================
def record_filing_sequence(
    company_id: str,
    period: str,
    doc_type: str,
    filed_at_ist: str,
    date_source: str = "UPLOAD_FALLBACK",
    direction: str = "FLAT",
    key_shock_tags: list[str] | None = None,
) -> None:
    """Never overwrites an EXCHANGE_FILING timestamp with UPLOAD_FALLBACK."""
    ensure_v198_schema()
    cid = str(company_id).upper()
    tags_json = json.dumps(list(key_shock_tags or []), ensure_ascii=False)
    try:
        conn = get_conn()
        existing = conn.execute(
            "SELECT filed_at_ist, date_source FROM filing_sequence WHERE company_id=? AND period=? AND doc_type=?",
            (cid, period, doc_type),
        ).fetchone()
        if existing and existing[1] == "EXCHANGE_FILING" and date_source != "EXCHANGE_FILING":
            filed_at_ist = existing[0]
            date_source = "EXCHANGE_FILING"
        conn.execute(
            """
            INSERT INTO filing_sequence (company_id, period, doc_type, filed_at_ist, date_source, direction, key_shock_tags)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(company_id, period, doc_type) DO UPDATE SET
                filed_at_ist=excluded.filed_at_ist,
                date_source=excluded.date_source,
                direction=excluded.direction,
                key_shock_tags=excluded.key_shock_tags
            """,
            (cid, period, doc_type, str(filed_at_ist)[:10], date_source, str(direction or "FLAT").upper(), tags_json),
        )
        conn.commit()
        conn.close()
    except sqlite3.DatabaseError:
        pass


def get_earnings_sequence_summary(
    period: str,
    companies: list[dict[str, Any]],
) -> dict[str, Any]:
    """Splits companies into Reported (sorted earliest->latest) vs Pending, plus Read-Through Watchlist."""
    ensure_v198_schema()
    overrides = get_exposure_overrides()
    reported_rows: list[dict[str, Any]] = []
    reported_ids: set[str] = set()
    active_shocks: set[str] = set()
    try:
        conn = get_conn()
        rows = conn.execute(
            """
            SELECT company_id, doc_type, filed_at_ist, date_source, direction, key_shock_tags
            FROM filing_sequence WHERE period=?
            ORDER BY filed_at_ist ASC
            """,
            (period,),
        ).fetchall()
        conn.close()
        for cid, dt_s, fd, ds, direc, tags_j in rows:
            cid_u = str(cid).upper()
            try:
                tags = json.loads(tags_j or "[]")
            except Exception:
                tags = []
            for t in tags:
                active_shocks.add(str(t))
            reported_ids.add(cid_u)
            reported_rows.append({
                "company_id": cid_u,
                "doc_type": dt_s,
                "filed_at_ist": fd,
                "date_source": ds,
                "direction": direc,
                "key_shock_tags": tags,
            })
    except sqlite3.DatabaseError:
        pass

    pending_ids = [str(c.get("id", "")).upper() for c in companies if str(c.get("id", "")).upper() not in reported_ids]
    read_through: list[dict[str, Any]] = []
    if active_shocks:
        for cid in pending_ids:
            exp = overrides.get(cid, {})
            matched: list[str] = []
            for exp_key, shock_names in EXPOSURE_TO_SHOCK.items():
                lvl = str(exp.get(exp_key, "Unknown"))
                if lvl in ("High", "Med"):
                    for sn in shock_names:
                        if any(sn.lower() in s.lower() for s in active_shocks):
                            matched.append(f"{exp_key}={lvl}")
                            break
            if matched:
                read_through.append({"company_id": cid, "exposure_match": ", ".join(matched)})

    return {
        "period": period,
        "reported": reported_rows,
        "pending_ids": pending_ids,
        "read_through": read_through,
    }


# ==============================================================================
# 5. TAB 10: DATA HUB (SINGLE SOURCE OF TRUTH)
# ==============================================================================
def _build_db_backup_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        if DB_PATH.exists():
            zf.write(DB_PATH, "data/solar_memory.db")
        for fn in ("pending_updates.json", "thesis_memory.json", "capacity_gw.json", "changelog.json"):
            p = DATA_DIR / fn
            if p.exists():
                zf.write(p, f"data/{fn}")
    return buf.getvalue()


def render_data_hub_tab(
    companies: list[dict[str, Any]],
    prices_db: dict[str, Any],
    api_key: str,
    gemini_model: str,
    sync_cb: Any = None,
    reconcile_cb: Any = None,
) -> None:
    """Renders Tab 10: Data — the single hub for Coverage, Ingestion, Manual Overrides, QA Gate & Backups."""
    import pandas as pd
    import streamlit as st
    from v197_engine import get_all_company_filings, render_wave_runner_panel
    from ui_v19_panels import render_post_ipo_filing_matrix

    ensure_v198_schema()
    overrides = get_exposure_overrides()

    # Load live coverage stats (0% AI)
    core_complete = 0
    total_docs = 0
    qa_flagged_rows: list[dict[str, Any]] = []
    cov_rows: list[dict[str, Any]] = []

    try:
        conn = get_conn()
        qa_db = conn.execute(
            """
            SELECT rowid, company_id, period, period_months, revenue_cr, op_ebitda_cr, pat_cr, qa_status, qa_note
            FROM financials_quarterly
            WHERE qa_status != 'PASS'
            ORDER BY company_id, period DESC
            """
        ).fetchall()
        for r in qa_db:
            qa_flagged_rows.append({
                "id": r[0], "company_id": r[1], "quarter": r[2], "months": r[3],
                "rev_cr": r[4], "ebitda_cr": r[5], "pat_cr": r[6],
                "qa_status": r[7], "qa_note": r[8] or "—",
            })
        conn.close()
    except sqlite3.DatabaseError:
        pass

    core_8_ids = {"WAAREEENER", "PREMIERENE", "VIKRAMSOLR", "ALPEXSOLAR", "SOLEX", "BORORENEW", "SWELECTES", "WEBSOLENERGY"}
    for c in companies:
        cid = str(c.get("id", "")).upper()
        filings = get_all_company_filings(cid)
        from period_utils import parse_period_rank as _ppr
        n_ar = len({f.get("period") for f in filings if f.get("doc_type") == "annual_report" and f.get("period")})
        n_r33 = len({f.get("period") for f in filings if f.get("doc_type") == "reg33_result" and f.get("period")})
        n_ppt = len({f.get("period") for f in filings if f.get("doc_type") in ("ir_pres", "investor_presentation") and f.get("period")})
        n_cc = len({f.get("period") for f in filings if f.get("doc_type") == "concall_transcript" and f.get("period")})
        has_ar, has_r33, has_ppt, has_cc = n_ar > 0, n_r33 > 0, n_ppt > 0, n_cc > 0
        total_docs += len(filings)
        if has_ar and has_r33 and has_ppt and has_cc:
            core_complete += 1
        _all_pers = [str(f.get("period", "")) for f in filings if f.get("period")]
        latest_q = max(_all_pers, key=lambda p_s: _ppr(p_s), default="—")
        _exp_q, _exp_fy = 8, 2
        def _fmt_cnt(have_n: int, exp_n: int) -> str:
            if have_n <= 0:
                return "—"
            return f"✓ {have_n}/{exp_n}" if have_n >= exp_n else f"{have_n}/{exp_n}"
        exp = overrides.get(cid, {})
        exp_ok = any(exp.get(k, "Unknown") != "Unknown" for k in ("us_export", "captive_cell", "dcr_mix"))
        n_flagged = sum(1 for q in qa_flagged_rows if q["company_id"] == cid)
        status_lbl = "⚠ Needs Check" if n_flagged else ("✓ All 4 Types" if (has_ar and has_r33 and has_ppt and has_cc) else ("Partial" if filings else "— Missing"))
        cov_rows.append({
            "Company": cid,
            "Sub-Sector": c.get("bucket") or c.get("layer") or "—",
            "AR": _fmt_cnt(n_ar, _exp_fy),
            "Reg 33": _fmt_cnt(n_r33, _exp_q),
            "IR PPT": _fmt_cnt(n_ppt, _exp_q),
            "Concall": _fmt_cnt(n_cc, _exp_q),
            "Missing Quarters": ", ".join(
                [q_s for q_s in ("Q1 FY25", "Q2 FY25", "Q3 FY25", "Q4 FY25", "Q1 FY26", "Q2 FY26", "Q3 FY26", "Q4 FY26", "Q1 FY27", "Q2 FY27")
                 if q_s not in {str(f.get("period", "")) for f in filings if f.get("doc_type") == "reg33_result"}]
            )[-42:] or "None",
            "Latest Qtr": latest_q,
            "Exposure Tagged?": "✓" if exp_ok else "Unknown",
            "QA Flags": n_flagged,
            "Status": status_lbl,
            "_is_core": cid in core_8_ids,
            "_missing": not (has_ar and has_r33 and has_ppt and has_cc),
        })

    # Top KPI strip
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("All 4 Docs Complete", f"{core_complete} / {len(companies)}")
    k2.metric("Total Verified Filings", str(total_docs))
    k3.metric("Needs Re-Run / QA Flagged", str(len(qa_flagged_rows)))
    unsynced_lbl = "Unsynced" if st.session_state.get("v195_dirty_sync") else "All Synced"
    k4.metric("Sync Status", unsynced_lbl)

    # 1. Universe Coverage Matrix
    st.markdown("### 1. Universe Coverage Matrix (34 × 4 Doc Types)")
    cov_flt = st.radio("Filter Coverage", ["Core 8", "All 34", "Missing Only", "Needs Check Only"], horizontal=True, key="d_cov_flt")
    f_rows = cov_rows
    if cov_flt == "Core 8":
        f_rows = [r for r in cov_rows if r["_is_core"]]
    elif cov_flt == "Missing Only":
        f_rows = [r for r in cov_rows if r["_missing"]]
    elif cov_flt == "Needs Check Only":
        f_rows = [r for r in cov_rows if r["QA Flags"] > 0]
    disp_cov = [{k: v for k, v in r.items() if not k.startswith("_")} for r in f_rows]
    st.dataframe(pd.DataFrame(disp_cov), use_container_width=True, hide_index=True)

    sel_cid = st.selectbox("Inspect Post-IPO Filing Matrix for Stock", [c["id"] for c in companies], key="d_mat_co")
    render_post_ipo_filing_matrix(sel_cid, prices_db)

    # 2. Unified Ingestion Center
    st.markdown("### 2. Unified Ingestion Center (Upload · Wave Runner)")
    st.caption("All PDFs pass through SHA-256 dedup → Base + Deep extraction → 4-digit tie-out gate → SQLite. Max **10 PDFs/click**.")
    render_wave_runner_panel(companies, prices_db, api_key, gemini_model, key_prefix="d_wave")

    with st.expander("📤 Single PDF Upload (AR · Reg 33 · IR PPT · Concall · Research Paper)", expanded=False):
        uc1, uc2, uc3 = st.columns(3)
        u_co = uc1.selectbox("Company", [c["id"] for c in companies], key="d_up_co")
        u_dt = uc2.selectbox("Document Type", ["reg33_result", "annual_report", "ir_pres", "concall_transcript", "research_paper"], key="d_up_dt")
        u_per = uc3.text_input("Period (e.g. Q2 FY27 or FY26)", value="Q2 FY27", key="d_up_per")
        u_pdf = st.file_uploader("Upload PDF (max 200MB)", type=["pdf"], key="d_up_pdf")
        if st.button("Ingest PDF to SQLite", type="primary", key="d_up_go"):
            if not u_pdf:
                st.warning("Attach a PDF first.")
            elif not api_key:
                st.error("Add a Gemini API Key in the sidebar or Secrets first.")
            else:
                with st.spinner(f"Ingesting {u_co} {u_per} ({u_dt})..."):
                    try:
                        from ingest_event import ingest_company_document
                        comp_name = next((c["name"] for c in companies if c["id"] == u_co), u_co)
                        res = ingest_company_document(
                            api_key=api_key, company_id=u_co, company_name=comp_name,
                            period=u_per.strip(), doc_type=u_dt,
                            title=u_pdf.name, pdf_bytes=u_pdf.read(), model_name=gemini_model,
                        )
                        record_filing_sequence(u_co, u_per.strip(), u_dt, _today_ist(), date_source="UPLOAD_FALLBACK")
                        st.session_state["v195_dirty_sync"] = True
                        st.success(f"✅ Ingested {u_co} {u_per}: {res.get('pages', 0)}p · {res.get('topics_logged', 0)} topics.")
                    except Exception as ex:
                        st.error(f"Ingest failed: {ex}")

    # 3. Structured Manual Entry & Overrides (0% AI)
    st.markdown("### 3. Structured Manual Entry & Overrides (0% AI)")
    ec1, ec2 = st.columns(2)
    with ec1:
        st.markdown("**Company Exposure Tags** *(protects `data/companies.json` — stored in SQLite)*")
        e_co = st.selectbox("Select Stock", [c["id"] for c in companies], key="d_exp_co")
        cur_e = overrides.get(e_co, {})
        ue = st.selectbox("US Export Exposure", CANONICAL_EXPOSURE_LEVELS, index=CANONICAL_EXPOSURE_LEVELS.index(cur_e.get("us_export", "Unknown")), key="d_exp_ue")
        cc = st.selectbox("Captive Cell Share", CANONICAL_EXPOSURE_LEVELS, index=CANONICAL_EXPOSURE_LEVELS.index(cur_e.get("captive_cell", "Unknown")), key="d_exp_cc")
        dm = st.selectbox("DCR Mix Exposure", CANONICAL_EXPOSURE_LEVELS, index=CANONICAL_EXPOSURE_LEVELS.index(cur_e.get("dcr_mix", "Unknown")), key="d_exp_dm")
        esrc = st.text_input("Source + Date (required)", value=cur_e.get("source", ""), placeholder="e.g. FY26 AR p.42 (2026-08-15)", key="d_exp_src")
        if st.button("Save Exposure Tags", key="d_exp_save"):
            if not esrc.strip():
                st.warning("Enter a Source + Date before saving.")
            else:
                save_exposure_override(e_co, ue, cc, dm, esrc)
                st.session_state["v195_dirty_sync"] = True
                st.success(f"Saved exposure tags for {e_co}.")
                st.rerun()

    with ec2:
        st.markdown("**Variant View + Live Kill-Switch Card**")
        v_co = st.selectbox("Stock for Variant Card", [c["id"] for c in companies], key="d_vv_co")
        cur_v = get_variant_view(v_co) or {}
        st_idx = CANONICAL_STANCES.index(cur_v["stance"]) if cur_v.get("stance") in CANONICAL_STANCES else 1
        v_stance = st.selectbox("Stance", CANONICAL_STANCES, index=st_idx, key="d_vv_st")
        v_cons = st.text_input("Consensus Expects (1 line)", value=cur_v.get("consensus_view", ""), key="d_vv_cons")
        v_var = st.text_input("My Variant View (1 line)", value=cur_v.get("variant_view", ""), key="d_vv_var")
        kc1, kc2, kc3, kc4 = st.columns(4)
        km_idx = CANONICAL_KILL_METRICS.index(cur_v["kill_switch_metric"]) if cur_v.get("kill_switch_metric") in CANONICAL_KILL_METRICS else 0
        v_km = kc1.selectbox("Metric", CANONICAL_KILL_METRICS, index=km_idx, key="d_vv_km")
        ko_idx = CANONICAL_KILL_OPS.index(cur_v["kill_switch_op"]) if cur_v.get("kill_switch_op") in CANONICAL_KILL_OPS else 0
        v_ko = kc2.selectbox("Op", CANONICAL_KILL_OPS, index=ko_idx, key="d_vv_ko")
        v_thr = kc3.number_input("Threshold", value=float(cur_v["kill_switch_threshold"]) if cur_v.get("kill_switch_threshold") is not None else 15.0, step=0.5, key="d_vv_thr")
        v_per = kc4.selectbox("Period", ["3M", "12M"], index=0 if cur_v.get("kill_switch_period", "3M") == "3M" else 1, key="d_vv_per")
        v_note = st.text_input("Revision Note (logged if stance changes)", placeholder="e.g. Q2 FY27 cell margin slip", key="d_vv_note")
        if st.button("Save Variant View & Kill-Switch", type="primary", key="d_vv_save"):
            upsert_variant_view(v_co, v_stance, v_cons, v_var, v_km, v_ko, v_thr, v_per, v_note, prices_db=prices_db)
            evaluate_kill_switches(prices_db=prices_db)
            st.session_state["v195_dirty_sync"] = True
            st.success(f"Saved Variant View for {v_co}.")
            st.rerun()

    # 4. QA Gate & Needs Re-Run Queue
    st.markdown("### 4. QA Gate & Needs Re-Run Queue (Hard Quarantine)")
    st.caption("Nothing in this queue can enter Peer Lens, Auto Peer-Comps, or Sector medians.")
    if not qa_flagged_rows:
        st.success("✅ Zero quarantined rows in `financials_quarterly`.")
    else:
        st.dataframe(pd.DataFrame(qa_flagged_rows), use_container_width=True, hide_index=True)
        q_pick = st.selectbox(
            "Select Quarantined Row",
            options=[r["id"] for r in qa_flagged_rows],
            format_func=lambda rid: next((f"#{r['id']} · {r['company_id']} {r['quarter']} ({r['qa_status']}: {r['qa_note'][:50]})" for r in qa_flagged_rows if r["id"] == rid), str(rid)),
            key="d_qa_pick",
        )
        qa1, qa2, qa3 = st.columns(3)
        if qa1.button("✓ Mark Verified (PASS)", key="d_qa_pass"):
            conn = get_conn()
            conn.execute("UPDATE financials_quarterly SET qa_status='PASS', qa_note='Manually verified in Tab 10' WHERE rowid=?", (q_pick,))
            conn.commit()
            conn.close()
            st.session_state["v195_dirty_sync"] = True
            st.rerun()
        if qa2.button("🗑 Delete Bad Row", key="d_qa_del"):
            conn = get_conn()
            conn.execute("DELETE FROM financials_quarterly WHERE rowid=?", (q_pick,))
            conn.commit()
            conn.close()
            st.session_state["v195_dirty_sync"] = True
            st.rerun()
        if qa3.button("🧹 Clear All Empty Rows", key="d_qa_clear_empty"):
            conn = get_conn()
            c1 = conn.execute("DELETE FROM financials_quarterly WHERE revenue_cr IS NULL AND op_ebitda_cr IS NULL AND pat_cr IS NULL").rowcount
            try:
                c2 = conn.execute("DELETE FROM financials_extracted WHERE revenue_cr IS NULL AND op_ebitda_cr IS NULL AND pat_cr IS NULL").rowcount
            except sqlite3.DatabaseError:
                c2 = 0
            conn.commit()
            conn.close()
            st.session_state["v195_dirty_sync"] = True
            st.success(f"Deleted {c1} empty row(s) from financials_quarterly and {c2} from financials_extracted.")
            st.rerun()

    # 4b. Extraction Rulebook & Audit Scorecard (0% AI)
    with st.expander("🧾 Extraction Rulebook & Audit Scorecard (PASS / Empty / Duplicate Proof)", expanded=False):
        try:
            _ac = get_conn()
            _fq_stats = _ac.execute(
                "SELECT company_id, SUM(CASE WHEN qa_status='PASS' THEN 1 ELSE 0 END), SUM(CASE WHEN qa_status='NEEDS_CHECK' THEN 1 ELSE 0 END), SUM(CASE WHEN qa_status='NEEDS_RERUN' THEN 1 ELSE 0 END) FROM financials_quarterly GROUP BY company_id ORDER BY company_id"
            ).fetchall()
            _empty_cnt = _ac.execute("SELECT COUNT(*) FROM financials_quarterly WHERE revenue_cr IS NULL AND op_ebitda_cr IS NULL AND pat_cr IS NULL").fetchone()[0]
            _ac.close()
            st.caption(f"Empty `None/None/None` rows in `financials_quarterly`: **{_empty_cnt}** (target: 0) · Mode: `CONSOLIDATED · 3M · ₹ Cr`")
            if _fq_stats:
                st.dataframe(pd.DataFrame(_fq_stats, columns=["Company", "PASS", "NEEDS_CHECK", "NEEDS_RERUN"]), use_container_width=True, hide_index=True)
        except Exception as _ae:
            st.caption(f"Audit scorecard unavailable: {_ae}")

    # 5. Sync, Backup & Data Hygiene
    st.markdown("### 5. Sync, Backup & Data Hygiene")
    s1, s2, s3 = st.columns(3)
    if s1.button("🔄 SYNC CHANGES TO GITHUB", type="primary", use_container_width=True, key="d_sync_btn"):
        if sync_cb:
            sync_cb()
    if s2.button("🔍 Reconcile DB → Inbox (0% AI)", use_container_width=True, key="d_rec_btn"):
        if reconcile_cb:
            reconcile_cb()
    try:
        s3.download_button(
            "💾 Download Live DB Backup (.zip)",
            data=_build_db_backup_zip(),
            file_name=f"solar_data_backup_{_today_ist()}.zip",
            mime="application/zip",
            use_container_width=True,
            key="d_dl_bak",
        )
    except Exception:
        pass
    st.info("🛡 **Protected live files (never overwritten by code deploys):** `data/solar_memory.db`, `pending_updates.json`, `thesis_memory.json`, `capacity_gw.json`, `changelog.json`.")
