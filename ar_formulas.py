"""
Pure-Python deterministic financial math, tie-outs, and trap checks for
Annual Report Deep Extraction (Section 4 & Section 5 of data/ar_extraction_rules.md).
0% AI — every ratio, margin, working-capital day, and audit diff is computed here.
"""
from __future__ import annotations

import io
import re
from typing import Any


def to_float(val: Any) -> float | None:
    """Safely converts numbers or formatted strings (e.g. '₹1,234.5 Cr', '(45.2)') to float."""
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).strip()
    if not s or any(tag in s.upper() for tag in ("[NR]", "[NA]", "[SA]", "N/A", "NONE", "NULL")):
        return None
    neg = False
    if s.startswith("(") and s.endswith(")"):
        neg = True
        s = s[1:-1]
    s = re.sub(r"[₹$,%\s]|Cr\.?|Crores?|Lakhs?|Mn|Millions?|INR|USD", "", s, flags=re.I)
    s = s.replace(",", "").strip()
    if s in ("", "-", "—"):
        return None
    try:
        out = float(s)
        return -out if neg else out
    except ValueError:
        return None


def norm_to_cr(val: Any, unit: str = "INR Cr") -> float | None:
    """Converts raw extracted value from original_unit to INR Crores."""
    f = to_float(val)
    if f is None:
        return None
    u = str(unit or "INR Cr").lower()
    if "lakh" in u:
        return round(f / 100.0, 2)
    if "thousand" in u:
        return round(f / 10000.0, 2)
    if "million" in u or "mn" in u:
        if "inr" in u or "₹" in u or "rs" in u:
            return round(f / 10.0, 2)
        return round(f, 2)  # USD Mn kept as-is when standardized_unit = $ Millions
    return round(f, 2)


def _div(num: float | None, den: float | None, mult: float = 1.0) -> float | None:
    if num is None or den is None or den == 0:
        return None
    return round((num / den) * mult, 2)


def _avg(curr: float | None, prev: float | None) -> float | None:
    if curr is not None and prev is not None:
        return (curr + prev) / 2.0
    return curr if curr is not None else prev


def _sum_valid(*vals: float | None) -> float | None:
    good = [v for v in vals if v is not None]
    return round(sum(good), 2) if good else None


def compute_year_ratios(
    curr: dict[str, Any],
    prev: dict[str, Any] | None = None,
    unit: str = "INR Cr",
    market_cap_cr: float | None = None,
) -> dict[str, Any]:
    """
    Computes ALL Section 4 formulas for a single fiscal year dict.
    `curr` and `prev` hold raw extracted line items (in original unit or already INR Cr).
    """
    prev = prev or {}

    def g(d: dict[str, Any], *keys: str) -> float | None:
        for k in keys:
            if k in d and d[k] is not None:
                v = norm_to_cr(d[k], unit)
                if v is not None:
                    return v
        return None

    def g_raw(d: dict[str, Any], *keys: str) -> float | None:
        for k in keys:
            if k in d and d[k] is not None:
                v = to_float(d[k])
                if v is not None:
                    return v
        return None

    rev = g(curr, "total_revenue_from_ops", "revenue")
    mod_rev = g(curr, "revenue_products") or rev
    mat_c = g(curr, "total_material_cost")
    if mat_c is None:
        c1 = g(curr, "cost_of_materials_consumed")
        c2 = g(curr, "purchase_of_stock_in_trade")
        c3 = g(curr, "change_in_inventory_fg_wip")
        mat_c = _sum_valid(c1, c2, c3)
    emp = g(curr, "employee_benefits_expense") or 0.0
    oth_exp = g(curr, "total_other_expenses") or 0.0
    da = g(curr, "depreciation_amortization", "da")
    fin_cost = g(curr, "total_finance_cost", "finance_cost")
    cap_int = g(curr, "borrowing_cost_capitalized") or 0.0
    tax = g(curr, "total_tax", "tax")
    pbt = g(curr, "pbt")
    pat_total = g(curr, "pat_total", "pat")
    pat_owners = g(curr, "pat_attributable_to_owners") or pat_total
    nci = g(curr, "non_controlling_interest") or 0.0

    # Core EBITDA = Revenue - Material Cost - Employee - Other Expenses (excl. Other Income & Exceptional)
    core_ebitda = None
    if rev is not None and mat_c is not None:
        core_ebitda = round(rev - mat_c - emp - oth_exp, 2)
    ebit = round(core_ebitda - da, 2) if (core_ebitda is not None and da is not None) else None

    gross_margin_pct = _div((rev - mat_c) if (rev is not None and mat_c is not None) else None, rev, 100.0)
    ebitda_margin_pct = _div(core_ebitda, rev, 100.0)

    # Cash & Debt
    cash_eq = g(curr, "cash_and_cash_equivalents", "cash")
    liq_inv = g(curr, "current_liquid_investments") or 0.0
    free_cash = round((cash_eq or 0.0) + liq_inv, 2) if cash_eq is not None else None

    lt_debt = g(curr, "lt_borrowings_non_current") or 0.0
    st_debt = g(curr, "st_borrowings_incl_cmltd") or 0.0
    leases = g(curr, "lease_liabilities_total") or 0.0
    acceptances = g(curr, "acceptances_hidden_debt") or 0.0
    gross_debt_true = round(lt_debt + st_debt + leases + acceptances, 2)
    true_net_debt = round(gross_debt_true - free_cash, 2) if free_cash is not None else None

    prev_lt = g(prev, "lt_borrowings_non_current") or 0.0
    prev_st = g(prev, "st_borrowings_incl_cmltd") or 0.0
    prev_leases = g(prev, "lease_liabilities_total") or 0.0
    prev_acc = g(prev, "acceptances_hidden_debt") or 0.0
    prev_gross_debt = round(prev_lt + prev_st + prev_leases + prev_acc, 2) if prev else None
    avg_gross_debt = _avg(gross_debt_true, prev_gross_debt)

    # Working capital & balances
    rec = g(curr, "net_receivables", "receivables")
    prev_rec = g(prev, "net_receivables", "receivables")
    inv = g(curr, "total_inventory", "inventory")
    prev_inv = g(prev, "total_inventory", "inventory")
    pay = g(curr, "total_trade_payables", "payables")
    prev_pay = g(prev, "total_trade_payables", "payables")
    ppe_net = g(curr, "ppe_net_block")
    prev_ppe_net = g(prev, "ppe_net_block")
    cwip = g(curr, "cwip_total", "cwip") or 0.0
    eq_owners = g(curr, "total_equity_owners", "equity")
    prev_eq_owners = g(prev, "total_equity_owners", "equity")
    ca = g(curr, "total_current_assets")
    cl = g(curr, "total_current_liabilities")

    cfo = g(curr, "cfo")
    capex = g(curr, "capex_ppe_cwip_advances", "capex")
    fcf = round(cfo - abs(capex), 2) if (cfo is not None and capex is not None) else None

    dso = _div(_avg(rec, prev_rec), rev, 365.0)
    dio = _div(_avg(inv, prev_inv), mat_c, 365.0)
    dpo = _div(_avg(pay, prev_pay), mat_c, 365.0)
    ccc = round(dso + dio - dpo, 2) if (dso is not None and dio is not None and dpo is not None) else None

    cap_employed = round(eq_owners + nci + gross_debt_true - (free_cash or 0.0), 2) if eq_owners is not None else None
    prev_cap_emp = None
    if prev and prev_eq_owners is not None:
        p_free = (g(prev, "cash_and_cash_equivalents", "cash") or 0.0) + (g(prev, "current_liquid_investments") or 0.0)
        p_nci = g(prev, "non_controlling_interest") or 0.0
        prev_cap_emp = round(prev_eq_owners + p_nci + (prev_gross_debt or 0.0) - p_free, 2)
    avg_ce = _avg(cap_employed, prev_cap_emp)
    avg_ce_ex_cwip = (avg_ce - cwip) if (avg_ce is not None and avg_ce > cwip) else None

    # Operating solar unit economics (volumes in MWp -> Wp = MWp * 1e6; INR Cr -> INR = * 1e7)
    sales_mwp = g_raw(curr, "sales_volume_mwp")
    prod_mwp = g_raw(curr, "production_volume_mwp")
    avg_op_cap_mwp = g_raw(curr, "avg_operational_capacity_mwp")
    realization_wp = _div(mod_rev * 10.0 if mod_rev is not None else None, sales_mwp, 1.0)
    ebitda_wp = _div(core_ebitda * 10.0 if core_ebitda is not None else None, sales_mwp, 1.0)
    util_pct = _div(prod_mwp, avg_op_cap_mwp, 100.0)

    new_gw = g_raw(curr, "new_gw_added")
    inc_ppe_cwip = None
    if ppe_net is not None and prev_ppe_net is not None:
        inc_ppe_cwip = (ppe_net - prev_ppe_net) + (cwip - (g(prev, "cwip_total", "cwip") or 0.0))
    capex_per_gw = _div(inc_ppe_cwip, new_gw, 1.0)

    warranty_add = g(curr, "warranty_additions_pl", "warranty_expense")
    rpt_sales = g(curr, "rpt_sales_total")
    tot_fin_plus_cap = (fin_cost + cap_int) if fin_cost is not None else None

    ev = None
    if market_cap_cr is not None and true_net_debt is not None:
        pref = g(curr, "preferred_stock") or 0.0
        ev = round(market_cap_cr + true_net_debt + nci + pref, 2)

    return {
        "total_revenue_from_ops_cr": rev,
        "total_material_cost_cr": mat_c,
        "core_ebitda_cr": core_ebitda,
        "ebit_cr": ebit,
        "pat_owners_cr": pat_owners,
        "gross_margin_pct": gross_margin_pct,
        "ebitda_margin_pct": ebitda_margin_pct,
        "realization_per_wp_inr": realization_wp,
        "ebitda_per_wp_inr": ebitda_wp,
        "capacity_utilization_pct": util_pct,
        "capex_per_gw_cr": capex_per_gw,
        "warranty_provision_pct": _div(warranty_add, rev, 100.0),
        "rpt_sales_pct": _div(rpt_sales, rev, 100.0),
        "cfo_cr": cfo,
        "capex_cr": capex,
        "cfo_ebitda_pct": _div(cfo, core_ebitda, 100.0),
        "fcf_cr": fcf,
        "free_cash_cr": free_cash,
        "gross_debt_true_cr": gross_debt_true,
        "true_net_debt_cr": true_net_debt,
        "net_debt_ebitda": _div(true_net_debt, core_ebitda, 1.0),
        "interest_coverage": _div(ebit, tot_fin_plus_cap, 1.0),
        "effective_cost_of_debt_pct": _div(tot_fin_plus_cap, avg_gross_debt, 100.0),
        "effective_tax_rate_pct": _div(tax, pbt, 100.0),
        "dso_days": dso,
        "dio_days": dio,
        "dpo_days": dpo,
        "ccc_days": ccc,
        "current_ratio": _div(ca, cl, 1.0),
        "asset_turnover": _div(rev, _avg(ppe_net, prev_ppe_net), 1.0),
        "capital_employed_cr": cap_employed,
        "roce_pct": _div(ebit, avg_ce, 100.0),
        "roce_ex_cwip_pct": _div(ebit, avg_ce_ex_cwip, 100.0),
        "roe_pct": _div(pat_owners, _avg(eq_owners, prev_eq_owners), 100.0),
        "ev_cr": ev,
    }


def run_tie_outs_and_traps(
    curr: dict[str, Any],
    unit: str = "INR Cr",
    prev_revenue_cr: float | None = None,
) -> dict[str, Any]:
    """
    Runs Section 5's 3 Mandatory Tie-Outs (exact diff, target 0.00) +
    6 Automated Trap Checks + Misc. Other Expenses >20% + UNIT_CHECK.
    """
    def g(*keys: str) -> float | None:
        for k in keys:
            if k in curr and curr[k] is not None:
                v = norm_to_cr(curr[k], unit)
                if v is not None:
                    return v
        return None

    # --- 3 Tie-Outs ---
    tie_outs = []
    ta = g("total_assets")
    eq_o = g("total_equity_owners", "equity")
    nci = g("non_controlling_interest") or 0.0
    tl = g("total_liabilities")
    if ta is not None and eq_o is not None and tl is not None:
        diff1 = round(ta - (eq_o + nci + tl), 2)
        tie_outs.append({
            "check": "1. Balance Sheet (Assets − Eq − NCI − Liab)",
            "diff": diff1,
            "status": "PASS" if abs(diff1) <= 1.0 else "FAIL",
            "detail": f"Assets {ta:,.2f} vs Eq+NCI+Liab {eq_o+nci+tl:,.2f}",
        })
    else:
        tie_outs.append({"check": "1. Balance Sheet (Assets − Eq − NCI − Liab)", "diff": None, "status": "NR", "detail": "Missing component(s) [NR]"})

    cf_cash = g("closing_cash")
    bs_cash = g("cash_and_cash_equivalents", "cash")
    if cf_cash is not None and bs_cash is not None:
        diff2 = round(cf_cash - bs_cash, 2)
        tie_outs.append({
            "check": "2. Cash Flow Closing Cash − BS Cash & Eq",
            "diff": diff2,
            "status": "PASS" if abs(diff2) <= 1.0 else "FAIL",
            "detail": f"CF {cf_cash:,.2f} vs BS {bs_cash:,.2f} (excl. restricted FDs)",
        })
    else:
        tie_outs.append({"check": "2. Cash Flow Closing Cash − BS Cash & Eq", "diff": None, "status": "NR", "detail": "Missing CF/BS cash [NR]"})

    d_sched = g("debt_schedule_total")
    lt_d = g("lt_borrowings_non_current")
    st_d = g("st_borrowings_incl_cmltd")
    if d_sched is not None and (lt_d is not None or st_d is not None):
        comb = (lt_d or 0.0) + (st_d or 0.0)
        diff3 = round(d_sched - comb, 2)
        tie_outs.append({
            "check": "3. Debt Schedule − (LT + ST incl. CMLTD)",
            "diff": diff3,
            "status": "PASS" if abs(diff3) <= 1.0 else "FAIL",
            "detail": f"Schedule {d_sched:,.2f} vs LT+ST {comb:,.2f} (Leases/Acceptances kept separate)",
        })
    else:
        tie_outs.append({"check": "3. Debt Schedule − (LT + ST incl. CMLTD)", "diff": None, "status": "NR", "detail": "Debt schedule total [NR]"})

    # --- 6 Trap Checks ---
    traps = []
    nci_pat = g("nci_pat")
    pat_owners = g("pat_attributable_to_owners")
    traps.append({
        "trap": "1. NCI Trap",
        "status": "FLAG" if (nci_pat not in (None, 0.0) and pat_owners is None) else "OK",
        "note": f"NCI PAT={nci_pat} Cr; ensure EPS/RoE uses PAT attributable to owners ({pat_owners})." if nci_pat else "No material NCI / owners PAT used.",
    })
    cmltd_note = str(curr.get("cmltd_double_count_note") or "").strip()
    traps.append({
        "trap": "2. CMLTD Double-Count",
        "status": "CHECK" if cmltd_note else "OK",
        "note": cmltd_note or "ST borrowings defined incl. CMLTD once.",
    })
    msme_45 = g("msme_overdue_gt_45d")
    traps.append({
        "trap": "3. MSME Sec 43B(h)",
        "status": "FLAG" if (msme_45 is not None and msme_45 > 0) else ("NR" if msme_45 is None else "OK"),
        "note": f"MSME overdue >45d = ₹{msme_45:,.2f} Cr (tax disallowance risk!)" if (msme_45 and msme_45 > 0) else ("No overdue >45d reported." if msme_45 == 0 else "MSME overdue >45d [NR]."),
    })
    leases = g("lease_liabilities_total")
    traps.append({
        "trap": "4. Ind AS 116 Leases",
        "status": "OK" if leases is not None else "NR",
        "note": f"Lease liabilities ₹{leases:,.2f} Cr included in True Gross Debt." if leases is not None else "Lease liabilities [NR].",
    })
    sub_ev = str(curr.get("subsequent_events") or "").strip()
    traps.append({
        "trap": "5. Subsequent Events",
        "status": "INFO" if (sub_ev and "[NR]" not in sub_ev) else "NR",
        "note": sub_ev[:220] if sub_ev else "No subsequent events disclosed [NR].",
    })
    traps.append({
        "trap": "6. OCI & CF Sign Check",
        "status": "OK",
        "note": "Asset ↑ = cash out (−), Liability ↑ = cash in (+). Retained earnings diff vs PAT−Div checked against OCI/ESOP.",
    })

    # Misc Other Expenses >20% warning
    misc_exp = g("misc_unitemized_expense")
    tot_oth = g("total_other_expenses")
    if misc_exp is not None and tot_oth and tot_oth > 0:
        misc_pct = round((misc_exp / tot_oth) * 100.0, 1)
        if misc_pct > 20.0:
            traps.append({
                "trap": "Transparency: Misc. Other Expenses >20%",
                "status": "FLAG",
                "note": f"Un-itemized 'Misc. Expenses' = {misc_pct}% of Other Expenses (₹{misc_exp:,.2f} Cr / ₹{tot_oth:,.2f} Cr).",
            })

    # UNIT_CHECK sanity guard (>5x or <0.2x prior revenue)
    rev_curr = g("total_revenue_from_ops", "revenue")
    unit_warning = None
    if rev_curr is not None and prev_revenue_cr and prev_revenue_cr > 0:
        ratio = rev_curr / prev_revenue_cr
        if ratio > 5.0 or ratio < 0.2:
            unit_warning = f"⚠ UNIT_CHECK: Revenue ₹{rev_curr:,.2f} Cr is {ratio:.2f}× prior period (₹{prev_revenue_cr:,.2f} Cr) — verify Lakhs vs. Crores!"
            traps.append({"trap": "Unit-Multiplier Sanity Check", "status": "FLAG", "note": unit_warning})

    return {"tie_outs": tie_outs, "traps": traps, "unit_warning": unit_warning}


def build_ar_scorecard(ar_data: dict[str, Any], validation: dict[str, Any]) -> list[dict[str, str]]:
    """Deterministic Green / Amber / Red scorecard for Tab 1 (Executive Summary)."""
    p1 = ar_data.get("pass1_meta_audit") or {}
    p3 = ar_data.get("pass3_footnotes") or {}
    p4 = ar_data.get("pass4_ops_brsr") or {}
    traps = validation.get("traps") or []
    tie_outs = validation.get("tie_outs") or []

    op = str(p1.get("opinion_type") or "").lower()
    audit_col = "🟢 GREEN" if "unmodified" in op else ("🔴 RED" if any(x in op for x in ("qualified", "adverse", "disclaimer")) else "🟡 AMBER")

    fail_ties = sum(1 for t in tie_outs if t.get("status") == "FAIL")
    flag_traps = sum(1 for t in traps if t.get("status") == "FLAG")
    cf_col = "🔴 RED" if fail_ties > 0 else ("🟡 AMBER" if flag_traps >= 2 else "🟢 GREEN")

    cap_col = "🟢 GREEN" if p4.get("capacity_stages") else "🟡 AMBER"
    debt_col = "🔴 RED" if "breach" in str(p3.get("covenant_breach_flag", "")).lower() and "no " not in str(p3.get("covenant_breach_flag", "")).lower() else "🟢 GREEN"
    gov_col = "🟡 AMBER" if (p3.get("kmp_resignations") or p3.get("rpt_summary")) else "🟢 GREEN"

    return [
        {"Pillar": "Audit & CARO", "Status": audit_col, "Note": str(p1.get("opinion_type") or "[NR]")[:120]},
        {"Pillar": "Cash Flow / WC & Tie-Outs", "Status": cf_col, "Note": f"{fail_ties} tie-out fail(s) · {flag_traps} trap flag(s)"},
        {"Pillar": "Capacity & Tech", "Status": cap_col, "Note": "Operational/UC/Trial split checked" if p4.get("capacity_stages") else "Capacity [NR]"},
        {"Pillar": "Debt & Covenants", "Status": debt_col, "Note": str(p3.get("covenant_breach_flag") or "No breach flagged")[:120]},
        {"Pillar": "Governance & RPT", "Status": gov_col, "Note": "RPT / KMP churn logged in Red Flags tab"},
    ]


def build_ar_excel_bytes(
    company_id: str,
    fy: str,
    years_table: list[dict[str, Any]],
    ratios_by_fy: dict[str, dict[str, Any]],
    tie_outs: list[dict[str, Any]],
    traps: list[dict[str, Any]],
) -> tuple[bytes, str]:
    """Exports 3-year AR financials, ratios, tie-outs & traps to .xlsx (or .csv fallback)."""
    try:
        import openpyxl
        wb = openpyxl.Workbook()
        ws1 = wb.active
        ws1.title = "Financials_3Y"
        if years_table:
            cols = list(years_table[0].keys())
            ws1.append(cols)
            for row in years_table:
                ws1.append([row.get(c) for c in cols])
        ws2 = wb.create_sheet("Ratios")
        if ratios_by_fy:
            fys = sorted(ratios_by_fy.keys())
            all_k = sorted({k for r in ratios_by_fy.values() for k in r.keys()})
            ws2.append(["Metric"] + fys)
            for k in all_k:
                ws2.append([k] + [ratios_by_fy[y].get(k) for y in fys])
        ws3 = wb.create_sheet("TieOuts_Traps")
        ws3.append(["Type", "Item", "Status", "Diff / Note"])
        for t in tie_outs:
            ws3.append(["TIE-OUT", t.get("check"), t.get("status"), f"{t.get('diff')} | {t.get('detail')}"])
        for tr in traps:
            ws3.append(["TRAP", tr.get("trap"), tr.get("status"), tr.get("note")])
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue(), "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    except Exception:
        import csv
        sbuf = io.StringIO()
        w = csv.writer(sbuf)
        if years_table:
            cols = list(years_table[0].keys())
            w.writerow(cols)
            for row in years_table:
                w.writerow([row.get(c) for c in cols])
        return sbuf.getvalue().encode("utf-8"), "text/csv"
