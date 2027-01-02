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


CORE_6_IDS = {"WAAREEENER", "PREMIERENE", "EMMVEE", "VIKRAMSOLR", "SAATVIKGL", "ALPEXSOLAR"}
_DOC_TYPE_MAP = {
    "reg33_result": "Reg 33",
    "annual_report": "AR",
    "ir_pres": "IR PPT",
    "investor_presentation": "IR PPT",
    "concall_transcript": "Concall",
}
_DOC_TYPES_ORDER = ("Reg 33", "IR PPT", "Concall", "AR")


def _first_trading_date_for_company(company_id: str, prices_db: dict[str, Any] | None) -> str:
    """Extracts earliest verified trading date (YYYY-MM-DD) from prices_db if available."""
    if not isinstance(prices_db, dict):
        return ""
    _known_ipo = {
        "ORIANA": "2023-08-11",
        "BONDADA": "2023-08-30",
        "ALPEXSOLAR": "2024-02-15",
        "PREMIERENE": "2024-09-03",
        "WAAREEENER": "2024-10-28",
        "ACMESOLAR": "2024-11-13",
        "NTPCGREEN": "2024-11-27",
        "OSWALPUMPS": "2025-06-20",
        "VIKRAMSOLR": "2025-08-26",
        "SAATVIKGL": "2025-09-26",
        "GKENERGY": "2025-09-26",
        "SOLARWORLD": "2025-09-30",
        "EMMVEE": "2025-11-18",
        "UTLSOLAR": "2025-11-20",
        "CLEANMAX": "2026-03-02",
    }
    _cid_u = str(company_id or "").upper().strip()
    if _cid_u in _known_ipo:
        return _known_ipo[_cid_u]
    rows = (prices_db.get("companies") or {}).get(company_id) or (prices_db.get("companies") or {}).get(company_id.upper())
    if isinstance(rows, dict):
        d = str(rows.get("first_date") or "").strip()
        if d:
            return d[:10]
        hist = rows.get("history") or rows.get("prices") or []
        if isinstance(hist, list) and hist:
            d0 = str((hist[0] or {}).get("date") or "").strip()
            return d0[:10]
    elif isinstance(rows, list) and rows:
        d0 = str((rows[0] or {}).get("date") or "").strip()
        return d0[:10]
    return ""


def _date_to_indian_fy_q(date_str: str) -> tuple[int, int]:
    """Maps YYYY-MM-DD to Indian FY (2-digit) and quarter (1..4). Defaults to (24, 1)."""
    if date_str and len(date_str) >= 7:
        try:
            y, m = int(date_str[:4]), int(date_str[5:7])
            # Apr-Jun=Q1 FY(y+1), Jul-Sep=Q2 FY(y+1), Oct-Dec=Q3 FY(y+1), Jan-Mar=Q4 FY(y)
            if m >= 4:
                return ((y + 1) % 100, 1 if m <= 6 else (2 if m <= 9 else 3))
            return (y % 100, 4)
        except Exception:
            pass
    return (24, 1)


def _norm_period_std(raw: str | None) -> str:
    """Normalizes period labels to canonical 'Q2 FY27' or 'FY26' format."""
    import re
    s = str(raw or "").strip().upper()
    if not s:
        return ""
    m_q = re.search(r"Q\s*([1-4])\s*(?:FY|F\.Y\.?)?\s*'?(\d{2,4})", s)
    if m_q:
        q = int(m_q.group(1))
        yr = int(m_q.group(2)) % 100
        return f"Q{q} FY{yr:02d}"
    m_fy2 = re.search(r"FY\s*(\d{2,4})\s*[-/]\s*(\d{2,4})", s)
    if m_fy2:
        yr = int(m_fy2.group(2)) % 100
        return f"FY{yr:02d}"
    m_fy = re.search(r"\bFY\s*'?(\d{2,4})\b", s)
    if m_fy:
        yr = int(m_fy.group(1)) % 100
        return f"FY{yr:02d}"
    return s


def _fix_hint_for_slot(doc_label: str, status: str) -> str:
    """Returns plain-English navigation instructions for fixing a missing/partial/rerun slot."""
    if doc_label == "Reg 33":
        if status == "MISSING":
            return "Tab 6 → Upload Reg 33 PDF (or Tab 10 → Single PDF Upload / Wave Runner)"
        if status == "PARTIAL":
            return "Tab 6 → Upload Reg 33 PDF & tick Re-run existing (missing EBITDA/PAT or fields)"
        return "Tab 10 → QA Gate below (review/delete) OR Tab 6 → Re-run Reg 33 PDF"
    if doc_label == "AR":
        if status == "MISSING":
            return "Tab 6 → Upload Annual Report PDF (or Tab 10 → Single PDF Upload)"
        return "Tab 6 → Re-upload AR PDF & run 4-Pass AR Deep Extraction"
    if doc_label == "IR PPT":
        if status == "MISSING":
            return "Tab 5 → + Add / Fetch NSE (or Tab 10 → Single PDF Upload)"
        return "Tab 5 → Re-upload IR PPT & tick Re-run existing"
    if doc_label == "Concall":
        if status == "MISSING":
            return "Tab 5 → + Add / Fetch NSE (or Tab 10 → Single PDF Upload)"
        return "Tab 5 → Re-upload Concall Transcript & tick Re-run existing"
    return "Tab 10 → Single PDF Upload"


def compute_company_post_ipo_audit(
    company_id: str,
    prices_db: dict[str, Any] | None = None,
    as_of_fy: int = 27,
    as_of_q: int = 2,
    filings: list[dict[str, Any]] | None = None,
    fq_map: dict[str, dict[str, Any]] | None = None,
    fe_map: dict[tuple[str, str], dict[str, Any]] | None = None,
    ar_periods: set[str] | None = None,
    ir_periods: set[str] | None = None,
) -> dict[str, Any]:
    """
    Pure, 0%-AI post-IPO audit engine for a single company across all 4 filing types
    (Reg 33, IR PPT, Concall, Annual Report) from listing date through (as_of_fy, as_of_q).
    Returns exact have/expected counts, quarter-by-quarter status grid, and actionable fix queue.
    """
    cid = str(company_id or "").strip().upper()
    first_dt = _first_trading_date_for_company(cid, prices_db)
    start_fy, start_q = _date_to_indian_fy_q(first_dt)

    # Expected post-IPO quarters (newest first)
    exp_quarters: list[tuple[int, int, str]] = []
    for fy in range(as_of_fy, max(start_fy, 23) - 1, -1):
        for q in (4, 3, 2, 1):
            if (fy, q) > (as_of_fy, as_of_q):
                continue
            if (fy, q) < (start_fy, start_q):
                continue
            exp_quarters.append((fy, q, f"Q{q} FY{fy:02d}"))

    # Expected completed FYs for Annual Reports (if as_of is Q2 FY27, completed FYs <= FY26)
    max_completed_fy = as_of_fy if as_of_q == 4 else (as_of_fy - 1)
    exp_fys: list[str] = [f"FY{fy:02d}" for fy in range(max_completed_fy, max(start_fy, 24) - 1, -1)]

    # Gather presence from documents + deep tables
    if filings is None:
        try:
            from v197_engine import get_all_company_filings
            filings = get_all_company_filings(cid)
        except Exception:
            filings = []
    present_map: dict[tuple[str, str], int] = {}
    for d in (filings or []):
        dt_raw = str(d.get("doc_type") or "").strip().lower()
        dt_lbl = _DOC_TYPE_MAP.get(dt_raw)
        p_std = _norm_period_std(d.get("period"))
        if dt_lbl and p_std:
            present_map[(p_std, dt_lbl)] = present_map.get((p_std, dt_lbl), 0) + 1

    for ap in (ar_periods or set()):
        p_std = _norm_period_std(ap)
        if p_std:
            present_map[(p_std, "AR")] = present_map.get((p_std, "AR"), 0) + 1
    for ip in (ir_periods or set()):
        p_std = _norm_period_std(ip)
        if p_std:
            present_map[(p_std, "IR PPT")] = present_map.get((p_std, "IR PPT"), 0) + 1

    fq_map = fq_map or {}
    fe_map = fe_map or {}

    def _eval_slot(p_std: str, doc_lbl: str) -> tuple[str, str]:
        has_doc = present_map.get((p_std, doc_lbl), 0) > 0
        fq_row = fq_map.get(p_std) if doc_lbl == "Reg 33" else None
        fe_row = fe_map.get((p_std, "reg33_result" if doc_lbl == "Reg 33" else ("annual_report" if doc_lbl == "AR" else "")))
        if fq_row:
            rev = fq_row.get("revenue_cr")
            eb = fq_row.get("op_ebitda_cr")
            pat = fq_row.get("pat_cr")
            qa_st = str(fq_row.get("qa_status") or "").upper()
            qa_note = str(fq_row.get("qa_note") or "").strip()
            if rev is None and eb is None and pat is None:
                return ("RERUN", "Empty financial row (Rev/EBITDA/PAT all blank)")
            if qa_st == "NEEDS_RERUN":
                return ("RERUN", qa_note or "Flagged NEEDS_RERUN by QA gate")
            if fe_row and str(fe_row.get("period_type") or "").upper().startswith("OTHER_"):
                return ("RERUN", f"Wrong duration stored ({fe_row.get('period_type')}) — needs standalone 3M")
            if qa_st in ("NEEDS_CHECK", "WARN"):
                return ("PARTIAL", qa_note or "Needs tie-out check")
            if rev is not None and (eb is None or pat is None):
                miss_f = [nm for nm, val in (("EBITDA", eb), ("PAT", pat)) if val is None]
                return ("PARTIAL", f"Rev ₹{rev:,.1f} Cr saved; {', '.join(miss_f)} blank")
            return ("OK", "Verified PASS")
        if fe_row and doc_lbl in ("Reg 33", "AR"):
            id_st = str(fe_row.get("identity_status") or "").upper()
            id_note = str(fe_row.get("identity_note") or "").strip()
            if id_st in ("FAIL", "NEEDS_RERUN"):
                return ("RERUN", id_note or "Identity check failed")
            if id_st in ("WARN", "PARTIAL"):
                return ("PARTIAL", id_note or "Partial/warning on extraction")
        if has_doc:
            return ("OK", "Saved in solar_memory.db")
        return ("MISSING", f"No {doc_lbl} PDF saved for {p_std}")

    # Build quarter grid & action queue
    grid_rows: list[dict[str, Any]] = []
    actions: list[dict[str, Any]] = []
    counts = {dt: {"exp": 0, "ok": 0, "partial": 0, "rerun": 0, "missing": 0, "missing_list": []} for dt in _DOC_TYPES_ORDER}

    _badge = {"OK": "✅ OK", "PARTIAL": "⚠️ PARTIAL", "RERUN": "🔁 RERUN", "MISSING": "❌ MISSING", "NA": "— N/A"}

    for fy, q, p_lbl in exp_quarters:
        row_out: dict[str, Any] = {"Period": p_lbl}
        for dt_lbl in ("Reg 33", "IR PPT", "Concall"):
            st_code, reason = _eval_slot(p_lbl, dt_lbl)
            row_out[dt_lbl] = _badge[st_code]
            counts[dt_lbl]["exp"] += 1
            counts[dt_lbl][st_code.lower()] += 1
            if st_code == "MISSING":
                counts[dt_lbl]["missing_list"].append(p_lbl)
            if st_code != "OK":
                actions.append({
                    "Company": cid,
                    "Period": p_lbl,
                    "Doc Type": dt_lbl,
                    "Status": _badge[st_code],
                    "Why Flagged": reason,
                    "Where to Fix It": _fix_hint_for_slot(dt_lbl, st_code),
                    "_status_code": st_code,
                    "_rank": fy * 10 + q,
                })
        # Show Annual Report status against the matching FY (completed FYs only)
        fy_lbl = f"FY{fy:02d}"
        if fy <= max_completed_fy:
            ar_st, _ = _eval_slot(fy_lbl, "AR")
            row_out["AR (FY)"] = f"{_badge[ar_st]} ({fy_lbl})" if q == 4 else f"↗ {fy_lbl}"
        else:
            row_out["AR (FY)"] = "— N/A"
        grid_rows.append(row_out)

    # Evaluate Annual Reports once per expected completed FY
    for fy_lbl in exp_fys:
        st_code, reason = _eval_slot(fy_lbl, "AR")
        counts["AR"]["exp"] += 1
        counts["AR"][st_code.lower()] += 1
        if st_code == "MISSING":
            counts["AR"]["missing_list"].append(fy_lbl)
        if st_code != "OK":
            try:
                _fy_n = int(fy_lbl.replace("FY", ""))
            except Exception:
                _fy_n = 0
            actions.append({
                "Company": cid,
                "Period": fy_lbl,
                "Doc Type": "AR",
                "Status": _badge[st_code],
                "Why Flagged": reason,
                "Where to Fix It": _fix_hint_for_slot("AR", st_code),
                "_status_code": st_code,
                "_rank": _fy_n * 10 + 5,
            })

    tot_exp = sum(counts[dt]["exp"] for dt in _DOC_TYPES_ORDER)
    tot_ok = sum(counts[dt]["ok"] for dt in _DOC_TYPES_ORDER)
    tot_partial = sum(counts[dt]["partial"] for dt in _DOC_TYPES_ORDER)
    tot_rerun = sum(counts[dt]["rerun"] for dt in _DOC_TYPES_ORDER)
    tot_missing = sum(counts[dt]["missing"] for dt in _DOC_TYPES_ORDER)
    pct_ok = round((tot_ok / tot_exp) * 100.0, 1) if tot_exp > 0 else 0.0

    # Sort actions newest first, with RERUN/PARTIAL surfaced at top inside same period
    _prio = {"RERUN": 0, "PARTIAL": 1, "MISSING": 2}
    actions.sort(key=lambda a: (_prio.get(a["_status_code"], 9), -a["_rank"], a["Doc Type"]))

    return {
        "company_id": cid,
        "first_date": first_dt or "FY24+ (no price date)",
        "start_label": f"Q{start_q} FY{start_fy:02d}",
        "counts": counts,
        "tot_exp": tot_exp,
        "tot_ok": tot_ok,
        "tot_partial": tot_partial,
        "tot_rerun": tot_rerun,
        "tot_missing": tot_missing,
        "pct_ok": pct_ok,
        "grid_rows": grid_rows,
        "actions": actions,
    }


def render_data_hub_tab(
    companies: list[dict[str, Any]],
    prices_db: dict[str, Any],
    api_key: str,
    gemini_model: str,
    sync_cb: Any = None,
    reconcile_cb: Any = None,
) -> None:
    """Renders Tab 10: Data — Phase 1 (v2.1) Data Reliability & Post-IPO Action Center."""
    import pandas as pd
    import streamlit as st
    from v197_engine import get_all_company_filings, render_wave_runner_panel

    ensure_v198_schema()
    overrides = get_exposure_overrides()

    # Load live DB snapshots once (0% AI)
    qa_flagged_rows: list[dict[str, Any]] = []
    fq_by_co: dict[str, dict[str, dict[str, Any]]] = {}
    fe_by_co: dict[str, dict[tuple[str, str], dict[str, Any]]] = {}
    ar_by_co: dict[str, set[str]] = {}
    ir_by_co: dict[str, set[str]] = {}
    audit_proof_rows: list[dict[str, Any]] = []

    try:
        conn = get_conn()
        for r in conn.execute(
            "SELECT rowid, company_id, period, period_months, revenue_cr, op_ebitda_cr, pat_cr, qa_status, qa_note FROM financials_quarterly ORDER BY company_id, period DESC"
        ).fetchall():
            cid_r = str(r[1] or "").upper()
            p_std = _norm_period_std(r[2])
            fq_by_co.setdefault(cid_r, {})[p_std] = {
                "id": r[0], "period": p_std, "months": r[3],
                "revenue_cr": r[4], "op_ebitda_cr": r[5], "pat_cr": r[6],
                "qa_status": r[7], "qa_note": r[8] or "",
            }
            if str(r[7] or "").upper() != "PASS":
                qa_flagged_rows.append({
                    "id": r[0], "company_id": cid_r, "quarter": p_std, "months": r[3],
                    "rev_cr": r[4], "ebitda_cr": r[5], "pat_cr": r[6],
                    "qa_status": r[7], "qa_note": r[8] or "—",
                })
        try:
            for r in conn.execute(
                "SELECT company_id, period, doc_type, period_type, identity_status, identity_note FROM financials_extracted"
            ).fetchall():
                cid_r = str(r[0] or "").upper()
                p_std = _norm_period_std(r[1])
                dt_r = str(r[2] or "").lower()
                fe_by_co.setdefault(cid_r, {})[(p_std, dt_r)] = {
                    "period_type": r[3], "identity_status": r[4], "identity_note": r[5] or "",
                }
        except sqlite3.DatabaseError:
            pass
        # Rulebook proof stats
        try:
            _fq_stats = conn.execute(
                """
                SELECT company_id,
                    SUM(CASE WHEN qa_status='PASS' THEN 1 ELSE 0 END),
                    SUM(CASE WHEN qa_status IN ('NEEDS_CHECK','WARN') THEN 1 ELSE 0 END),
                    SUM(CASE WHEN qa_status='NEEDS_RERUN' THEN 1 ELSE 0 END),
                    SUM(CASE WHEN revenue_cr IS NULL AND op_ebitda_cr IS NULL AND pat_cr IS NULL THEN 1 ELSE 0 END),
                    SUM(CASE WHEN period_months != 3 THEN 1 ELSE 0 END)
                FROM financials_quarterly GROUP BY company_id ORDER BY company_id
                """
            ).fetchall()
            _dup_map: dict[str, int] = {}
            try:
                for dr in conn.execute(
                    "SELECT company_id, COUNT(*) FROM (SELECT company_id, UPPER(period), doc_type FROM financials_extracted GROUP BY company_id, UPPER(period), doc_type HAVING COUNT(*) > 1) GROUP BY company_id"
                ).fetchall():
                    _dup_map[str(dr[0]).upper()] = int(dr[1])
            except sqlite3.DatabaseError:
                pass
            for s in _fq_stats:
                scid = str(s[0] or "").upper()
                audit_proof_rows.append({
                    "Company": scid,
                    "PASS": int(s[1] or 0),
                    "CHECK/WARN": int(s[2] or 0),
                    "RERUN": int(s[3] or 0),
                    "Empty Rows": int(s[4] or 0),
                    "Non-3M Rows": int(s[5] or 0),
                    "Dup Groups": _dup_map.get(scid, 0),
                })
        except sqlite3.DatabaseError:
            pass
        conn.close()
    except sqlite3.DatabaseError:
        pass

    # Preload deep AR/IR periods (0% AI)
    try:
        from memory_store import list_ar_deep, get_ir_pres_deep
        for c in companies:
            cid_u = str(c.get("id", "")).upper()
            try:
                ar_by_co[cid_u] = {str(x.get("fy") or x.get("period") or "") for x in (list_ar_deep(cid_u) or []) if (x.get("fy") or x.get("period"))}
            except Exception:
                ar_by_co[cid_u] = set()
            try:
                ir_by_co[cid_u] = {str(x.get("period") or "") for x in (get_ir_pres_deep(cid_u) or []) if x.get("period")}
            except Exception:
                ir_by_co[cid_u] = set()
    except Exception:
        pass

    # Run Post-IPO audit across universe
    audits_by_co: dict[str, dict[str, Any]] = {}
    cov_rows: list[dict[str, Any]] = []
    for c in companies:
        cid = str(c.get("id", "")).upper()
        fl = get_all_company_filings(cid)
        au = compute_company_post_ipo_audit(
            cid, prices_db=prices_db, as_of_fy=27, as_of_q=2,
            filings=fl, fq_map=fq_by_co.get(cid), fe_map=fe_by_co.get(cid),
            ar_periods=ar_by_co.get(cid), ir_periods=ir_by_co.get(cid),
        )
        audits_by_co[cid] = au

        def _cell(dt: str) -> str:
            d = au["counts"][dt]
            flag = d["partial"] + d["rerun"]
            base = f"{d['ok']}/{d['exp']}"
            if d["exp"] == 0:
                return "— N/A"
            if d["ok"] == d["exp"]:
                return f"✅ {base}"
            if flag > 0:
                return f"⚠️ {base} ({flag} chk)"
            if d["ok"] > 0:
                return f"🟡 {base}"
            return f"❌ {base}"

        exp_tags = overrides.get(cid, {})
        exp_ok = any(exp_tags.get(k, "Unknown") != "Unknown" for k in ("us_export", "captive_cell", "dcr_mix"))
        n_issue = au["tot_partial"] + au["tot_rerun"]
        if au["tot_exp"] > 0 and au["tot_ok"] == au["tot_exp"]:
            st_lbl = "✅ Complete"
        elif au["tot_rerun"] > 0:
            st_lbl = f"🔁 {au['tot_rerun']} Rerun · {au['tot_missing']} Miss"
        elif au["tot_partial"] > 0:
            st_lbl = f"⚠️ {au['tot_partial']} Check · {au['tot_missing']} Miss"
        elif au["tot_ok"] > 0:
            st_lbl = f"🟡 {au['tot_missing']} Missing"
        else:
            st_lbl = "❌ Not Started"

        miss_summary = " | ".join(
            f"{dt}: {', '.join(au['counts'][dt]['missing_list'])}"
            for dt in ("Reg 33", "IR PPT", "Concall", "AR")
            if au["counts"][dt]["missing_list"]
        ) or "None"

        cov_rows.append({
            "Company": cid,
            "Sub-Sector": c.get("bucket") or c.get("layer") or "—",
            "Listed": au["start_label"],
            "Reg 33": _cell("Reg 33"),
            "IR PPT": _cell("IR PPT"),
            "Concall": _cell("Concall"),
            "AR": _cell("AR"),
            "Done %": f"{au['pct_ok']:.0f}%",
            "Status": st_lbl,
            "Missing (Post-IPO)": miss_summary,
            "Exposure": "✓" if exp_ok else "—",
            "_is_core": cid in CORE_6_IDS,
            "_has_gap": au["tot_missing"] > 0 or n_issue > 0,
            "_has_issue": n_issue > 0,
        })

    # Top filter bar (applies to KPIs, Coverage Matrix, and Action Queue)
    st.markdown("### 1. Master Post-IPO Coverage Matrix (All 4 Filing Types)")
    fc1, fc2 = st.columns([2, 1])
    cov_flt = fc1.radio(
        "Scope",
        ["Core 6", "All 34", "Has Gaps Only", "Needs Rerun / Check Only"],
        horizontal=True,
        key="d_cov_flt",
    )
    doc_flt = fc2.selectbox(
        "Focus Doc Type",
        ["All 4", "Reg 33", "IR PPT", "Concall", "AR"],
        key="d_doc_flt",
    )

    f_rows = cov_rows
    if cov_flt == "Core 6":
        f_rows = [r for r in cov_rows if r["_is_core"]]
    elif cov_flt == "Has Gaps Only":
        f_rows = [r for r in cov_rows if r["_has_gap"]]
    elif cov_flt == "Needs Rerun / Check Only":
        f_rows = [r for r in cov_rows if r["_has_issue"]]

    scoped_ids = {r["Company"] for r in f_rows}
    scoped_exp = sum(audits_by_co[cid]["tot_exp"] for cid in scoped_ids)
    scoped_ok = sum(audits_by_co[cid]["tot_ok"] for cid in scoped_ids)
    scoped_flag = sum(audits_by_co[cid]["tot_partial"] + audits_by_co[cid]["tot_rerun"] for cid in scoped_ids)
    scoped_miss = sum(audits_by_co[cid]["tot_missing"] for cid in scoped_ids)
    scoped_pct = round((scoped_ok / scoped_exp) * 100.0, 1) if scoped_exp > 0 else 0.0

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Post-IPO Slots (Scope)", f"{scoped_exp:,}", f"{len(scoped_ids)} companies")
    k2.metric("✅ Verified OK", f"{scoped_ok:,}", f"{scoped_pct:.1f}% complete")
    k3.metric("⚠️ Partial / Rerun", f"{scoped_flag:,}")
    k4.metric("❌ Missing PDFs", f"{scoped_miss:,}")

    disp_cov = [{k: v for k, v in r.items() if not k.startswith("_")} for r in f_rows]
    cov_df = pd.DataFrame(disp_cov)
    st.dataframe(cov_df, use_container_width=True, hide_index=True)
    if not cov_df.empty:
        st.download_button(
            "⬇ Export Coverage Matrix (.csv)",
            data=cov_df.to_csv(index=False).encode("utf-8"),
            file_name=f"post_ipo_coverage_{cov_flt.lower().replace(' ', '_')}.csv",
            mime="text/csv",
            key="d_cov_csv",
        )

    # 2. Selected Company Post-IPO Quarter Grid (No nested double expander!)
    st.markdown("### 2. Selected Company Post-IPO Grid (Since Listing → Q2 FY27)")
    co_options = [r["Company"] for r in f_rows] if f_rows else [c["id"] for c in companies]
    sel_cid = st.selectbox("Inspect Stock", co_options, key="d_mat_co")
    sel_au = audits_by_co[sel_cid]
    st.caption(
        f"**{sel_cid}** · First price date: `{sel_au['first_date']}` (expected from `{sel_au['start_label']}` → `Q2 FY27`) · "
        f"**Reg 33:** `{sel_au['counts']['Reg 33']['ok']}/{sel_au['counts']['Reg 33']['exp']}` · "
        f"**IR PPT:** `{sel_au['counts']['IR PPT']['ok']}/{sel_au['counts']['IR PPT']['exp']}` · "
        f"**Concall:** `{sel_au['counts']['Concall']['ok']}/{sel_au['counts']['Concall']['exp']}` · "
        f"**AR:** `{sel_au['counts']['AR']['ok']}/{sel_au['counts']['AR']['exp']}`"
    )
    if sel_au["grid_rows"]:
        st.dataframe(pd.DataFrame(sel_au["grid_rows"]), use_container_width=True, hide_index=True)
    else:
        st.info(f"No post-IPO quarters found for {sel_cid}.")

    # 3. Fix This Next — Plain-English Action Queue
    st.markdown("### 3. Fix This Next — Action Queue (Missing · Partial · Rerun)")
    aq1, aq2 = st.columns([1.4, 1.6])
    aq_scope = aq1.radio(
        "Queue Scope",
        [f"{sel_cid} Only", f"All in {cov_flt}"],
        horizontal=True,
        key="d_aq_scope",
    )
    aq_stat = aq2.radio(
        "Issue Type",
        ["All Issues", "RERUN / PARTIAL Only", "MISSING Only"],
        horizontal=True,
        key="d_aq_stat",
    )
    raw_actions: list[dict[str, Any]] = []
    target_ids = [sel_cid] if aq_scope.startswith(sel_cid) else list(scoped_ids)
    for tid in target_ids:
        raw_actions.extend(audits_by_co[tid]["actions"])
    if doc_flt != "All 4":
        raw_actions = [a for a in raw_actions if a["Doc Type"] == doc_flt]
    if aq_stat == "RERUN / PARTIAL Only":
        raw_actions = [a for a in raw_actions if a["_status_code"] in ("RERUN", "PARTIAL")]
    elif aq_stat == "MISSING Only":
        raw_actions = [a for a in raw_actions if a["_status_code"] == "MISSING"]

    if not raw_actions:
        st.success("✅ Zero pending items for the selected filters!")
    else:
        aq_disp = [{k: v for k, v in a.items() if not k.startswith("_")} for a in raw_actions]
        aq_df = pd.DataFrame(aq_disp)
        st.caption(f"Showing **{len(aq_df)}** actionable item(s). Each row tells you exactly **why** it's flagged and **where to click**.")
        st.dataframe(aq_df, use_container_width=True, hide_index=True)
        st.download_button(
            "⬇ Export Action Queue Checklist (.csv)",
            data=aq_df.to_csv(index=False).encode("utf-8"),
            file_name=f"fix_this_next_{sel_cid if aq_scope.startswith(sel_cid) else 'scope'}.csv",
            mime="text/csv",
            key="d_aq_csv",
        )

    # 4. QA Gate & Extraction Rulebook Proof
    st.markdown("### 4. QA Gate, Quarantine & Rulebook Proof")
    with st.expander(f"🛡 Quarantined Rows ({len(qa_flagged_rows)}) — Approve / Delete / Clear Empty", expanded=len(qa_flagged_rows) > 0):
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

    with st.expander("🧾 Extraction Rulebook & Audit Scorecard (PASS / Empty / Dup / Non-3M Proof)", expanded=False):
        st.caption("Enforced rules: `CONSOLIDATED` · `3M` (never 6M/12M in quarterly) · `₹ Cr` · 4-digit tie-out · 0 empty/dup rows.")
        if audit_proof_rows:
            st.dataframe(pd.DataFrame(audit_proof_rows), use_container_width=True, hide_index=True)
        else:
            st.info("No rows in `financials_quarterly` yet.")

    # 5. Unified Ingestion Center (Collapsed by default so coverage stays front & center)
    st.markdown("### 5. Unified Ingestion Center (Upload · Wave Runner)")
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

    with st.expander("🌊 85-Wave Batch Runner (Max 10 PDFs/click)", expanded=False):
        render_wave_runner_panel(companies, prices_db, api_key, gemini_model, key_prefix="d_wave")

    # 6. Structured Manual Entry & Overrides (0% AI)
    with st.expander("🛠 Structured Manual Entry & Overrides (Exposure Tags · Variant View)", expanded=False):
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

    # 7. Sync, Backup & Data Hygiene
    st.markdown("### 6. Sync, Backup & Data Hygiene")
    s1, s2, s3 = st.columns(3)
    if s1.button("🔄 SYNC JSON TO GITHUB", type="primary", use_container_width=True, key="d_sync_btn"):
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
    st.info("🛡 **Protected live files (never overwritten by code deploys):** `data/solar_memory.db`, `pending_updates.json`, `thesis_memory.json`, `capacity_gw.json`, `changelog.json`. Push large `.db` updates via Git CLI / GitHub Desktop.")
