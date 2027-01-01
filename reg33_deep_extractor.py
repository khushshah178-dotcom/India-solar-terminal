"""
reg33_deep_extractor.py — 3-Pass Reg 33 Quarterly Results Extractor (Native PDF Vision)

Loads verbatim data/reg33_extraction_rules.md, extracts raw line items via Gemini PDF Vision,
runs pure-Python 6 tie-outs + 6 trap checks + H1/TTM annualization guard via reg33_formulas.py,
and quarantines any failing filing as [NEEDS-REVIEW].
"""
from __future__ import annotations

import json
import os
import re
from typing import Any

from pypdf import PdfReader

from memory_store import save_reg33_deep, set_document_quality_flag
from reg33_formulas import compute_reg33_ratios_and_traps, normalize_to_cr

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
RULES_PATH = os.path.join(DATA_DIR, "reg33_extraction_rules.md")


def load_reg33_rules() -> str:
    if os.path.exists(RULES_PATH):
        with open(RULES_PATH, "r", encoding="utf-8") as f:
            return f.read()
    return ""


def _extract_json(text: str) -> dict[str, Any]:
    if not text:
        return {}
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", text, re.S)
    blob = m.group(1) if m else text
    start = blob.find("{")
    end = blob.rfind("}")
    if start != -1 and end != -1 and end > start:
        try:
            return json.loads(blob[start : end + 1])
        except json.JSONDecodeError:
            pass
    return {}


def estimate_pdf_text_density(pdf_bytes: bytes) -> tuple[int, float]:
    """Return (page_count, avg_chars_per_page) to detect scanned Reg 33 PDFs."""
    import io

    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        n = len(reader.pages)
        if n == 0:
            return 0, 0.0
        total_chars = sum(len((p.extract_text() or "").strip()) for p in reader.pages[: min(n, 15)])
        return n, total_chars / min(n, 15)
    except Exception:
        return 0, 0.0


def run_reg33_deep_extraction(
    api_key: str,
    doc_id: str,
    company_id: str,
    period: str,
    pdf_bytes: bytes,
    model_name: str = "gemini-3.5-flash-lite",
    prev_period_cr: dict[str, Any] | None = None,
    ttm_revenue_cr: float | None = None,
    ttm_ebitda_cr: float | None = None,
) -> dict[str, Any]:
    """Run native PDF Vision Reg 33 extraction + pure-Python tie-out & quarantine."""
    rules_md = load_reg33_rules()
    page_count, avg_chars = estimate_pdf_text_density(pdf_bytes)
    low_ocr_density = avg_chars < 180.0

    from google import genai
    from google.genai import types
    client = genai.Client(api_key=api_key)
    prompt = f"""
You are an institutional Indian equity research extraction engine parsing a SEBI Reg 33 Financial Results PDF for **{company_id} — {period}**.

FOLLOW THESE VERBATIM RULES STRICTLY:
{rules_md}

Return ONLY a valid JSON object (no markdown commentary outside JSON) with this exact schema:
{{
  "basis": "CONSOLIDATED" or "SA",
  "unit_header_detected": "Crores" or "Lakhs" or "Millions",
  "filing_date_time": "YYYY-MM-DD HH:MM IST or NR",
  "market_release_timing": "MARKET_HOURS" or "POST_MARKET" or "WEEKEND" or "NR",
  "audit_tag": "[LIMITED-REVIEW]" or "[AUDITED]",
  "auditor_opinion": "brief summary or Unmodified",
  "raw_lines": {{
    "revenue": number or null,
    "other_income": number or null,
    "total_income": number or null,
    "cogs": number or null,
    "inventory_change": number or null,
    "purchases_stock": number or null,
    "employee_cost": number or null,
    "finance_cost": number or null,
    "depreciation": number or null,
    "other_expenses": number or null,
    "total_expenses": number or null,
    "exceptional_items": number or null,
    "share_of_jv_associate": number or null,
    "pbt": number or null,
    "tax_expense": number or null,
    "pat": number or null,
    "owners_pat": number or null,
    "nci_pat": number or null,
    "total_assets": number or null,
    "total_equity": number or null,
    "total_liabilities": number or null,
    "receivables": number or null,
    "net_debt": number or null,
    "h1_revenue": number or null,
    "ipo_proceeds_unutilized_cr": number or null
  }},
  "citations": {{
    "revenue": "(Table Name | Note # | PDF p. #)",
    "pbt": "(Table Name | Note # | PDF p. #)",
    "pat": "(Table Name | Note # | PDF p. #)",
    "balance_sheet": "(Table Name | Note # | PDF p. #) or [NA]"
  }},
  "notes_summary": ["concise bullet citing key notes, IPO/QIP utilization, restatements, or segment highlights"]
}}
"""
    pdf_part = types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf")
    resp = client.models.generate_content(
        model=model_name,
        contents=[pdf_part, prompt],
    )
    parsed = _extract_json(getattr(resp, "text", "") or "")
    unit_hdr = str(parsed.get("unit_header_detected") or "Crores")
    raw_lines = parsed.get("raw_lines") or {}

    raw_cr: dict[str, Any] = {}
    for k, v in raw_lines.items():
        if k == "ipo_proceeds_unutilized_cr":
            raw_cr[k] = normalize_to_cr(v, "Crores")
        else:
            raw_cr[k] = normalize_to_cr(v, unit_hdr)

    calc = compute_reg33_ratios_and_traps(
        raw_cr=raw_cr,
        period=period,
        prev_period_cr=prev_period_cr,
        ttm_revenue_cr=ttm_revenue_cr,
        ttm_ebitda_cr=ttm_ebitda_cr,
        low_ocr_density=low_ocr_density,
    )

    payload = {
        "basis": parsed.get("basis", "CONSOLIDATED"),
        "unit_header_detected": unit_hdr,
        "filing_date_time": parsed.get("filing_date_time", "NR"),
        "market_release_timing": parsed.get("market_release_timing", "NR"),
        "audit_tag": parsed.get("audit_tag", "[LIMITED-REVIEW]"),
        "auditor_opinion": parsed.get("auditor_opinion", "NR"),
        "page_count": page_count,
        "avg_chars_per_page": round(avg_chars, 1),
        "raw_cr": raw_cr,
        "citations": parsed.get("citations", {}),
        "notes_summary": parsed.get("notes_summary", []),
        "calc": calc,
    }
    set_document_quality_flag(doc_id, calc["quality_flag"])
    save_reg33_deep(
        doc_id=doc_id,
        company_id=company_id,
        period=period,
        quality_flag=calc["quality_flag"],
        payload=payload,
    )
    return payload
