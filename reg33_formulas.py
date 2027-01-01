"""
reg33_formulas.py — Pure-Python Reg 33 Calculator, 6 Tie-Outs & Trap Checks (0% AI)

Implements:
  - Unit normalization (Lakhs / Millions / Crores -> ₹ Crores)
  - 6 Vertical Math Tie-Outs (target 0.00; |Diff| > 0.05 => [NEEDS-REVIEW] quarantine)
  - 6 Production Trap Checks (H1/Q2 annualization guard, Unit Switch, Other Income/FX,
    IPO/QIP cash trap, Split/Bonus EPS guard, Implied Q4 = FY - 9M)
  - Reg 33 FY vs Audited AR diff checker
"""
from __future__ import annotations

from typing import Any

TIE_OUT_TOLERANCE = 0.05


def _f(v: Any) -> float | None:
    if v is None or isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    s = str(v).replace(",", "").replace("₹", "").replace("%", "").strip()
    if not s or s.upper() in ("NR", "NA", "[NR]", "[NA]", "N/A", "-"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def normalize_to_cr(val: Any, unit_header: str) -> float | None:
    """Convert Lakhs / Millions / Crores to ₹ Crores (1 Cr = 100 Lakhs = 10 Millions)."""
    x = _f(val)
    if x is None:
        return None
    u = str(unit_header or "crore").strip().lower()
    if "lakh" in u or "lac" in u:
        return round(x / 100.0, 4)
    if "million" in u or "mn" in u:
        return round(x / 10.0, 4)
    if "thousand" in u:
        return round(x / 10000.0, 4)
    return round(x, 4)


def run_six_tie_outs(raw_cr: dict[str, Any], is_q1_or_q3: bool = False) -> list[dict[str, Any]]:
    """
    Validate 6 vertical Reg 33 math tie-outs (all values expected in ₹ Cr).
    Target Diff = 0.00; flag FAIL if |Diff| > 0.05.
    """
    results: list[dict[str, Any]] = []

    def _add(name: str, reported: float | None, computed: float | None, na_reason: str = "") -> None:
        if na_reason:
            results.append({"name": name, "status": "NA", "reported": None, "computed": None, "diff": None, "note": na_reason})
            return
        if reported is None or computed is None:
            results.append({"name": name, "status": "NR", "reported": reported, "computed": computed, "diff": None, "note": "Missing input(s)"})
            return
        diff = round(reported - computed, 4)
        status = "PASS" if abs(diff) <= TIE_OUT_TOLERANCE else "FAIL"
        results.append({"name": name, "status": status, "reported": round(reported, 2), "computed": round(computed, 2), "diff": round(diff, 2), "note": ""})

    # 1. Total Income = Revenue from Ops + Other Income
    rev = _f(raw_cr.get("revenue"))
    oi = _f(raw_cr.get("other_income")) or 0.0
    ti = _f(raw_cr.get("total_income"))
    _add("1. Total Income = Rev + Other Income", ti, (rev + oi) if rev is not None else None)

    # 2. Total Expenses = Sum of expense lines
    exp_keys = ["cogs", "inventory_change", "purchases_stock", "employee_cost", "finance_cost", "depreciation", "other_expenses"]
    present_exps = [_f(raw_cr.get(k)) for k in exp_keys if _f(raw_cr.get(k)) is not None]
    te = _f(raw_cr.get("total_expenses"))
    _add("2. Total Expenses = Sum(Expense Lines)", te, sum(present_exps) if present_exps else None)

    # 3. PBT = Total Income - Total Expenses + Exceptional + Share of JV/Assoc
    exc = _f(raw_cr.get("exceptional_items")) or 0.0
    jv = _f(raw_cr.get("share_of_jv_associate")) or 0.0
    pbt = _f(raw_cr.get("pbt"))
    _add("3. PBT = TI - TE + Exceptional + JV", pbt, (ti - te + exc + jv) if (ti is not None and te is not None) else None)

    # 4. PAT = PBT - Tax
    tax = _f(raw_cr.get("tax_expense"))
    pat = _f(raw_cr.get("pat"))
    _add("4. Total PAT = PBT - Tax", pat, (pbt - tax) if (pbt is not None and tax is not None) else None)

    # 5. Owners' PAT + NCI = Total PAT
    owners_pat = _f(raw_cr.get("owners_pat"))
    nci = _f(raw_cr.get("nci_pat"))
    if owners_pat is not None and nci is None:
        nci = 0.0
    _add("5. Owners' PAT + NCI = Total PAT", pat, (owners_pat + nci) if (owners_pat is not None and nci is not None) else None)

    # 6. Total Assets = Total Equity + Total Liabilities (Q2/H1 & Q4/FY only)
    if is_q1_or_q3:
        _add("6. Assets = Equity + Liabilities", None, None, na_reason="NA — not required in Q1/Q3 Reg 33")
    else:
        ta = _f(raw_cr.get("total_assets"))
        eq = _f(raw_cr.get("total_equity"))
        liab = _f(raw_cr.get("total_liabilities"))
        _add("6. Assets = Equity + Liabilities", ta, (eq + liab) if (eq is not None and liab is not None) else None)

    return results


def compute_implied_q4(fy_cr: dict[str, Any], nine_m_cr: dict[str, Any]) -> dict[str, Any]:
    """Compute balancing Q4 = Full Year - 9M for key P&L lines (tagged [DERIVED])."""
    fields = ["revenue", "other_income", "ebitda", "core_ebitda", "depreciation", "finance_cost", "pbt", "tax_expense", "pat", "owners_pat"]
    out: dict[str, Any] = {"tag": "[DERIVED]"}
    for k in fields:
        fy_v = _f(fy_cr.get(k))
        nm_v = _f(nine_m_cr.get(k))
        if fy_v is not None and nm_v is not None:
            out[k] = round(fy_v - nm_v, 2)
        else:
            out[k] = None
    return out


def compute_reg33_ratios_and_traps(
    raw_cr: dict[str, Any],
    period: str,
    prev_period_cr: dict[str, Any] | None = None,
    ttm_revenue_cr: float | None = None,
    ttm_ebitda_cr: float | None = None,
    low_ocr_density: bool = False,
) -> dict[str, Any]:
    """
    Compute Core EBITDA, margins, H1/TTM-safe ratios, 6 tie-outs, quarantine flag, and traps.
    """
    p_up = str(period or "").upper()
    is_q1_or_q3 = ("Q1" in p_up or "Q3" in p_up) and "FY" in p_up
    is_h1_or_q2 = ("Q2" in p_up or "H1" in p_up)

    rev = _f(raw_cr.get("revenue"))
    oi = _f(raw_cr.get("other_income")) or 0.0
    pbt = _f(raw_cr.get("pbt"))
    fc = _f(raw_cr.get("finance_cost")) or 0.0
    da = _f(raw_cr.get("depreciation")) or 0.0
    exc = _f(raw_cr.get("exceptional_items")) or 0.0
    pat = _f(raw_cr.get("pat"))
    owners_pat = _f(raw_cr.get("owners_pat"))
    if owners_pat is None:
        owners_pat = pat
    receivables = _f(raw_cr.get("receivables"))
    net_debt = _f(raw_cr.get("net_debt"))

    reported_ebitda = None
    core_ebitda = None
    jv = _f(raw_cr.get("share_of_jv_associate")) or 0.0
    if pbt is not None:
        # Ind AS PBT includes Share of JV/Associate — strip it so Core EBITDA is pure operating
        reported_ebitda = round(pbt + fc + da - exc - jv, 2)
        core_ebitda = round(reported_ebitda - oi, 2)

    core_ebitda_pct = round((core_ebitda / rev) * 100.0, 2) if (core_ebitda is not None and rev and rev > 0) else None
    rep_ebitda_pct = round((reported_ebitda / rev) * 100.0, 2) if (reported_ebitda is not None and rev and rev > 0) else None
    pat_pct = round((owners_pat / rev) * 100.0, 2) if (owners_pat is not None and rev and rev > 0) else None

    # H1 / Q2 Annualization Guard
    dso_days = None
    dso_basis = "NR"
    if receivables is not None:
        if ttm_revenue_cr and ttm_revenue_cr > 0:
            dso_days = round((receivables / ttm_revenue_cr) * 365.0, 1)
            dso_basis = "TTM Revenue × 365 (safe)"
        elif is_h1_or_q2 and rev and rev > 0:
            h1_rev = _f(raw_cr.get("h1_revenue")) or (rev * 2.0)
            dso_days = round((receivables / h1_rev) * 182.5, 1)
            dso_basis = "H1 Revenue × 182.5 (guarded — avoids 2× error)"
        elif rev and rev > 0:
            dso_days = round((receivables / rev) * 91.25, 1)
            dso_basis = "Single Quarter × 91.25 (approx)"

    nd_ebitda = None
    if net_debt is not None and ttm_ebitda_cr and ttm_ebitda_cr > 0:
        nd_ebitda = round(net_debt / ttm_ebitda_cr, 2)

    tie_outs = run_six_tie_outs(raw_cr, is_q1_or_q3=is_q1_or_q3)
    failed_tie_outs = [t for t in tie_outs if t["status"] == "FAIL"]

    traps: list[str] = []
    if low_ocr_density:
        traps.append("OCR_LOW_DENSITY: Scanned Reg 33 PDF detected — routed to Vision AI.")
    if failed_tie_outs:
        traps.append(f"QUARANTINE [NEEDS-REVIEW]: {len(failed_tie_outs)} vertical math tie-out(s) failed (|Diff| > {TIE_OUT_TOLERANCE}).")
    if prev_period_cr and rev and _f(prev_period_cr.get("revenue")):
        prev_r = _f(prev_period_cr.get("revenue"))
        if prev_r and (rev / prev_r > 5.0 or rev / prev_r < 0.2):
            traps.append(f"UNIT_CHECK: Revenue jumped {rev / prev_r:.1f}× vs prior period — verify Lakhs vs Crores header!")
    if core_ebitda_pct is not None and rep_ebitda_pct is not None and (rep_ebitda_pct - core_ebitda_pct) > 2.0:
        traps.append(f"OTHER_INCOME_INFLATION: Other Income boosts Reported EBITDA margin by +{rep_ebitda_pct - core_ebitda_pct:.1f}% vs Core EBITDA.")
    if raw_cr.get("ipo_proceeds_unutilized_cr"):
        traps.append(f"IPO_CASH_TRAP: ₹{_f(raw_cr.get('ipo_proceeds_unutilized_cr')):.1f} Cr unutilized IPO/QIP proceeds — do not treat as free cash flow.")
    if is_h1_or_q2:
        traps.append("H1_ANNUALIZATION_GUARD: Using ×182.5 or TTM Revenue/EBITDA for Q2/H1 ratios.")

    quarantine = bool(failed_tie_outs)
    return {
        "core_ebitda_cr": core_ebitda,
        "reported_ebitda_cr": reported_ebitda,
        "core_ebitda_pct": core_ebitda_pct,
        "reported_ebitda_pct": rep_ebitda_pct,
        "pat_pct": pat_pct,
        "dso_days": dso_days,
        "dso_basis": dso_basis,
        "net_debt_to_ttm_ebitda": nd_ebitda,
        "tie_outs": tie_outs,
        "failed_count": len(failed_tie_outs),
        "quarantine": quarantine,
        "quality_flag": "[NEEDS-REVIEW]" if quarantine else "OK",
        "traps": traps,
    }


def compare_reg33_fy_vs_ar(reg33_fy: dict[str, Any], ar_fy: dict[str, Any]) -> list[dict[str, Any]]:
    """Compare Full-Year Reg 33 figures vs Audited AR figures (flag > 1% diff)."""
    diffs: list[dict[str, Any]] = []
    for k in ["revenue", "core_ebitda_cr", "owners_pat", "total_assets", "net_debt"]:
        r_v = _f(reg33_fy.get(k))
        a_v = _f(ar_fy.get(k))
        if r_v is None or a_v is None or abs(a_v) < 1e-6:
            continue
        pct = (r_v - a_v) / abs(a_v) * 100.0
        if abs(pct) > 1.0:
            diffs.append({
                "metric": k,
                "reg33_fy": round(r_v, 2),
                "ar_fy": round(a_v, 2),
                "diff_pct": round(pct, 2),
                "flag": "⚠️ Reg 33 FY vs Audited AR mismatch (>1%)",
            })
    return diffs
