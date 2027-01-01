"""
4-Pass Institutional Annual Report Deep Extractor (v1.9).
Loads the user's VERBATIM specification from data/ar_extraction_rules.md on every run.
Saves each pass atomically to SQLite (annual_report_deep) so rate limits never lose progress.
All financial math, ratios, tie-outs, and trap checks run in pure Python via ar_formulas.py.
"""
from __future__ import annotations

import io
import json
import os
import re
import time
from typing import Any, Callable

from ar_formulas import (
    build_ar_scorecard,
    compute_year_ratios,
    run_tie_outs_and_traps,
)
from memory_store import get_ar_deep, get_doc_full_text_pages, save_ar_deep_pass

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
RULES_FILE = os.path.join(BASE_DIR, "data", "ar_extraction_rules.md")


def load_ar_rules_text() -> str:
    """Loads verbatim user Annual Report extraction rules from data/ar_extraction_rules.md."""
    try:
        with open(RULES_FILE, "r", encoding="utf-8") as f:
            return f.read()
    except Exception:
        return ""


def _extract_pages_from_pdf(pdf_bytes: bytes) -> list[tuple[int, str]]:
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(pdf_bytes))
    out: list[tuple[int, str]] = []
    for i, page in enumerate(reader.pages, 1):
        try:
            txt = page.extract_text() or ""
        except Exception:
            txt = ""
        out.append((i, txt))
    return out


def _route_pages(pages: list[tuple[int, str]], keywords: list[str], max_pages: int = 32, include_head: int = 3) -> str:
    """Selects the highest-scoring keyword-matched pages (always preserving PDF page numbers)."""
    if not pages:
        return ""
    kws = [k.lower() for k in keywords]
    scored: list[tuple[int, int, str]] = []
    for pno, txt in pages:
        tl = txt.lower()
        score = sum(tl.count(k) for k in kws)
        if pno <= include_head:
            score += 50
        if score > 0:
            scored.append((score, pno, txt))
    if not scored:
        chosen = pages[:max_pages]
    else:
        top = sorted(scored, key=lambda x: (-x[0], x[1]))[:max_pages]
        chosen = [(pno, txt) for _, pno, txt in sorted(top, key=lambda x: x[1])]
    parts = [f"--- PDF p.{pno} ---\n{txt[:4500]}" for pno, txt in chosen]
    return "\n\n".join(parts)


def _strip_and_parse_json(raw_text: str) -> dict[str, Any]:
    s = (raw_text or "").strip()
    if s.startswith("```"):
        s = re.sub(r"^```[a-zA-Z]*\s*", "", s)
        s = re.sub(r"\s*```$", "", s)
    try:
        obj = json.loads(s)
        return obj if isinstance(obj, dict) else {"data": obj}
    except Exception:
        m = re.search(r"\{.*\}", s, re.S)
        if m:
            try:
                obj = json.loads(m.group(0))
                return obj if isinstance(obj, dict) else {"data": obj}
            except Exception:
                pass
    return {"raw_text": s[:4000], "_parse_warning": True}


def _call_gemini_json(
    api_key: str,
    model_name: str,
    prompt: str,
    pdf_bytes: bytes | None = None,
    retries: int = 2,
) -> dict[str, Any]:
    from google import genai
    from google.genai import types

    client = genai.Client(api_key=api_key)
    contents: list[Any] = []
    if pdf_bytes:
        contents.append(types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"))
    contents.append(prompt)

    last_err: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = client.models.generate_content(
                model=model_name,
                contents=contents,
                config=types.GenerateContentConfig(temperature=0.0),
            )
            return _strip_and_parse_json(getattr(resp, "text", "") or "")
        except Exception as exc:
            last_err = exc
            if "429" in str(exc) and attempt < retries:
                time.sleep(8 * (attempt + 1))
                continue
            break
    raise RuntimeError(f"Gemini AR pass failed: {last_err}")


def run_ar_4pass_extraction(
    api_key: str,
    doc_id: str,
    company_id: str,
    fy: str,
    pdf_bytes: bytes | None = None,
    model_name: str = "gemini-3.5-flash-lite",
    force_rerun: bool = False,
    progress_cb: Callable[[float, str], None] | None = None,
) -> dict[str, Any]:
    """
    Runs 4 sequential extraction passes + Pass 5 Management Questions using verbatim
    data/ar_extraction_rules.md. Resume-safe: skips already-saved passes unless force_rerun=True.
    """
    rules_text = load_ar_rules_text()
    existing = None if force_rerun else get_ar_deep(company_id, fy)

    pages: list[tuple[int, str]] = []
    if pdf_bytes:
        pages = _extract_pages_from_pdf(pdf_bytes)
    if not pages:
        saved_pages = get_doc_full_text_pages(doc_id)
        if saved_pages:
            pages = [(int(p.get("page_num", i + 1)), str(p.get("text", ""))) for i, p in enumerate(saved_pages)]

    low_text_pages = sum(1 for _, t in pages if len(t.strip()) < 80) if pages else 999
    use_vision = bool(pdf_bytes) and (not pages or low_text_pages > max(3, int(len(pages) * 0.25)))

    def _emit(frac: float, msg: str) -> None:
        if progress_cb:
            progress_cb(frac, msg)

    system_guard = (
        "STRICTLY follow these verbatim Annual Report Extraction Rules:\n"
        f"{rules_text}\n\n"
        "Output ONLY valid JSON (no markdown fences, no commentary). "
        "Every number, table, and red flag MUST include provenance (Note #, PDF p. #). "
        "Use exact standard tags: [NR], [SA], [EST], [EXT], [NA], [RESTATED]. "
        "NEVER fabricate or compute ratios — extract RAW line items only."
    )

    # --- PASS 1: Metadata + Audit/CARO + Governance/Subsequent Events ---
    p1 = (existing or {}).get("pass1_meta_audit") or {}
    if force_rerun or not p1:
        _emit(0.15, f"Pass 1/4: Metadata, Auditor/CARO & Subsequent Events ({company_id} {fy})...")
        txt1 = _route_pages(pages, ["independent auditor", "key audit matters", "emphasis of matter", "caro", "annexure a", "subsequent event", "events after the reporting", "cin", "restated", "tax", "115bab"], max_pages=28)
        prompt1 = f"""{system_guard}

Execute PASS 1 (Step 0 Metadata + Tier 1.1 Independent Auditor & CARO + Subsequent Events + Additive tax_regime_note / reclassification_note) for {company_id} {fy}.
Return JSON with keys:
{{
  "company_name": "", "nse_ticker": "", "bse_code": "", "cin": "",
  "fiscal_year": "{fy}", "period_start": "", "period_end": "",
  "reporting_basis": "Consolidated or [SA] reason", "original_unit": "", "standardized_unit": "INR Cr",
  "sub_sector_tag": "", "face_value_per_share": "", "basic_shares_count": "", "diluted_shares_count": "",
  "prior_year_restatement_flag": "", "subsequent_events": "",
  "tax_regime_note": "", "reclassification_note": "",
  "opinion_type": "", "auditor_firm_name": "", "auditor_tenure_or_resignation": "",
  "emphasis_of_matter_text": "", "key_audit_matters": [],
  "caro": {{
    "clause_i_ppe_inventory_records": "",
    "clause_iii_related_party_loans_guarantees": "",
    "clause_vii_statutory_dues_delay_gt_6m": "",
    "clause_ix_loan_defaults_or_short_term_misuse": "",
    "clause_xi_fraud_reported": ""
  }},
  "provenance": ""
}}

EXCERPTS:
{txt1}"""
        p1 = _call_gemini_json(api_key, model_name, prompt1, pdf_bytes=pdf_bytes if use_vision else None)
        save_ar_deep_pass(doc_id, company_id, fy, 1, p1, status="PASS1_DONE")
        time.sleep(2.0)

    # --- PASS 2: 3-Year Face P&L, Balance Sheet & Cash Flow Statement ---
    p2 = (existing or {}).get("pass2_financials") or {}
    if force_rerun or not p2:
        _emit(0.40, f"Pass 2/4: Consolidated 3-Year P&L, Balance Sheet & Cash Flow ({company_id} {fy})...")
        txt2 = _route_pages(pages, ["consolidated balance sheet", "consolidated statement of profit", "statement of cash flows", "revenue from operations", "cost of materials consumed", "total assets", "operating activities"], max_pages=30, include_head=2)
        prompt2 = f"""{system_guard}

Execute PASS 2 (Tier 1.3 Cash Flow + Tier 2.1 P&L + Tier 2.2 BS Face — Consolidated preferred, up to 3 fiscal years if present) for {company_id} {fy}.
Return JSON with keys:
{{
  "reporting_basis": "Consolidated or [SA]",
  "original_unit": "EXACT table unit e.g. INR Lakhs, INR Crores, $ Millions",
  "years": {{
    "{fy}": {{
      "revenue_products": null, "revenue_services": null, "revenue_power": null, "revenue_scrap_other": null,
      "revenue_pli_export_incentives": null, "total_revenue_from_ops": null,
      "other_income_recurring": null, "other_income_oneoff": null, "total_other_income": null,
      "cost_of_materials_consumed": null, "purchase_of_stock_in_trade": null, "change_in_inventory_fg_wip": null,
      "total_material_cost": null, "employee_benefits_expense": null, "total_other_expenses": null,
      "reported_ebitda_if_stated": null, "depreciation_amortization": null, "total_finance_cost": null,
      "borrowing_cost_capitalized": null, "exceptional_items": null, "pbt": null,
      "current_tax": null, "deferred_tax": null, "total_tax": null,
      "pat_total": null, "pat_attributable_to_owners": null, "nci_pat": null, "oci_total": null,
      "basic_eps": null, "diluted_eps": null,
      "ppe_gross_block": null, "accumulated_depreciation": null, "ppe_net_block": null,
      "rou_assets_ind_as_116": null, "intangible_assets_goodwill": null, "deferred_tax_assets_net": null,
      "cwip_total": null, "total_inventory": null, "net_receivables": null,
      "cash_and_cash_equivalents": null, "current_liquid_investments": null, "restricted_margin_money_fds": null,
      "total_current_assets": null, "total_assets": null,
      "equity_share_capital": null, "other_equity": null, "total_equity_owners": null, "non_controlling_interest": null,
      "lt_borrowings_non_current": null, "st_borrowings_incl_cmltd": null, "lease_liabilities_total": null,
      "acceptances_hidden_debt": null, "debt_schedule_total": null,
      "total_trade_payables": null, "total_current_liabilities": null, "total_liabilities": null,
      "cfo": null, "capex_ppe_cwip_advances": null, "cfi": null, "interest_paid": null,
      "debt_proceeds": null, "debt_repayments": null, "lease_payments": null,
      "equity_issued_ipo_qip_warrants": null, "dividends_paid": null, "cff": null,
      "net_change_in_cash": null, "opening_cash": null, "closing_cash": null,
      "provenance": ""
    }}
  }},
  "notes": "Include prior-year comparative columns inside 'years' keyed by FY e.g. FY25, FY24 if shown in the PDF."
}}

EXCERPTS:
{txt2}"""
        p2 = _call_gemini_json(api_key, model_name, prompt2, pdf_bytes=pdf_bytes if use_vision else None)
        save_ar_deep_pass(doc_id, company_id, fy, 2, p2, status="PASS2_DONE")
        time.sleep(2.0)

    # --- PASS 3: Footnotes (PPE/CWIP, WC/MSME, Debt, RPT, Warranty, Contingent, AOC-1, FX, PLI) ---
    p3 = (existing or {}).get("pass3_footnotes") or {}
    if force_rerun or not p3:
        _emit(0.65, f"Pass 3/4: Footnotes — CWIP, WC/MSME, RPT, Warranty, AOC-1 & PLI ({company_id} {fy})...")
        txt3 = _route_pages(pages, ["cwip", "ageing", "related party", "ind as 24", "warranty", "contingent liabilities", "msme", "micro and small", "acceptances", "buyer's credit", "aoc-1", "foreign currency", "unhedged", "pli", "government grant", "covenant", "other expenses", "finance costs", "key managerial", "resignation", "pledged", "major customer"], max_pages=38)
        prompt3 = f"""{system_guard}

Execute PASS 3 (Tier 1.4 Contingent/Warranty + Tier 1.5 RPT + Tier 2.1 Other Exp/Fin Cost Footnotes + Tier 2.2 CWIP Aging + Tier 2.3 WC/MSME/Acceptances/Contract Liab + Tier 2.4 Debt/Covenants + Tier 2.5 PLI/Grants + Tier 3.1 AOC-1/Segments + Tier 3.2 Shareholding/Pledge + Tier 3.3 KMP Churn/Pay + Tier 3.4 Concentration/FX) for {company_id} {fy}.
Return JSON with keys:
{{
  "other_expenses_split": {{"power_and_fuel": null, "freight_and_logistics": null, "warranty_expense": null, "repairs_maintenance": null, "legal_professional": null, "bad_debts_ecl": null, "net_fx_loss": null, "csr_expense": null, "misc_unitemized_expense": null, "total_other_expenses": null}},
  "finance_costs_split": {{"interest_term_wc_loans": null, "interest_lease_liabilities": null, "lc_bg_bank_charges": null, "borrowing_cost_capitalized": null, "total_finance_cost": null}},
  "cwip_aging": {{"lt_1y": null, "1_2y": null, "2_3y": null, "gt_3y": null, "overdue_or_overbudget_projects": []}},
  "inventory_split": {{"raw_materials": null, "wip": null, "finished_goods": null, "goods_in_transit": null, "stores_spares": null, "nrv_write_down": null}},
  "receivables_aging": {{"gross": null, "ecl": null, "net": null, "lt_6m": null, "6m_1y": null, "1_2y": null, "2_3y": null, "gt_3y": null}},
  "msme_total": null, "msme_overdue_gt_45d": null, "acceptances_buyers_credit": null, "customer_advances": null,
  "other_current_assets": {{"unbilled_revenue": null, "advances_to_suppliers": null, "gst_input_credit": null, "pli_subsidy_receivable": null}},
  "debt_maturity": {{"lt_1y": null, "1_3y": null, "gt_3y": null}}, "covenant_breach_flag": "", "assets_pledged_as_security": "",
  "contingent_liabilities": {{"tax_gst_customs_claims": "", "commercial_legal_claims": "", "corporate_bank_guarantees_given": "", "capital_commitments_unexecuted": "", "tariff_ad_cvd_disputes": ""}},
  "warranty_roll_forward": {{"opening": null, "additions_pl": null, "utilized": null, "reversals": null, "closing": null, "policy_years": ""}},
  "rpt_summary": {{"rpt_sales_total": null, "rpt_purchases_total": null, "rpt_leases_services": null, "rpt_loans_advances_given": null, "rpt_guarantees_given": null, "rpt_closing_receivables": null, "rpt_closing_payables": null, "top_rpt_entities": []}},
  "pli_grants": {{"pli_booked_in_pl": null, "pli_cash_received": null, "deferred_grant_balance": null, "grant_accounting_method": "", "almm_alcm_approved_gw": "", "almm_pending_gw": ""}},
  "segments_and_geo": [], "aoc1_subsidiaries": [],
  "shareholding_pledge": {{"promoter_pct": "", "promoter_yoy_delta": "", "promoter_pledge_pct": "", "fii_pct": "", "dii_pct": "", "public_pct": "", "pending_dilution": ""}},
  "kmp_resignations": [], "pay_comparison": {{"md_promoter_pay_growth_pct": "", "median_employee_pay_growth_pct": "", "pat_growth_pct": ""}},
  "concentration_fx": {{"customers_gt_10pct": "", "china_se_asia_import_pct": "", "unhedged_usd_cny": "", "inr_sensitivity_1_5pct": ""}},
  "provenance": ""
}}

EXCERPTS:
{txt3}"""
        p3 = _call_gemini_json(api_key, model_name, prompt3, pdf_bytes=pdf_bytes if use_vision else None)
        save_ar_deep_pass(doc_id, company_id, fy, 3, p3, status="PASS3_DONE")
        time.sleep(2.0)

    # --- PASS 4: Ops / Capacity / Order Book + Tech / R&D + BRSR + Sub-Sector Add-Ons ---
    p4 = (existing or {}).get("pass4_ops_brsr") or {}
    if force_rerun or not p4:
        _emit(0.85, f"Pass 4/4: Capacity, Tech Mix, Order Book, BRSR & Synthesis ({company_id} {fy})...")
        txt4 = _route_pages(pages, ["gw", "mwp", "nameplate", "installed capacity", "topcon", "mono-perc", "hjt", "dcr", "order book", "efficiency", "bifacial", "brsr", "water intensity", "energy intensity", "ltifr", "attrition", "uflpa", "traceability", "cuf", "plf", "ppa", "retention money", "liquidated damages", "chairman", "5 year", "five year"], max_pages=34)
        prompt4 = f"""{system_guard}

Execute PASS 4 (Tier 1.2 Capacity/Tech/Market Mix/Order Book + Tier 3.5 Tech/R&D + Tier 3.6 Targeted BRSR + Tier 4 Skim + Sub-Sector Add-ons) for {company_id} {fy}.
Return JSON with keys:
{{
  "executive_takeaways": [],
  "capacity_stages": [
    {{"stage": "module|cell|wafer|ingot", "operational_gw": null, "trial_or_commissioned_gw": null, "under_construction_gw": null, "fy_minus_1_gw": null, "target_guidance_gw": null, "provenance": ""}}
  ],
  "production_volume_mwp": null, "sales_volume_mwp": null, "avg_operational_capacity_mwp": null, "new_gw_added": null,
  "tech_mix_pct": {{"mono_perc": "", "topcon": "", "hjt": "", "back_contact": "", "other": ""}},
  "market_mix_pct": {{"domestic_dcr": "", "domestic_non_dcr": "", "exports_us_eu_row": "", "captive_group_ipp": ""}},
  "order_book": {{"value_cr": "", "gw": "", "mix": "", "execution_timeline_months": "", "pricing_clause": ""}},
  "tech_rd": {{"rd_capex": "", "rd_opex": "", "cell_efficiency_pct": "", "bifaciality": "", "wattage_class": "", "yield_scrap_rate": ""}},
  "brsr": {{"applicable": "", "water_intensity": "", "energy_intensity": "", "attrition_pct": "", "ltifr": "", "uflpa_traceability": ""}},
  "tier4_skim": {{"five_year_summary_note": "", "timeline_slips": "", "csr_trust_note": "", "agm_special_business": ""}},
  "sub_sector_addons": {{"epc_addons": "", "ipp_addons": ""}},
  "critical_nr_gaps": [],
  "provenance": ""
}}

EXCERPTS:
{txt4}"""
        p4 = _call_gemini_json(api_key, model_name, prompt4, pdf_bytes=pdf_bytes if use_vision else None)
        save_ar_deep_pass(doc_id, company_id, fy, 4, p4, status="PASS4_DONE")

    # --- Compute deterministic Python ratios, tie-outs, traps & scorecard ---
    unit = str(p2.get("original_unit") or p1.get("original_unit") or "INR Cr")
    years_dict = p2.get("years") if isinstance(p2.get("years"), dict) else {}
    fy_sorted = sorted(years_dict.keys())
    ratios_by_fy: dict[str, dict[str, Any]] = {}
    prev_yr_data: dict[str, Any] | None = None
    prev_rev_cr: float | None = None
    for yk in fy_sorted:
        yd = dict(years_dict.get(yk) or {})
        if yk == fy_sorted[-1]:
            # Merge footnote fields needed for Python tie-outs/traps into latest year
            yd["msme_overdue_gt_45d"] = p3.get("msme_overdue_gt_45d")
            yd["misc_unitemized_expense"] = (p3.get("other_expenses_split") or {}).get("misc_unitemized_expense")
            yd["warranty_additions_pl"] = (p3.get("warranty_roll_forward") or {}).get("additions_pl")
            yd["rpt_sales_total"] = (p3.get("rpt_summary") or {}).get("rpt_sales_total")
            yd["subsequent_events"] = p1.get("subsequent_events")
            yd["sales_volume_mwp"] = p4.get("sales_volume_mwp")
            yd["production_volume_mwp"] = p4.get("production_volume_mwp")
            yd["avg_operational_capacity_mwp"] = p4.get("avg_operational_capacity_mwp")
            yd["new_gw_added"] = p4.get("new_gw_added")
        rat = compute_year_ratios(yd, prev_yr_data, unit=unit)
        ratios_by_fy[yk] = rat
        prev_yr_data = yd
        if rat.get("total_revenue_from_ops_cr") is not None:
            prev_rev_cr = rat["total_revenue_from_ops_cr"]

    latest_key = fy_sorted[-1] if fy_sorted else fy
    latest_yd = dict(years_dict.get(latest_key) or {})
    latest_yd["msme_overdue_gt_45d"] = p3.get("msme_overdue_gt_45d")
    latest_yd["misc_unitemized_expense"] = (p3.get("other_expenses_split") or {}).get("misc_unitemized_expense")
    latest_yd["subsequent_events"] = p1.get("subsequent_events")
    prior_rev_for_check = ratios_by_fy[fy_sorted[-2]].get("total_revenue_from_ops_cr") if len(fy_sorted) >= 2 else None
    validation = run_tie_outs_and_traps(latest_yd, unit=unit, prev_revenue_cr=prior_rev_for_check)

    # --- PASS 5: Generate 5–7 Sharp Management Questions from [NR] Gaps & Red Flags ---
    questions = (existing or {}).get("questions") or []
    if force_rerun or not questions:
        _emit(0.95, f"Generating Management Questions from [NR] gaps & red flags ({company_id} {fy})...")
        q_prompt = f"""You are a senior buy-side solar equity analyst. Based strictly on these extracted [NR] gaps, tie-out checks, trap flags, and red flags for {company_id} {fy}, write 5 to 7 sharp, specific earnings-call questions for management.
Return ONLY valid JSON: {{"questions": ["Q1...", "Q2...", ...]}}

CRITICAL [NR] GAPS: {json.dumps(p4.get("critical_nr_gaps", []))}
TIE-OUTS: {json.dumps(validation["tie_outs"])}
TRAPS: {json.dumps([t for t in validation["traps"] if t.get("status") in ("FLAG", "NR", "CHECK")])}
CWIP OVERDUE: {json.dumps((p3.get("cwip_aging") or {}).get("overdue_or_overbudget_projects", []))}
CONTINGENT: {json.dumps(p3.get("contingent_liabilities", {}))}
RPT: {json.dumps(p3.get("rpt_summary", {}))}
SUBSEQUENT EVENTS: {p1.get("subsequent_events", "")}"""
        q_obj = _call_gemini_json(api_key, model_name, q_prompt)
        questions = q_obj.get("questions") if isinstance(q_obj.get("questions"), list) else []
        save_ar_deep_pass(doc_id, company_id, fy, 5, questions, status="COMPLETE")

    _emit(1.0, f"Done! 4-Pass AR Deep Extraction complete for {company_id} {fy}.")
    return {
        "doc_id": doc_id,
        "company_id": company_id,
        "fy": fy,
        "status": "COMPLETE",
        "pass1_meta_audit": p1,
        "pass2_financials": p2,
        "pass3_footnotes": p3,
        "pass4_ops_brsr": p4,
        "questions": questions,
        "ratios_by_fy": ratios_by_fy,
        "validation": validation,
        "scorecard": build_ar_scorecard(
            {"pass1_meta_audit": p1, "pass3_footnotes": p3, "pass4_ops_brsr": p4},
            validation,
        ),
    }
