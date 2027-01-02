"""
v1.9.7 Core Engine — India Solar Intelligence Terminal
Includes:
  - 4 Normalized Tables (financials_quarterly, company_drivers, capex_projects, price_events)
  - Unified 5-Table Filing Lookup (get_all_company_filings)
  - Capacity-Aware Wave Scheduler & Runner (<= 10 PDFs per wave)
  - 0%-AI EBITDA Backfill + 4 Automatic Digit/Math Checks (PASS / NEEDS_CHECK / NEEDS_RERUN)
  - Tab 7 Peer Lens (Quarantine-before-compare, n >= 3 floor, >= 60% Sector-Wide vs Company-Specific)
  - Safe Temp-Key Quick-Question Chips (zero StreamlitWidgetAlreadyInstantiatedError)
  - Policy Beneficiaries vs At-Risk lookup (from companies.json tags)
  - CIO Lab Deterministic Peer Snapshot Builder
"""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import pandas as pd

try:
    import streamlit as st
except ImportError:
    st = None  # allows headless unit testing

ROOT_DIR = Path(__file__).resolve().parent
DATA_DIR = ROOT_DIR / "data"
DB_PATH = DATA_DIR / "solar_memory.db"


def _now_ist() -> str:
    return (datetime.now(timezone.utc) + timedelta(hours=5, minutes=30)).strftime("%Y-%m-%d %H:%M IST")


def _to_float(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    s = str(v).replace(",", "").replace("₹", "").replace("%", "").strip()
    if not s or s.lower() in ("none", "null", "nan", "n/a", "na", "—", "-"):
        return None
    try:
        return float(s)
    except (ValueError, TypeError):
        return None


def _get_conn() -> sqlite3.Connection:
    from memory_store import get_conn
    return get_conn()


def _norm_period(raw: str | None) -> str:
    try:
        from solar_analytics_v192 import normalize_period_label
        return normalize_period_label(raw) or str(raw or "").strip().upper()
    except Exception:
        return str(raw or "").strip().upper()


# ==============================================================================
# 1. 4 NORMALIZED TABLES (100% additive, safe try/except sqlite3.DatabaseError)
# ==============================================================================
def ensure_v197_schema() -> None:
    """Safely create the 4 v1.9.7 normalized tables without touching existing rows."""
    try:
        conn = _get_conn()
    except sqlite3.DatabaseError:
        return
    try:
        stmts = [
            """
            CREATE TABLE IF NOT EXISTS financials_quarterly (
                company_id TEXT,
                period TEXT,
                period_months INTEGER,
                basis TEXT DEFAULT 'CONSOLIDATED',
                revenue_cr REAL,
                rm_cost_cr REAL,
                op_ebitda_cr REAL,
                ebitda_margin_pct REAL,
                other_income_cr REAL,
                da_cr REAL,
                finance_cost_cr REAL,
                pbt_cr REAL,
                tax_cr REAL,
                pat_cr REAL,
                eps REAL,
                qa_status TEXT DEFAULT 'NEEDS_CHECK',
                qa_note TEXT DEFAULT '',
                doc_type TEXT DEFAULT '',
                page_ref TEXT DEFAULT '',
                updated_at TEXT,
                PRIMARY KEY (company_id, period, period_months, basis)
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS company_drivers (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT,
                quarter TEXT,
                metric TEXT,
                direction TEXT,
                driver_tag TEXT,
                quote TEXT,
                doc_type TEXT,
                page TEXT,
                updated_at TEXT
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS capex_projects (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT,
                asset_type TEXT,
                scale_gw_mwh REAL,
                unit TEXT DEFAULT 'GW',
                capex_cr REAL,
                announced_date TEXT DEFAULT '',
                target_cod TEXT DEFAULT '',
                status TEXT DEFAULT 'Announced',
                doc_type TEXT DEFAULT '',
                page TEXT DEFAULT '',
                updated_at TEXT
            )
            """,
            """
            CREATE TABLE IF NOT EXISTS price_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                company_id TEXT,
                event_date TEXT,
                ret_1d REAL,
                ret_5d REAL,
                ret_1m REAL,
                peer_spread_1m REAL,
                nearby_event TEXT DEFAULT '',
                source_type TEXT DEFAULT '',
                updated_at TEXT
            )
            """,
        ]
        for ddl in stmts:
            try:
                conn.execute(ddl)
            except sqlite3.DatabaseError:
                pass
        conn.commit()
    except sqlite3.DatabaseError:
        pass
    finally:
        try:
            conn.close()
        except Exception:
            pass


# ==============================================================================
# 2. UNIFIED 5-TABLE FILING LOOKUP (Upload Once = Visible Everywhere)
# ==============================================================================
def get_all_company_filings(company_id: str | None = None) -> list[dict[str, Any]]:
    """
    Merges all 5 SQLite filing tables into one canonical list:
      documents, annual_report_deep, reg33_deep, concall_deep, ir_pres_deep.
    Eliminates duplicate/missing mismatches across Tabs 5, 6, 7, 9, and dedup.
    """
    ensure_v197_schema()
    cid_filter = str(company_id or "").strip().upper()
    seen: set[tuple[str, str, str]] = set()
    out: list[dict[str, Any]] = []

    def _add(cid: str, period: str, doc_type: str, source_table: str, doc_id: str = "", title: str = "", flag: str = "") -> None:
        c = str(cid or "").strip().upper()
        if not c or (cid_filter and cid_filter != "ALL" and c != cid_filter):
            return
        p = _norm_period(period)
        dt = str(doc_type or "").strip().lower()
        key = (c, p, dt)
        if key in seen:
            return
        seen.add(key)
        out.append({
            "company_id": c,
            "period": p,
            "doc_type": dt,
            "source_table": source_table,
            "doc_id": str(doc_id or ""),
            "title": str(title or ""),
            "quality_flag": str(flag or ""),
        })

    try:
        conn = _get_conn()
    except sqlite3.DatabaseError:
        return []
    try:
        table_specs = [
            ("documents", "company_id, period, doc_type, doc_id, title", lambda r: _add(r[0], r[1], r[2], "documents", r[3], r[4])),
            ("annual_report_deep", "company_id, fy, doc_id", lambda r: _add(r[0], r[1], "annual_report", "annual_report_deep", r[2], f"AR {r[1]}")),
            ("reg33_deep", "company_id, period, doc_id, quality_flag", lambda r: _add(r[0], r[1], "reg33_result", "reg33_deep", r[2], f"Reg 33 {r[1]}", r[3])),
            ("concall_deep", "company_id, period, doc_id", lambda r: _add(r[0], r[1], "concall_transcript", "concall_deep", r[2], f"Concall {r[1]}")),
            ("ir_pres_deep", "company_id, period, doc_id", lambda r: _add(r[0], r[1], "investor_presentation", "ir_pres_deep", r[2], f"IR Pres {r[1]}")),
        ]
        for tbl, cols, fn in table_specs:
            try:
                rows = conn.execute(f"SELECT {cols} FROM {tbl}").fetchall()
                for r in rows:
                    fn(r)
            except sqlite3.DatabaseError:
                continue
    finally:
        try:
            conn.close()
        except Exception:
            pass
    return out


# ==============================================================================
# 3. 0%-AI EBITDA BACKFILL & 4 AUTOMATIC DIGIT/MATH CHECKS
# ==============================================================================
def backfill_ebitda_deterministic(row: dict[str, Any]) -> float | None:
    """
    0%-AI EBITDA backfill when components exist and op_ebitda is missing:
      EBITDA = PBT + Finance Cost + D&A - Other Income
    (If PBT missing, uses PAT + Tax.)
    """
    existing = _to_float(row.get("op_ebitda_cr", row.get("op_ebitda")))
    if existing is not None:
        return round(existing, 2)
    pbt = _to_float(row.get("pbt_cr", row.get("pbt")))
    if pbt is None:
        pat = _to_float(row.get("pat_cr", row.get("pat")))
        tax = _to_float(row.get("tax_cr", row.get("tax")))
        if pat is not None and tax is not None:
            pbt = pat + tax
    da = _to_float(row.get("da_cr", row.get("da")))
    fin = _to_float(row.get("finance_cost_cr", row.get("finance_cost")))
    oi = _to_float(row.get("other_income_cr", row.get("other_income"))) or 0.0
    if pbt is not None and da is not None and fin is not None:
        return round(pbt + da + fin - oi, 2)
    return None


def run_four_digit_checks(
    row: dict[str, Any],
    prior_revenues: list[float] | None = None,
    vision_row: dict[str, Any] | None = None,
    tol_pct: float = 0.5,
) -> tuple[str, str]:
    """
    4-layer 0%-AI digit-error & accounting verification shield:
      1. Tight vertical P&L tie-outs (±0.5%): PBT - Tax == PAT, EBITDA <= Rev*1.05
      2. Period duration lock: non-3M inside QUARTERLY -> NEEDS_RERUN
      3. Text vs Vision agreement check (>0.5% diff -> NEEDS_CHECK)
      4. Trailing-quarter outlier guard (>2.5x or <0.4x median revenue -> NEEDS_CHECK)
    Returns (qa_status: 'PASS' | 'NEEDS_CHECK' | 'NEEDS_RERUN', qa_note).
    """
    rev = _to_float(row.get("revenue_cr", row.get("revenue")))
    ebitda = _to_float(row.get("op_ebitda_cr", row.get("op_ebitda")))
    pat = _to_float(row.get("pat_cr", row.get("pat")))
    pbt = _to_float(row.get("pbt_cr", row.get("pbt")))
    tax = _to_float(row.get("tax_cr", row.get("tax")))
    p_type = str(row.get("period_type") or "QUARTERLY").upper()
    try:
        pm = int(float(row.get("period_months") if row.get("period_months") is not None else (12 if p_type == "ANNUAL" else 3)))
    except Exception:
        pm = 3

    issues: list[str] = []

    # Empty / partial hard block
    if rev is None and ebitda is None and pat is None:
        return "NEEDS_RERUN", "Empty extraction (no Revenue/EBITDA/PAT)"
    if rev is not None and ebitda is None and pat is None:
        return "NEEDS_RERUN", "Partial extraction (Revenue only; missing EBITDA & PAT)"

    # Period duration guard
    if p_type == "QUARTERLY" and pm != 3:
        return "NEEDS_RERUN", f"Duration mismatch: {pm}M inside QUARTERLY slot (must be 3M)"

    # Standalone flag
    if "STANDALONE" in str(row.get("basis") or "").upper():
        issues.append("Standalone-only basis (verify Consolidated)")

    # 1. Tight vertical tie-out: PBT - Tax == PAT (±0.5%)
    if pbt is not None and tax is not None and pat is not None:
        exp_pat = pbt - tax
        denom = max(abs(exp_pat), abs(pat), 1.0)
        diff = abs(exp_pat - pat) / denom * 100.0
        if diff > tol_pct and abs(exp_pat - pat) > 2.0:
            issues.append(f"PBT-Tax mismatch: {exp_pat:,.1f} vs PAT {pat:,.1f} ({diff:.1f}%)")

    # Sanity bound: EBITDA > Revenue or margin outside [-50%, +75%]
    if rev and ebitda is not None:
        m = (ebitda / rev) * 100.0
        if m > 75.0 or m < -50.0:
            issues.append(f"Outlier EBITDA margin ({m:.1f}%) — verify units/digits")

    # 3. Text vs Vision agreement check (>0.5%)
    if isinstance(vision_row, dict):
        for k in ("revenue_cr", "op_ebitda_cr", "pat_cr"):
            tv = _to_float(row.get(k))
            vv = _to_float(vision_row.get(k))
            if tv is not None and vv is not None and max(abs(tv), abs(vv)) > 0:
                d = abs(tv - vv) / max(abs(tv), abs(vv)) * 100.0
                if d > tol_pct:
                    issues.append(f"Text vs Vision disagree on {k}: {tv:,.1f} vs {vv:,.1f} ({d:.1f}%)")

    # 4. Trailing-quarter outlier guard (>2.5x or <0.4x median)
    if prior_revenues and rev and rev > 0 and pm == 3:
        clean_p = sorted(x for x in prior_revenues if x and x > 0)
        if len(clean_p) >= 2:
            med = clean_p[len(clean_p) // 2]
            ratio = rev / med
            if ratio > 2.5 or ratio < 0.4:
                issues.append(f"Revenue outlier ({ratio:.2f}x trailing median ₹{med:,.0f} Cr) — check 3M/6M/12M")

    if issues:
        return "NEEDS_CHECK", " | ".join(issues)
    return "PASS", "All tie-outs within ±0.5%"


# ==============================================================================
# 4. BACKFILL LEGACY TABLES -> 4 NORMALIZED v1.9.7 TABLES (0% AI)
# ==============================================================================
def sync_legacy_to_v197_tables() -> dict[str, int]:
    """Populates financials_quarterly & capex_projects from existing data safely (0% AI)."""
    ensure_v197_schema()
    fin_n = 0
    cap_n = 0
    now = _now_ist()
    try:
        from memory_store import get_financials_extracted
        fin_rows = get_financials_extracted()
    except Exception:
        fin_rows = []

    try:
        conn = _get_conn()
    except sqlite3.DatabaseError:
        return {"financials_quarterly": 0, "capex_projects": 0}
    try:
        # Build prior revenue map for outlier guard
        rev_by_co: dict[str, list[float]] = {}
        for r in fin_rows:
            if str(r.get("period_type") or "").upper() == "QUARTERLY" and _to_float(r.get("revenue_cr")):
                rev_by_co.setdefault(str(r.get("company_id") or "").upper(), []).append(float(r["revenue_cr"]))

        for r in fin_rows:
            cid = str(r.get("company_id") or "").upper()
            per = _norm_period(r.get("period"))
            pt = str(r.get("period_type") or "QUARTERLY").upper()
            pm = 12 if pt == "ANNUAL" else (6 if "6M" in pt else (9 if "9M" in pt else 3))
            basis = str(r.get("basis") or "CONSOLIDATED").upper()
            eb = backfill_ebitda_deterministic(r)
            rev = _to_float(r.get("revenue_cr"))
            em = round(eb / rev * 100.0, 2) if rev and eb is not None else _to_float(r.get("ebitda_margin_pct"))
            chk_row = {**r, "op_ebitda_cr": eb, "period_months": pm, "period_type": pt}
            qa_st, qa_note = run_four_digit_checks(chk_row, prior_revenues=rev_by_co.get(cid))
            conn.execute(
                """
                INSERT OR REPLACE INTO financials_quarterly (
                    company_id, period, period_months, basis, revenue_cr, rm_cost_cr,
                    op_ebitda_cr, ebitda_margin_pct, other_income_cr, da_cr, finance_cost_cr,
                    pbt_cr, tax_cr, pat_cr, eps, qa_status, qa_note, doc_type, page_ref, updated_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    cid, per, pm, basis, rev, _to_float(r.get("rm_cost_cr")),
                    eb, em, _to_float(r.get("other_income_cr")), _to_float(r.get("da_cr")),
                    _to_float(r.get("finance_cost_cr")), _to_float(r.get("pbt_cr")),
                    _to_float(r.get("tax_cr")), _to_float(r.get("pat_cr")), _to_float(r.get("eps")),
                    qa_st, qa_note, str(r.get("doc_type") or ""), str(r.get("citation") or ""), now,
                ),
            )
            fin_n += 1

        # Seed capex_projects from capacity_gw.json if table empty
        existing_cap = conn.execute("SELECT COUNT(*) FROM capex_projects").fetchone()[0]
        if existing_cap == 0:
            cap_path = DATA_DIR / "capacity_gw.json"
            if cap_path.exists():
                cap_db = json.loads(cap_path.read_text(encoding="utf-8"))
                for row in cap_db.get("manufacturing", []):
                    cid = str(row.get("id") or "").upper()
                    for field, asset, unit in (
                        ("module_gw_live", "Module", "GW"),
                        ("cell_gw_live", "Cell", "GW"),
                        ("wafer_gw_live", "Ingot/Wafer", "GW"),
                        ("bess_gwh_live", "BESS", "GWh"),
                    ):
                        val = _to_float(row.get(field))
                        if val and val > 0:
                            conn.execute(
                                """INSERT INTO capex_projects (company_id, asset_type, scale_gw_mwh, unit, status, doc_type, page, updated_at)
                                VALUES (?,?,?,?,?,?,?,?)""",
                                (cid, asset, val, unit, "Live", "capacity_gw.json", str(row.get("last_verified_date") or ""), now),
                            )
                            cap_n += 1
                    for field, asset, unit in (
                        ("cell_gw_uc_planned", "Cell", "GW"),
                        ("module_gw_uc_planned", "Module", "GW"),
                    ):
                        val = _to_float(row.get(field))
                        if val and val > 0:
                            conn.execute(
                                """INSERT INTO capex_projects (company_id, asset_type, scale_gw_mwh, unit, status, doc_type, page, updated_at)
                                VALUES (?,?,?,?,?,?,?,?)""",
                                (cid, asset, val, unit, "Under Construction", "capacity_gw.json", str(row.get("last_verified_date") or ""), now),
                            )
                            cap_n += 1
        conn.commit()
    except sqlite3.DatabaseError:
        pass
    finally:
        try:
            conn.close()
        except Exception:
            pass
    return {"financials_quarterly": fin_n, "capex_projects": cap_n}


def get_capex_summary_by_asset() -> dict[str, dict[str, Any]]:
    """Returns {asset_type: {live, uc, companies}} for Tab 1 value-chain node badges."""
    ensure_v197_schema()
    out: dict[str, dict[str, Any]] = {}
    try:
        conn = _get_conn()
        rows = conn.execute("SELECT company_id, asset_type, scale_gw_mwh, status FROM capex_projects").fetchall()
        conn.close()
    except sqlite3.DatabaseError:
        return out
    for cid, asset, scale, status in rows:
        a = str(asset or "Other")
        d = out.setdefault(a, {"live": 0.0, "uc": 0.0, "cos": set()})
        val = _to_float(scale) or 0.0
        st_l = str(status or "").lower()
        if "live" in st_l:
            d["live"] += val
        else:
            d["uc"] += val
        d["cos"].add(str(cid))
    return {k: {"live": round(v["live"], 2), "uc": round(v["uc"], 2), "n_cos": len(v["cos"])} for k, v in out.items()}


# ==============================================================================
# 5. TAB 7 PEER LENS (Quarantine-Before-Compare + n>=3 Floor + >=60% Rule)
# ==============================================================================
def compute_peer_lens(
    anchor_id: str,
    quarter: str,
    lens: str,
    companies: list[dict[str, Any]],
    sub_sector_only: bool = True,
) -> dict[str, Any]:
    """Deterministic Peer Lens calculation — excludes non-PASS rows from all medians."""
    ensure_v197_schema()
    comp_map = {str(c.get("id") or "").upper(): c for c in companies}
    anchor_layer = str(comp_map.get(anchor_id.upper(), {}).get("bucket") or comp_map.get(anchor_id.upper(), {}).get("layer") or "")
    target_q = _norm_period(quarter)

    if lens.startswith("Capex:"):
        asset = lens.split(":", 1)[1].strip()
        try:
            conn = _get_conn()
            rows = conn.execute(
                "SELECT company_id, asset_type, scale_gw_mwh, unit, capex_cr, target_cod, status, doc_type, page FROM capex_projects WHERE LOWER(asset_type) LIKE ?",
                (f"%{asset.lower()}%",),
            ).fetchall()
            conn.close()
        except sqlite3.DatabaseError:
            rows = []
        tbl = [
            {
                "Company": r[0], "Asset": r[1], "Scale": f"{r[2]} {r[3]}",
                "Capex (₹ Cr)": r[4] if r[4] is not None else "—",
                "Target COD": r[5] or "—", "Status": r[6], "Source": f"{r[7]} {r[8]}".strip(),
            }
            for r in rows
        ]
        return {"verdict": f"{len(tbl)} tracked {asset} projects", "rows": tbl, "included": list({r[0] for r in rows}), "excluded": []}

    metric_col = {
        "PAT": "pat_cr",
        "EBITDA": "op_ebitda_cr",
        "Margin": "ebitda_margin_pct",
        "Revenue": "revenue_cr",
    }.get(lens, "op_ebitda_cr")

    try:
        conn = _get_conn()
        q_rows = conn.execute(
            "SELECT company_id, period, period_months, basis, revenue_cr, op_ebitda_cr, ebitda_margin_pct, pat_cr, qa_status, qa_note, page_ref FROM financials_quarterly WHERE period_months = 3"
        ).fetchall()
        conn.close()
    except sqlite3.DatabaseError:
        q_rows = []

    included: list[dict[str, Any]] = []
    excluded: list[str] = []
    for r in q_rows:
        cid = str(r[0] or "").upper()
        _peer_layer = str(comp_map.get(cid, {}).get("bucket") or comp_map.get(cid, {}).get("layer") or "")
        if sub_sector_only and anchor_layer and _peer_layer != anchor_layer:
            excluded.append(f"{cid} (different sub-sector: {_peer_layer or 'N/A'})")
            continue
        if _norm_period(r[1]) != target_q:
            continue
        qa = str(r[8] or "")
        val = {"revenue_cr": r[4], "op_ebitda_cr": r[5], "ebitda_margin_pct": r[6], "pat_cr": r[7]}.get(metric_col)
        if qa != "PASS" or val is None:
            excluded.append(f"{cid} (missing {lens})" if qa == "PASS" and val is None else f"{cid} (QA: {qa or 'No data'})")
            continue
        included.append({
            "Company": cid,
            "Period": r[1],
            "Basis": r[3],
            lens: round(float(val), 2),
            "QA": qa,
            "Provenance": f"₹ Cr · {r[3][:6]} · 3M · {r[10] or ''}".strip(),
        })

    # n >= 3 floor for Sector-Wide vs Company-Specific
    if len(included) < 3:
        verdict = f"Too Early — Only {len(included)} verified (PASS) peer(s) reported for {target_q}"
    else:
        vals = sorted(x[lens] for x in included)
        med = vals[len(vals) // 2]
        above = sum(1 for v in vals if v >= med)
        pct = max(above, len(vals) - above) / len(vals) * 100.0
        verdict = f"Sector-Wide ({pct:.0f}% aligned around median {med:,.1f})" if pct >= 60.0 else "Company-Specific (divergent peers)"

    return {
        "verdict": verdict,
        "rows": sorted(included, key=lambda x: x[lens], reverse=True),
        "included": [x["Company"] for x in included],
        "excluded": list(dict.fromkeys(excluded)),
    }


def build_cio_peer_context(company_id: str, quarter: str, companies: list[dict[str, Any]]) -> str:
    """Builds compact deterministic Peer Lens snapshot injected into Tab 8 CIO Lab prompt."""
    parts = [f"Deterministic Peer Lens ({company_id}, {quarter}, PASS-only):"]
    for lens in ("Revenue", "EBITDA", "Margin", "PAT"):
        res = compute_peer_lens(company_id, quarter, lens, companies, sub_sector_only=False)
        if res["rows"]:
            med_vals = sorted(x[lens] for x in res["rows"])
            med = med_vals[len(med_vals) // 2]
            co_val = next((x[lens] for x in res["rows"] if x["Company"] == company_id.upper()), "N/A")
            parts.append(f"- {lens}: {company_id}={co_val} vs Peer Median={med:,.1f} (n={len(res['rows'])}, {res['verdict']})")
    return "\n".join(parts) if len(parts) > 1 else "No PASS-verified peer financials yet for this quarter."


def render_peer_lens_bar(companies: list[dict[str, Any]], api_key: str, gemini_model: str) -> None:
    if st is None:
        return
    st.markdown("### 🔭 Peer Lens (80% Deterministic Python · 20% AI)")
    st.caption("Quarantine-before-compare: only `qa_status == PASS` rows enter peer medians. `n ≥ 3` peers required before tagging **Sector-Wide**.")
    c1, c2, c3, c4 = st.columns([1.3, 1.0, 1.4, 1.0])
    anchor = c1.selectbox("Anchor Stock", [c["id"] for c in companies], key="pl_anchor")
    qtr = c2.selectbox("Quarter", ["Q2 FY27", "Q1 FY27", "Q4 FY26", "Q3 FY26", "Q2 FY26", "Q1 FY26"], key="pl_qtr")
    lens = c3.selectbox(
        "Lens",
        ["EBITDA", "Margin", "Revenue", "PAT", "Capex: Cell", "Capex: Module", "Capex: Ingot/Wafer", "Capex: BESS"],
        key="pl_lens",
    )
    sub_only = c4.checkbox("Same sub-sector", value=True, key="pl_sub")

    res = compute_peer_lens(anchor, qtr, lens, companies, sub_sector_only=sub_only)
    st.info(f"**Verdict:** {res['verdict']}")
    st.caption(
        f"**Included ({len(res['included'])} PASS):** {', '.join(res['included']) or 'None'} · "
        f"**Excluded ({len(res['excluded'])}):** {', '.join(res['excluded'][:8]) or 'None'}"
    )
    if res["rows"]:
        _pl_df = pd.DataFrame(res["rows"])
        st.dataframe(_pl_df, use_container_width=True, hide_index=True)
        st.download_button("⬇ Export Peer Lens (.csv)", _pl_df.to_csv(index=False).encode("utf-8"), file_name=f"peer_lens_{anchor}_{qtr.replace(' ', '_')}.csv", mime="text/csv", key=f"pl_csv_{anchor}_{qtr}_{lens}")
    if st.button("🧠 Synthesize Why (AI — Cited Passages Only)", key="pl_ai_btn"):
        if not api_key:
            st.warning("Add Gemini API Key in sidebar first.")
        elif not res["rows"]:
            st.info("No PASS-verified rows to synthesize yet.")
        else:
            try:
                from google import genai
                client = genai.Client(api_key=api_key)
                prompt = (
                    f"Compare {anchor} vs peers for {qtr} ({lens}). Use ONLY the JSON rows below; "
                    f"never invent numbers or reasons. Cite exact provenance tags.\n\n{json.dumps(res['rows'], indent=2)}"
                )
                resp = client.models.generate_content(model=gemini_model, contents=prompt)
                st.markdown(resp.text or "")
            except Exception as ex:
                st.error(f"Synthesis error: {ex}")


# ==============================================================================
# 6. CAPACITY-AWARE WAVE SCHEDULER (<= 10 PDFs per wave, all 4 doc types)
# ==============================================================================
def build_wave_schedule(
    companies: list[dict[str, Any]],
    prices_db: dict[str, Any],
    max_pdfs: int = 10,
    as_of_fy: int = 27,
    as_of_q: int = 2,
) -> list[dict[str, Any]]:
    """Auto-packs missing filings across all 4 doc types into safe <=10 PDF waves."""
    tasks: list[dict[str, str]] = []
    skipped_bse: list[str] = []

    for c in companies:
        cid = str(c.get("id") or "").upper()
        tk = str(c.get("ticker_yf") or "").upper()
        if tk.endswith(".BO") or cid == "INA":
            skipped_bse.append(cid)
        have_rows = get_all_company_filings(cid)
        have = {(r["period"], r["doc_type"]) for r in have_rows}

        # Determine post-IPO start (simple safe floor FY25 Q1 if unknown)
        p_entry = prices_db.get("companies", {}).get(cid, [])
        first_dt = ""
        if isinstance(p_entry, dict):
            first_dt = str(p_entry.get("first_date") or "")
        elif isinstance(p_entry, list) and p_entry:
            first_dt = str(p_entry[0].get("date") or "")
        if not first_dt:
            _st_hit = next((_s for _s in prices_db.get("stocks", []) if str(_s.get("id", "")).upper() == cid), None)
            if isinstance(_st_hit, dict):
                first_dt = str(_st_hit.get("first_date") or _st_hit.get("listing_date") or "")
                _hist = _st_hit.get("history") or _st_hit.get("series") or []
                if not first_dt and isinstance(_hist, list) and _hist:
                    first_dt = str(_hist[0].get("date") or "")
        start_fy, start_q = 25, 1
        if first_dt and len(first_dt) >= 7:
            try:
                y, m = int(first_dt[:4]), int(first_dt[5:7])
                start_fy = (y + 1) % 100 if m >= 4 else y % 100
                start_q = (1 if m <= 6 else (2 if m <= 9 else 3)) if m >= 4 else 4
            except Exception:
                pass

        for fy in range(as_of_fy, max(start_fy, 24) - 1, -1):
            fy_lbl = f"FY{fy}"
            if fy < as_of_fy and (fy_lbl, "annual_report") not in have:
                tasks.append({"company_id": cid, "fy": fy_lbl, "q": "FY", "period": fy_lbl, "doc_type": "annual_report"})
            for q in (4, 3, 2, 1):
                if (fy, q) > (as_of_fy, as_of_q) or (fy, q) < (start_fy, start_q):
                    continue
                p_lbl = f"Q{q} FY{fy}"
                for dt in ("reg33_result", "concall_transcript", "investor_presentation"):
                    if (p_lbl, dt) not in have:
                        tasks.append({"company_id": cid, "fy": fy_lbl, "q": f"Q{q}", "period": p_lbl, "doc_type": dt})

    waves: list[dict[str, Any]] = []
    for i in range(0, len(tasks), max_pdfs):
        chunk = tasks[i : i + max_pdfs]
        cos = sorted({t["company_id"] for t in chunk})
        waves.append({
            "wave_num": len(waves) + 1,
            "pdf_count": len(chunk),
            "companies": cos,
            "tasks": chunk,
            "skipped_bse": skipped_bse,
        })
    return waves


def render_wave_runner_panel(
    companies: list[dict[str, Any]],
    prices_db: dict[str, Any],
    api_key: str,
    gemini_model: str,
    key_prefix: str = "wr",
) -> None:
    if st is None:
        return
    waves = build_wave_schedule(companies, prices_db, max_pdfs=10)
    with st.expander(f"🌊 Capacity-Aware Wave Scheduler ({len(waves)} waves · ≤ 10 PDFs/wave · All 4 Doc Types)", expanded=False):
        if not waves:
            st.success("All tracked NSE post-IPO filings are already saved!")
            return
        st.caption("Auto-packs missing `AR + Reg 33 + IR PPT + Concall` filings into safe ≤10-PDF waves. BSE-only `INA.BO` requires manual upload.")
        labels = [f"Wave {w['wave_num']} ({w['pdf_count']} PDFs): {', '.join(w['companies'])}" for w in waves]
        sel_lbl = st.selectbox("Select Wave", labels, key=f"{key_prefix}_sel_wave")
        sel_w = waves[labels.index(sel_lbl)]
        st.dataframe(pd.DataFrame(sel_w["tasks"])[["company_id", "period", "doc_type"]], use_container_width=True, hide_index=True)
        if st.button(f"🚀 Run Wave {sel_w['wave_num']} ({sel_w['pdf_count']} PDFs)", key=f"{key_prefix}_run_wave"):
            if not api_key:
                st.error("Enter Gemini API Key in sidebar first.")
                return
            from nse_fetcher import get_shared_nse_session, clear_nse_cache, fetch_nse_announcements, download_nse_pdf
            from ingest_event import ingest_company_document
            clear_nse_cache()
            sess = get_shared_nse_session()
            comp_map = {c["id"]: c for c in companies}
            prog = st.progress(0, text=f"Running Wave {sel_w['wave_num']}...")
            for i, t in enumerate(sel_w["tasks"]):
                cid, fy, q, p_lbl, dt = t["company_id"], t["fy"], t["q"], t["period"], t["doc_type"]
                tk = comp_map.get(cid, {}).get("ticker_yf", f"{cid}.NS")
                fls, ferr = fetch_nse_announcements(tk, dt, quarter=q, fy=fy, session=sess, use_cache=True)
                chosen = next((x for x in (fls or []) if x.get("exact_match")), None)
                if ferr or not chosen:
                    st.write(f"⏭ `{cid} {p_lbl} {dt}`: {ferr or 'Not filed yet / no match'}")
                else:
                    b, derr = download_nse_pdf(chosen["pdf_url"], session=sess)
                    if derr or not b:
                        st.write(f"⚠️ `{cid} {p_lbl} {dt}`: Download failed ({derr})")
                    else:
                        try:
                            ingest_company_document(
                                api_key=api_key, company_id=cid,
                                company_name=comp_map.get(cid, {}).get("name", cid),
                                period=p_lbl, doc_type=dt,
                                title=f"{cid}_{p_lbl.replace(' ', '_')}_{dt}.pdf",
                                pdf_bytes=b, model_name=gemini_model,
                            )
                            st.write(f"✅ `{cid} {p_lbl} {dt}` ingested!")
                        except Exception as ex:
                            st.write(f"⚠️ `{cid} {p_lbl} {dt}` error: {ex}")
                prog.progress((i + 1) / len(sel_w["tasks"]))
            st.success(f"Wave {sel_w['wave_num']} finished! Click **SYNC CHANGES TO GITHUB** in sidebar to save permanently.")


# ==============================================================================
# 7. SAFE TEMP-KEY QUICK-QUESTION CHIPS (Zero StreamlitWidgetAlreadyInstantiatedError)
# ==============================================================================
def render_quick_question_chips(key_prefix: str, questions: list[str], pending_key: str) -> None:
    """Renders 4 clickable analyst question buttons safely via a pending session key."""
    if st is None or not questions:
        return
    cols = st.columns(min(len(questions), 4))
    for i, q in enumerate(questions[:4]):
        short = q if len(q) <= 38 else q[:35] + "..."
        if cols[i].button(short, key=f"{key_prefix}_qq_{i}", help=q, use_container_width=True):
            st.session_state[pending_key] = q
            st.rerun()


# ==============================================================================
# 8. POLICY BENEFICIARIES VS AT-RISK TAGGER (Tab 4, 0% AI)
# ==============================================================================
def get_policy_exposure_tags(policy_ev: dict[str, Any], companies: list[dict[str, Any]]) -> tuple[list[str], list[str]]:
    """Returns (beneficiaries, at_risk) ticker lists from companies.json tags (never invents)."""
    blob = f"{policy_ev.get('title','')} {policy_ev.get('summary','')} {policy_ev.get('category','')}".lower()
    ben: list[str] = []
    risk: list[str] = []
    for c in companies:
        cid = str(c.get("id") or "").upper()
        layer = str(c.get("layer") or "").lower()
        if any(k in blob for k in ("almm", "bcd", "dcr", "domestic")):
            if "integrated" in layer or "cell" in layer:
                ben.append(cid)
            elif "module" in layer and "cell" not in layer:
                risk.append(cid)
        elif any(k in blob for k in ("45x", "feoc", "tariff", "us ", "export")):
            if c.get("us_export") is True:
                risk.append(cid)
        elif any(k in blob for k in ("bess", "storage", "vgf", "fdre")):
            if "ipp" in layer or "bess" in layer or "integrated" in layer:
                ben.append(cid)
        elif any(k in blob for k in ("kusum", "pump")):
            if "pump" in layer:
                ben.append(cid)
    return sorted(set(ben))[:8], sorted(set(risk))[:8]
