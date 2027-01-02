"""
Structured Ingestion, 12-Category Institutional Concall Rubric, Smart AR Filter & Belief Revision
India Solar Intelligence Terminal v1.4

Upgrades vs v1.3:
- Passes live `data/demand_supply_bridge.json` into `ingest_research_paper()` so Gemini
  flags exact Chart vs. Report contradictions for Tab 4's Overcapacity vs. Demand Bridge
- Strictly APPEND-ONLY updates to thesis_memory.json, research_claims.json, changelog.json
"""

from __future__ import annotations
import uuid

import json
import re
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

from period_utils import sort_rows_by_period_desc

from google import genai
from google.genai import types
from pypdf import PdfReader

from memory_store import (
    index_document, insert_topic_entries,
    save_filing_deep_notes, save_management_promises,
    search_memory, query_topic_entries, get_filing_deep_notes, get_management_promises, get_sector_period_summary,
)

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
THESIS_FILE = DATA_DIR / "thesis_memory.json"
CLAIMS_FILE = DATA_DIR / "research_claims.json"
CAPACITY_FILE = DATA_DIR / "capacity_gw.json"
FORENSICS_FILE = DATA_DIR / "forensics.json"
BRIDGE_FILE = DATA_DIR / "demand_supply_bridge.json"
PENDING_FILE = DATA_DIR / "pending_updates.json"
CHANGELOG_FILE = DATA_DIR / "changelog.json"
HISTORY_FILE = DATA_DIR / "capacity_history.jsonl"

IST = timezone(timedelta(hours=5, minutes=30))

RUBRIC_CATEGORIES = [
    "1. Moat, Edge & Retail",
    "2. Order Book & Trade Shocks",
    "3. Disclosed Spot Prices",
    "4. Headline vs Underlying EBITDA",
    "5. Subsidies & Credits",
    "6. Seasonality (H1/H2)",
    "7. Revenue Mix Shift",
    "8. Capex & Funding",
    "9. Capacity, Cell/Wafer & BESS",
    "10. New Demand Vectors",
    "11. FY Guidance & Execution",
    "12. Analyst Q&A Concerns",
]

AR_KEYWORDS = [
    "management discussion", "md&a", "installed capacity", "production capacity",
    "utilization", "cost of materials consumed", "employee benefits", "other expenses",
    "segment information", "segment reporting", "capital work-in-progress", "cwip",
    "related party", "contingent liabilities", "auditor", "key managerial",
    "order book", "export", "bess", "ingot", "wafer", "solar cell",
]


def _now_ist() -> str:
    return datetime.now(IST).strftime("%Y-%m-%d %H:%M IST")


def _load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _save_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def append_changelog(action: str, target_file: str, entity: str, summary: str) -> None:
    log = _load_json(CHANGELOG_FILE, [])
    if not isinstance(log, list):
        log = []
    log.append({
        "timestamp_ist": _now_ist(),
        "action": action,
        "target_file": target_file,
        "entity": entity,
        "summary": summary,
    })
    _save_json(CHANGELOG_FILE, log)


def append_capacity_history(
    entity_id: str,
    field: str,
    old_val: Any,
    new_val: Any,
    source: str,
    event: str = "APPROVED_UPDATE",
    quarter: str = "Q3 FY27",
) -> None:
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp_ist": _now_ist(),
        "quarter": quarter,
        "entity_id": entity_id,
        "event": event,
        "field": field,
        "old_value": old_val,
        "new_value": new_val,
        "source": source,
    }
    with HISTORY_FILE.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def extract_pdf_pages(pdf_bytes: bytes) -> list[tuple[int, str]]:
    if not pdf_bytes or not pdf_bytes.lstrip()[:5].startswith(b"%PDF"):
        return []
    pages: list[tuple[int, str]] = []
    pypdf_ok = False
    try:
        reader = PdfReader(BytesIO(pdf_bytes), strict=False)
        for i, page in enumerate(reader.pages, start=1):
            try:
                txt = page.extract_text() or ""
            except Exception:
                txt = ""
            pages.append((i, txt))
        pypdf_ok = bool(pages)
    except Exception:
        pages = []
        pypdf_ok = False

    # Fallback to pypdfium2 when pypdf fails or returns almost no text
    total_chars = sum(len((t or "").strip()) for _, t in pages)
    if (not pypdf_ok) or (total_chars < 100):
        try:
            import pypdfium2 as pdfium
            pdf_doc = pdfium.PdfDocument(pdf_bytes)
            fb_pages: list[tuple[int, str]] = []
            for i in range(len(pdf_doc)):
                try:
                    tp = pdf_doc[i].get_textpage()
                    txt = tp.get_text_range() or ""
                except Exception:
                    txt = ""
                fb_pages.append((i + 1, txt))
            if sum(len((t or "").strip()) for _, t in fb_pages) >= total_chars:
                return fb_pages
        except Exception:
            pass
    return pages


def _select_relevant_ar_pages(pages: list[tuple[int, str]], max_pages: int = 48) -> list[tuple[int, str]]:
    """Pre-filters 200-300 page Annual Reports locally so Notes/CWIP/BOM pages are never truncated."""
    scored: list[tuple[int, int, str]] = []
    for pnum, text in pages:
        if not text or len(text.strip()) < 80:
            continue
        low = text.lower()
        score = sum(2 if kw in low else 0 for kw in AR_KEYWORDS)
        if re.search(r"(\d[\d,]*\.\d{1,2})\s*(cr|crore|gw|mw|gwh)", low):
            score += 3
        if score > 0:
            scored.append((score, pnum, text))
    if not scored:
        return pages[:max_pages]
    top = sorted(scored, key=lambda x: (-x[0], x[1]))[:max_pages]
    return [(pnum, txt) for _, pnum, txt in sorted(top, key=lambda x: x[1])]


def _extract_json_block(text: str) -> dict[str, Any]:
    cleaned = (text or "").strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    else:
        brace = re.search(r"(\{.*\})", cleaned, flags=re.DOTALL)
        if brace:
            cleaned = brace.group(1)
    # Strip illegal ASCII control characters (keep tab/newline/CR)
    cleaned = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", " ", cleaned)
    try:
        return json.loads(cleaned, strict=False)
    except json.JSONDecodeError:
        # Second pass: fix trailing commas before } or ]
        repaired = re.sub(r",\s*([}\]])", r"\1", cleaned)
        try:
            return json.loads(repaired, strict=False)
        except json.JSONDecodeError:
            # Third pass: insert missing commas between adjacent quoted values / objects across newlines
            repaired2 = re.sub(r'(["\d\}\]truefalse])\s*\n\s*(")', r'\1,\n\2', repaired)
            repaired2 = re.sub(r'\}\s*\{', '},{', repaired2)
            return json.loads(repaired2, strict=False)


def _get_company_capacity_row(company_id: str) -> dict[str, Any]:
    cap = _load_json(CAPACITY_FILE, {"manufacturing": [], "ipp": []})
    for row in cap.get("manufacturing", []):
        if row.get("id") == company_id:
            return row
    for row in cap.get("ipp", []):
        if row.get("id") == company_id:
            return row
    return {}


def _append_pending(proposals: list[dict], contradictions: list[dict], charts: list[dict]) -> None:
    pending = _load_json(PENDING_FILE, {"schema_version": "1.4", "proposed_updates": [], "contradictions": [], "suggested_charts": []})
    pending["updated_at_ist"] = _now_ist()
    pending["schema_version"] = "1.4"
    pending.setdefault("proposed_updates", []).extend(proposals)
    pending.setdefault("contradictions", []).extend(contradictions)
    pending.setdefault("suggested_charts", []).extend(charts)
    _save_json(PENDING_FILE, pending)


def ingest_company_document(
    api_key: str,
    company_id: str,
    company_name: str,
    period: str,
    doc_type: str,
    title: str,
    pdf_bytes: bytes,
    model_name: str = "gemini-3.5-flash-lite",
) -> dict[str, Any]:
    pages = extract_pdf_pages(pdf_bytes)
    doc_id = f"{company_id}_{period}_{doc_type}_{re.sub(r'[^a-zA-Z0-9]+', '_', title)[:24]}"
    total_chars = sum(len(t.strip()) for _, t in pages)
    _low_pg = sum(1 for _, _t in pages if len((_t or '').strip()) < 100)
    _hybrid_scanned = bool(pages) and _low_pg >= max(2, int(len(pages) * 0.25))
    scanned_fallback = (total_chars < 300) or _hybrid_scanned or (doc_type == 'reg33_result')

    chunk_count = 0 if scanned_fallback else index_document(
        doc_id=doc_id,
        doc_type=doc_type,
        title=title,
        pages=pages,
        company_id=company_id,
        period=period,
        source=f"{company_id} {period} {doc_type}",
    )

    used_pages = pages
    ar_filtered = False
    if not scanned_fallback and doc_type == "annual_report" and len(pages) > 30:
        used_pages = _select_relevant_ar_pages(pages, max_pages=48)
        ar_filtered = True

    thesis_db = _load_json(THESIS_FILE, {"companies": {}})
    prior_thesis = thesis_db.get("companies", {}).get(company_id, {})
    current_cap_row = _get_company_capacity_row(company_id)

    claims_db = _load_json(CLAIMS_FILE, {"claims": []})
    active_claims = [c for c in claims_db.get("claims", []) if c.get("status") in ("Open", "Confirmed", None)][:20]

    rubric_str = "\n".join(f"  - {cat}" for cat in RUBRIC_CATEGORIES)

    prompt = f"""You are a senior Indian Solar Equity Research Analyst performing institutional-grade extraction,
12-category concall rubric tagging, 10-vertical subsidiary capacity scanning, and contradiction checking.

Company: {company_name} ({company_id})
Period: {period}
Document Type: {doc_type}
Prior Thesis Memory (append-only): {json.dumps({k: v for k, v in prior_thesis.items() if k != 'topic_tracker'}, ensure_ascii=False)}
Current Site Capacity Row (`data/capacity_gw.json`): {json.dumps(current_cap_row, ensure_ascii=False)}
Stored Solar Sector Research Claims: {json.dumps(active_claims, ensure_ascii=False)}

12-CATEGORY INSTITUTIONAL RUBRIC (tag EVERY relevant point with exact category names below):
{rubric_str}

Instructions:
1. Extract ONLY facts explicitly stated in the attached document. Use exact `[Page X]` citations.
2. For `topic_entries`, capture concrete, apples-to-apples institutional details for as many of the 12 categories as appear in the document. Tag each entry with `metric_basis` (`ACTUAL`, `HEADLINE`, `UNDERLYING`, `GUIDANCE`, or `QUALITATIVE`) and `period_type` (`QUARTERLY`, `H1`, `H2`, or `ANNUAL`).
3. Scan ALL 10 solar verticals (including subsidiaries/JVs/SPVs) under `new_capacity_detected`.
4. Compare extracted numbers against `Current Site Capacity Row`. Put mismatches in `contradictions_vs_site`.
5. Put any explicitly disclosed module/cell/wafer/polysilicon spot prices in `disclosed_prices` (to stage into Tab 8 for `input_prices.csv`).
6. Put concrete field updates in `proposed_db_updates` and up to 2 useful chart ideas in `suggested_charts`.

Return STRICT JSON with this exact schema:
{{
  "executive_summary": "4-6 crisp institutional bullets as a single string",
  "topic_entries": [
    {{
      "category": "exact name from the 12 categories above",
      "metric_basis": "ACTUAL/HEADLINE/UNDERLYING/GUIDANCE/QUALITATIVE",
      "period_type": "QUARTERLY/H1/H2/ANNUAL",
      "summary": "Specific factual takeaway in 1-2 sentences",
      "key_numbers": "e.g. 24% -> 7-8% US OB; ₹60,000 Cr total OB",
      "citation": "[Page X]"
    }}
  ],
  "disclosed_prices": [
    {{"item": "e.g. India Export Module / US Export Module / TOPCon Cell / Polysilicon", "price": "e.g. $0.032/W or ₹20.5/W", "basis": "India Domestic / India Export / US Export / Global Spot", "citation": "[Page X]"}}
  ],
  "extracted_metrics": [
    {{"metric": "...", "value": "...", "prior_or_guidance": "...", "citation": "[Page X]"}}
  ],
  "new_capacity_detected": [
    {{"vertical": "e.g. BESS / Cell / Ingot-Wafer", "subsidiary_or_entity": "...", "field": "e.g. bess_gwh_live", "new_value": "...", "status": "live/UC/planned", "citation": "[Page X]"}}
  ],
  "contradictions_vs_site": [
    {{"field": "...", "site_value": "...", "filing_value": "...", "severity": "HIGH/MEDIUM", "explanation": "...", "citation": "[Page X]"}}
  ],
  "proposed_db_updates": [
    {{"target_file": "capacity_gw.json", "entity_id": "{company_id}", "field": "...", "current_value": "...", "proposed_value": "...", "citation": "[{company_id} | {period} | {doc_type} | p.X]"}}
  ],
  "suggested_charts": [
    {{"title": "...", "chart_type": "bar/line/waterfall/table", "why_useful": "...", "data_fields": "...", "source": "{company_id} {period}"}}
  ],
  "stance_update": {{
    "old_stance": "{prior_thesis.get('stance', 'Neutral')}",
    "new_stance": "Constructive / Neutral / Cautious",
    "reason": "1-2 sentences citing exact numbers",
    "catalyst_or_risk": "1 sentence"
  }},
  "guidance_ledger_entries": [
    {{"metric": "...", "period_target": "...", "guided_value": "...", "actual_value": null, "status": "OPEN", "citation": "[Page X]"}}
  ],
  "research_claim_checks": [
    {{"claim_id": "...", "new_status": "Confirmed/Contradicted/Open/Outdated", "evidence": "...", "citation": "[Page X]"}}
  ],
  "direction_tag": "UP (Revenue & EBITDA grew with stable/higher margins & constructive outlook) | FLAT (mixed/steady: e.g. volume up while margins dipped, or muted guidance) | DOWN (Revenue/EBITDA decline, sharp margin compression, or guidance cut / major risk hit)",
  "driver_tags": ["choose 2-5 short tags e.g. Volume, Pricing/ASP, Cell Cost, Product Mix, Export/Tariff, One-Off, Subsidy/PLI, Capex Ramp, Working Capital"],
  "pnl_ebitda_pat_drivers": "2-4 crisp sentences on WHY Revenue, EBITDA, EBITDA %, and PAT moved (explicitly noting anything outside the 12 boxes, with [Page X])",
  "bs_wc_cf_notes": "1-3 sentences on Balance Sheet, receivables, inventory, debt, CWIP, and CFO/cash flow shifts with [Page X]",
  "one_offs_accounting": "Any one-off gains/losses, warranty provisions, depreciation/accounting policy changes, or 'None disclosed'",
  "forensics_extract": {{
    "cfo_to_ebitda": null,
    "wc_days": null,
    "cwip_to_gross_block_pct": null,
    "rpt_pct_revenue": null,
    "promoter_pledge_pct": null,
    "auditor_kmp_flag": null,
    "citation": "[Page X] (populate ONLY if explicitly disclosed in Annual Report / Reg 33; otherwise leave null)"
  }},
  "financials_extracted": {{
    "basis": "CONSOLIDATED (preferred whenever present) or STANDALONE",
    "units_original": "EXACT table unit e.g. INR Cr, INR Lakhs, INR Millions",
    "revenue": null,
    "rm_cost": null,
    "gross_profit": null,
    "other_income": null,
    "op_ebitda": null,
    "ebitda_margin_pct": null,
    "da": null,
    "finance_cost": null,
    "pbt": null,
    "tax": null,
    "pat": null,
    "eps": null,
    "equity": null,
    "total_debt": null,
    "cash": null,
    "net_debt": null,
    "receivables": null,
    "inventory": null,
    "payables": null,
    "cwip": null,
    "gross_block": null,
    "total_assets": null,
    "total_eq_liab": null,
    "cfo": null,
    "capex": null,
    "fcf": null,
    "export_pct": null,
    "order_book": null,
    "contingent_liab": null,
    "rpt_summary": "",
    "auditor_remarks": "",
    "segment_summary": "",
    "mda_kpi_summary": "",
    "citation": "[Page X]"
  }},
  "management_promises": [
    {{"promise": "Specific commitment/deadline made by management (e.g. '6 GW cell line live by Jan 2027')", "target_date": "e.g. Jan 2027 / Q4 FY27", "category": "Capacity / Capex / Revenue / Margin / Export", "status": "OPEN / ON_TRACK / DELAYED / DELIVERED / PIVOTED", "citation": "[Page X]"}}
  ]
}}
"""

    client = genai.Client(api_key=api_key)
    if scanned_fallback:
        contents = [types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"), prompt]
    else:
        doc_text = "\n\n".join(f"--- PAGE {p} ---\n{t[:6000]}" for p, t in used_pages if t.strip())
        if len(doc_text) > 120000:
            doc_text = doc_text[:120000]
        note_ar = f"[Note: Smart AR Filter selected {len(used_pages)} highest-signal pages out of {len(pages)} total pages]\n\n" if ar_filtered else ""
        contents = f"{prompt}\n\n{note_ar}DOCUMENT TEXT:\n{doc_text}"

    resp = client.models.generate_content(model=model_name, contents=contents, config=types.GenerateContentConfig(temperature=0.0))
    parsed = _extract_json_block(resp.text or "{}")

    topic_entries = parsed.get("topic_entries") or []
    topics_saved = insert_topic_entries(doc_id=doc_id, company_id=company_id, quarter=period, entries=topic_entries)
    save_filing_deep_notes(
        doc_id=doc_id,
        company_id=company_id,
        quarter=period,
        doc_type=doc_type,
        direction_tag=parsed.get("direction_tag", "FLAT"),
        driver_tags=parsed.get("driver_tags", []),
        pnl_ebitda_pat_drivers=parsed.get("pnl_ebitda_pat_drivers", ""),
        bs_wc_cf_notes=parsed.get("bs_wc_cf_notes", ""),
        one_offs_accounting=parsed.get("one_offs_accounting", ""),
    )
    try:
        import hashlib as _hl
        from memory_store import save_financials_extracted as _save_fin, set_document_hash as _set_hash
        _set_hash(doc_id, _hl.sha256(pdf_bytes).hexdigest())
        fin_obj = parsed.get("financials_extracted")
        from memory_store import set_document_quality_flag as _set_qf
        if total_chars < 300:
            _set_qf(doc_id, "SCANNED")
        if doc_type in ("annual_report", "reg33_result") and isinstance(fin_obj, dict):
            _has_core = any(fin_obj.get(k) is not None for k in ("revenue", "op_ebitda", "pat"))
            if not _has_core:
                _set_qf(doc_id, "EMPTY_FINANCIALS")
            else:
                _id_stat, _id_note = _save_fin(doc_id=doc_id, company_id=company_id, period=period, doc_type=doc_type, data=fin_obj)
                _set_qf(doc_id, "OK" if fin_obj.get("revenue") is not None else "PARTIAL")
        elif total_chars >= 300:
            _set_qf(doc_id, "OK")
    except Exception as _fin_exc:
        print(f"[v1.9 WARN] save_financials_extracted/quality_flag error for {doc_id}: {_fin_exc}")
    promises_saved = save_management_promises(
        doc_id=doc_id,
        company_id=company_id,
        quarter=period,
        promises=parsed.get("management_promises") or [],
    )

    comp_mem = thesis_db.setdefault("companies", {}).setdefault(company_id, {
        "company_name": company_name,
        "stance": "Neutral",
        "stance_change_log": [],
        "guidance_ledger": [],
        "topic_tracker": [],
        "ingested_docs": [],
    })
    su = parsed.get("stance_update") or {}
    comp_mem["stance"] = su.get("new_stance", comp_mem.get("stance", "Neutral"))
    comp_mem["last_updated_ist"] = _now_ist()
    comp_mem.setdefault("stance_change_log", []).append({
        "date": _now_ist(),
        "period": period,
        "doc_type": doc_type,
        "old_stance": su.get("old_stance", "Neutral"),
        "new_stance": su.get("new_stance", "Neutral"),
        "reason": su.get("reason", ""),
        "catalyst_or_risk": su.get("catalyst_or_risk", ""),
    })
    for g in parsed.get("guidance_ledger_entries") or []:
        comp_mem.setdefault("guidance_ledger", []).append({"logged_at": _now_ist(), "period": period, **g})
    for te in topic_entries:
        comp_mem.setdefault("topic_tracker", []).append({"logged_at": _now_ist(), "quarter": period, "doc_id": doc_id, **te})
    comp_mem.setdefault("ingested_docs", []).append({
        "doc_id": doc_id,
        "title": title,
        "period": period,
        "doc_type": doc_type,
        "pages": len(pages),
        "ar_pages_filtered": len(used_pages) if ar_filtered else None,
        "scanned_pdf_direct_mode": scanned_fallback,
        "ingested_at_ist": _now_ist(),
    })
    _save_json(THESIS_FILE, thesis_db)

    if parsed.get("research_claim_checks"):
        by_id = {c.get("id"): c for c in claims_db.get("claims", [])}
        for chk in parsed["research_claim_checks"]:
            cid = chk.get("claim_id")
            if cid in by_id:
                by_id[cid]["status"] = chk.get("new_status", by_id[cid].get("status", "Open"))
                by_id[cid].setdefault("verification_notes", []).append({
                    "date": _now_ist(),
                    "source": f"{company_id} {period} {doc_type}",
                    "status": chk.get("new_status"),
                    "evidence": chk.get("evidence", ""),
                    "citation": chk.get("citation", ""),
                })
        _save_json(CLAIMS_FILE, claims_db)

    proposals = []
    for p in parsed.get("proposed_db_updates") or []:
        proposals.append({
            "id": f"prop_{doc_id}_{len(proposals)+1}_{uuid.uuid4().hex[:6]}",
            "created_at_ist": _now_ist(),
            "quarter": period,
            "origin_tab": "Tab 5",
            "item_type": "CAPACITY_UPDATE",
            "priority": "MEDIUM",
            "status": "PENDING",
            **p,
        })
    for cap in parsed.get("new_capacity_detected") or []:
        if cap.get("field") and cap.get("new_value") is not None:
            proposals.append({
                "id": f"cap_{doc_id}_{len(proposals)+1}_{uuid.uuid4().hex[:6]}",
                "created_at_ist": _now_ist(),
                "quarter": period,
                "origin_tab": "Tab 5",
                "item_type": "CAPACITY_UPDATE",
                "priority": "HIGH",
                "status": "PENDING",
                "target_file": "capacity_gw.json",
                "entity_id": company_id,
                "field": cap["field"],
                "current_value": current_cap_row.get(cap["field"], "Not tracked"),
                "proposed_value": cap["new_value"],
                "citation": f"[{company_id} | {period} | {doc_type} | {cap.get('citation', '')}]",
                "note": f"NEW_CAPACITY_DETECTED ({cap.get('vertical', '')} / {cap.get('subsidiary_or_entity', '')})",
            })
    for dp in parsed.get("disclosed_prices") or []:
        if dp.get("item") and dp.get("price"):
            proposals.append({
                "id": f"prc_{doc_id}_{len(proposals)+1}_{uuid.uuid4().hex[:6]}",
                "created_at_ist": _now_ist(),
                "quarter": period,
                "origin_tab": "Tab 5",
                "item_type": "PRICE_DISCLOSURE",
                "priority": "MEDIUM",
                "status": "PENDING",
                "target_file": "input_prices.csv",
                "entity_id": company_id,
                "field": f"{dp.get('item')} ({dp.get('basis', 'Spot')})",
                "current_value": "Verify vs Tab 3",
                "proposed_value": dp.get("price"),
                "citation": f"[{company_id} | {period} | {doc_type} | {dp.get('citation', '')}]",
                "note": "Disclosed management price benchmark — append to Tab 3 if verified.",
            })

    fx = parsed.get("forensics_extract") or {}
    if isinstance(fx, dict) and doc_type in ("annual_report", "reg33_result"):
        fx_cit = fx.get("citation", "[Page ?]")
        for fkey in ["cfo_to_ebitda", "wc_days", "cwip_to_gross_block_pct", "rpt_pct_revenue", "promoter_pledge_pct", "auditor_kmp_flag"]:
            fval = fx.get(fkey)
            if fval is not None and str(fval).strip() != "" and str(fval).lower() != "null":
                proposals.append({
                    "id": f"for_{doc_id}_{fkey}_{uuid.uuid4().hex[:6]}",
                    "created_at_ist": _now_ist(),
                    "quarter": period,
                    "origin_tab": "Tab 5",
                    "item_type": "FORENSICS_UPDATE",
                    "priority": "HIGH",
                    "status": "PENDING",
                    "target_file": "forensics.json",
                    "entity_id": company_id,
                    "field": fkey,
                    "current_value": "Unverified",
                    "proposed_value": fval,
                    "citation": f"[{company_id} | {period} | {doc_type} | {fx_cit}]",
                    "note": "Extracted audited forensic ratio from Annual Report / Reg 33.",
                })

    contradictions = [
        {
            "id": f"con_{doc_id}_{i+1}_{uuid.uuid4().hex[:6]}",
            "created_at_ist": _now_ist(),
            "origin_tab": "Tab 5",
            "item_type": "CONTRADICTION",
            "priority": c.get("severity", "HIGH"),
            "entity_id": company_id,
            "source": f"{company_id} {period}",
            "status": "PENDING",
            **c,
        }
        for i, c in enumerate(parsed.get("contradictions_vs_site") or [])
    ]
    charts = [
        {
            "id": f"cht_{doc_id}_{i+1}_{uuid.uuid4().hex[:6]}",
            "created_at_ist": _now_ist(),
            "origin_tab": "Tab 5",
            "item_type": "CHART_IDEA",
            "priority": "LOW",
            "status": "PENDING",
            **ch,
        }
        for i, ch in enumerate(parsed.get("suggested_charts") or [])
    ]
    _append_pending(proposals, contradictions, charts)

    append_changelog(
        action="INGEST_COMPANY_DOC",
        target_file="thesis_memory.json + solar_memory.db + pending_updates.json",
        entity=company_id,
        summary=f"Ingested {period} {doc_type} ('{title}', {len(pages)}p). Logged {topics_saved} rubric topics, staged {len(proposals)} updates & {len(contradictions)} contradictions.",
    )

    return {
        "doc_id": doc_id,
        "pages": len(pages),
        "ar_pages_filtered": len(used_pages) if ar_filtered else None,
        "chunks_indexed": chunk_count,
        "topics_logged": topics_saved,
        "scanned_pdf_direct_mode": scanned_fallback,
        "staged_proposals": len(proposals),
        "staged_contradictions": len(contradictions),
        "analysis": parsed,
    }


def ingest_research_paper(
    api_key: str,
    title: str,
    publisher: str,
    publish_date: str,
    pdf_bytes: bytes,
    model_name: str = "gemini-3.5-flash-lite",
) -> dict[str, Any]:
    """
    Indexes a research report into SQLite FTS5, cross-checks EVERY GW forecast
    against the LIVE `data/demand_supply_bridge.json` chart, flags contradictions,
    and stages approved-ready numeric updates into Tab 8 Data Inbox.
    """
    pages = extract_pdf_pages(pdf_bytes)
    doc_id = f"PAPER_{re.sub(r'[^a-zA-Z0-9]+', '_', title)[:30]}_{publish_date}"
    total_chars = sum(len(t.strip()) for _, t in pages)
    scanned_fallback = total_chars < 300

    chunk_count = 0 if scanned_fallback else index_document(
        doc_id=doc_id,
        doc_type="research_paper",
        title=title,
        pages=pages,
        company_id="SECTOR",
        period=publish_date,
        source=publisher,
    )

    bridge_db = _load_json(BRIDGE_FILE, {"years": []})

    prompt = f"""You are a senior Indian Solar Sector Strategist reading a research report.
Title: {title}
Publisher: {publisher}
Date: {publish_date}

LIVE TAB 4 OVERCAPACITY VS. DEMAND BRIDGE (`data/demand_supply_bridge.json`):
{json.dumps(bridge_db.get("years", []), ensure_ascii=False)}

Instructions:
1. Extract key testable quantitative claims with exact `[Page X]` citations.
2. Compare EVERY GW supply/demand forecast in this paper against the LIVE `demand_supply_bridge.json` table above!
   - If the paper disagrees with a number in the live chart, report it in `contradictions_vs_site` AND emit an exact numeric update in `proposed_db_updates` with:
     * `target_file`: `"demand_supply_bridge.json"`
     * `entity_id`: exact FY string (e.g. `"FY27E"` or `"FY28E"`)
     * `field`: one of `"domestic_demand_gw"`, `"export_demand_gw"`, `"effective_module_supply_gw"`, `"effective_cell_supply_gw"`
     * `current_value`: exact current number from the live table above
     * `proposed_value`: exact numeric value from the paper (float/int, no text)
3. Suggest up to 2 useful new charts/tables.

Return STRICT JSON:
{{
  "summary": "3-4 bullet executive digest",
  "claims": [
    {{
      "id": "SHORT_UNIQUE_ID",
      "claim": "Testable quantitative claim",
      "metric": "e.g. demand_gw / cell_supply_gw / margin_pct / policy",
      "horizon": "e.g. FY27E / FY28E / 2030",
      "value": "...",
      "citation": "[Page X]"
    }}
  ],
  "contradictions_vs_site": [
    {{"field": "e.g. FY28E domestic_demand_gw", "site_value": "...", "filing_value": "...", "severity": "HIGH/MEDIUM", "explanation": "...", "citation": "[Page X]"}}
  ],
  "suggested_charts": [
    {{"title": "...", "chart_type": "bar/line/waterfall/scatter/table", "why_useful": "...", "data_fields": "...", "source": "{publisher} ({publish_date})"}}
  ],
  "proposed_db_updates": [
    {{"target_file": "demand_supply_bridge.json", "entity_id": "FY28E", "field": "domestic_demand_gw", "current_value": 50, "proposed_value": 58, "citation": "[{publisher} | {publish_date} | p.X]"}}
  ]
}}
"""
    client = genai.Client(api_key=api_key)
    if scanned_fallback:
        contents = [types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"), prompt]
    else:
        doc_text = "\n\n".join(f"--- PAGE {p} ---\n{t[:6000]}" for p, t in pages if t.strip())
        if len(doc_text) > 120000:
            doc_text = doc_text[:120000]
        contents = f"{prompt}\n\nDOCUMENT TEXT:\n{doc_text}"

    resp = client.models.generate_content(model=model_name, contents=contents)
    parsed = _extract_json_block(resp.text or "{}")

    claims_db = _load_json(CLAIMS_FILE, {"claims": []})
    existing_ids = {c.get("id") for c in claims_db.get("claims", [])}
    added = 0
    for c in parsed.get("claims") or []:
        cid = c.get("id") or f"CLM_{len(claims_db['claims'])+1}"
        if cid in existing_ids:
            cid = f"{cid}_{publish_date[-4:]}"
        claims_db.setdefault("claims", []).append({
            "id": cid,
            "paper_title": title,
            "publisher": publisher,
            "publish_date": publish_date,
            "claim": c.get("claim", ""),
            "metric": c.get("metric", ""),
            "horizon": c.get("horizon", ""),
            "value": c.get("value", ""),
            "citation": c.get("citation", ""),
            "status": "Open",
            "verification_notes": [],
        })
        added += 1
    _save_json(CLAIMS_FILE, claims_db)

    proposals = [
        {
            "id": f"ppr_{doc_id}_{i+1}_{uuid.uuid4().hex[:6]}",
            "created_at_ist": _now_ist(),
            "origin_tab": "Tab 7",
            "item_type": "CAPACITY_UPDATE",
            "priority": "HIGH" if p.get("target_file") == "demand_supply_bridge.json" else "MEDIUM",
            "status": "PENDING",
            **p,
        }
        for i, p in enumerate(parsed.get("proposed_db_updates") or [])
    ]
    contradictions = [
        {
            "id": f"con_{doc_id}_{i+1}_{uuid.uuid4().hex[:6]}",
            "created_at_ist": _now_ist(),
            "origin_tab": "Tab 7",
            "item_type": "CONTRADICTION",
            "priority": c.get("severity", "HIGH"),
            "entity_id": "SECTOR_BRIDGE",
            "source": f"{publisher} ({publish_date})",
            "status": "PENDING",
            **c,
        }
        for i, c in enumerate(parsed.get("contradictions_vs_site") or [])
    ]
    charts = [
        {
            "id": f"chp_{doc_id}_{i+1}_{uuid.uuid4().hex[:6]}",
            "created_at_ist": _now_ist(),
            "origin_tab": "Tab 7",
            "item_type": "CHART_IDEA",
            "priority": "LOW",
            "status": "PENDING",
            **ch,
        }
        for i, ch in enumerate(parsed.get("suggested_charts") or [])
    ]
    _append_pending(proposals, contradictions, charts)

    append_changelog(
        action="INGEST_RESEARCH_PAPER",
        target_file="research_claims.json + pending_updates.json",
        entity="SECTOR",
        summary=f"Ingested '{title}' ({publisher}, {publish_date}). Added {added} claims, {len(contradictions)} bridge contradictions & {len(charts)} chart suggestions.",
    )

    return {
        "doc_id": doc_id,
        "pages": len(pages),
        "chunks_indexed": chunk_count,
        "claims_added": added,
        "contradictions_flagged": len(contradictions),
        "charts_suggested": len(charts),
        "summary": parsed.get("summary", ""),
    }

def build_terminal_context(company_id: str = "ALL") -> str:
    """
    Shared Cross-Tab AI Brain Packet (v1.6).
    Gives EVERY AI button (Tab 4 Policy, Tab 6 Company Memo & Sector Pulse, Tab 7 CIO Debate)
    live visibility into Tab 2 prices, Tab 3 Poly/Cell/DCR spot, Tab 4 policies & bridge,
    and Tab 5 ingested concall notes/promises.
    """
    parts: list[str] = []

    # Tab 2: Live stock prices & sub-index
    prices_file = DATA_DIR / "prices_daily.json"
    if prices_file.exists():
        pdb = _load_json(prices_file, {})
        idx = (pdb.get("indices") or {}).get("all_solar_ew") or {}
        if idx:
            parts.append(
                f"TAB 2 PURE-PLAY SOLAR INDEX (as of {pdb.get('last_trade_date', 'N/A')}): "
                f"1D={idx.get('ret_1d')}% | 1M={idx.get('ret_1m')}% | 3M={idx.get('ret_3m')}% | "
                f"1Y={idx.get('ret_1y')}% (N500={idx.get('nifty500_ret_1y')}%) | DD52W={idx.get('drawdown_52w_pct')}% | "
                f">50DMA={idx.get('pct_above_50dma')}%"
            )
        if company_id != "ALL":
            st_row = next((s for s in pdb.get("stocks", []) if s.get("id") == company_id), None)
            if st_row:
                parts.append(
                    f"STOCK {company_id}: Close ₹{st_row.get('last_price')} | "
                    f"1D={st_row.get('ret_1d')}% | 1M={st_row.get('ret_1m')}% | 3M={st_row.get('ret_3m')}% | "
                    f"1Y={st_row.get('ret_1y')}% | DD52W={st_row.get('drawdown_52w_pct')}% | Vol/20D={st_row.get('vol_vs_20d')}x"
                )

    # Tab 3: Latest input spot prices
    ip_file = DATA_DIR / "input_prices.csv"
    if ip_file.exists():
        try:
            lines = [ln.strip() for ln in ip_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
            if len(lines) >= 2:
                parts.append(f"TAB 3 INPUT PRICES (header + latest): {lines[0]} || {lines[-1]}")
        except Exception:
            pass

    # Tab 4: Overcapacity Bridge + active policy summary
    br = _load_json(BRIDGE_FILE, {"years": []})
    if br.get("years"):
        parts.append("TAB 4 OVERCAPACITY BRIDGE: " + json.dumps(br.get("years", []), ensure_ascii=False)[:900])
    pe = _load_json(DATA_DIR / "policy_events.json", [])
    if pe:
        p_sum = "; ".join(f"{e.get('title')} ({e.get('status')}, Outlay={e.get('outlay', 'N/A')})" for e in pe[:6])
        parts.append(f"TAB 4 KEY POLICIES: {p_sum}")

    # Tab 5: Recent deep notes & promises
    scope = None if company_id == "ALL" else company_id
    dnotes = sort_rows_by_period_desc(get_filing_deep_notes(company_id=scope), key="quarter")[:8]
    if dnotes:
        dn_txt = " | ".join(
            f"{d['company_id']} {d['quarter']} [{d['direction_tag']}] {d['driver_tags']}: {d['pnl_ebitda_pat_drivers'][:140]}"
            for d in dnotes
        )
        parts.append(f"TAB 5 RECENT CONCALL NOTES: {dn_txt}")

    return "\n".join(parts)


def answer_concall_question_v16(
    api_key: str,
    company_id: str,
    question: str,
    quarter_filter: str = "ALL",
    model_name: str = "gemini-3.5-flash-lite",
) -> str:
    """Grounded Q&A analyst over saved FTS5 full-page transcripts + deep notes + promises with Quarter Filter."""
    scope = None if company_id == "ALL" else company_id
    q_scope = None if quarter_filter == "ALL" else quarter_filter
    fts_hits = search_memory(question, company_id=scope, period=q_scope, limit=12)

    all_topics = query_topic_entries(company_id=scope)
    if q_scope:
        all_topics = [t for t in all_topics if str(t.get("quarter", "")).strip().upper() == q_scope.strip().upper()]
    topics = sort_rows_by_period_desc(all_topics, key="quarter")[:24]

    all_deep = get_filing_deep_notes(company_id=scope)
    if q_scope:
        all_deep = [d for d in all_deep if str(d.get("quarter", "")).strip().upper() == q_scope.strip().upper()]
    deep_notes = sort_rows_by_period_desc(all_deep, key="quarter")[:10]

    all_proms = get_management_promises(company_id=scope)
    if q_scope:
        all_proms = [p for p in all_proms if str(p.get("quarter", "")).strip().upper() == q_scope.strip().upper()]
    promises = sort_rows_by_period_desc(all_proms, key="quarter")[:20]

    if not fts_hits and not topics and not deep_notes:
        return (
            f"No ingested filings found for **{company_id}** / **{quarter_filter}** in `solar_memory.db`. "
            "Upload or auto-fetch that filing in Tab 5 first."
        )

    chunks_ctx = "\n\n".join(
        f"[{h['company_id']} | {h['period']} | {h['doc_type']} | Page {h['page_num']}]\n{h['content'][:950]}"
        for h in fts_hits
    )
    deep_ctx = "\n".join(
        f"- {d['company_id']} {d['quarter']} ({d['doc_type']}) [{d['direction_tag']} | {d['driver_tags']}]: "
        f"P&L={d['pnl_ebitda_pat_drivers']} | BS/WC={d['bs_wc_cf_notes']} | OneOffs={d['one_offs_accounting']}"
        for d in deep_notes
    )
    prom_ctx = "\n".join(
        f"- {pr['company_id']} {pr['quarter']} [{pr['status']}] {pr['promise']} (Target: {pr['target_date']}) {pr['citation']}"
        for pr in promises
    )
    topic_ctx = "\n".join(
        f"- {t['company_id']} {t['quarter']} | {t['category']}: {t['key_numbers']} — {t['summary']} {t['citation']}"
        for t in topics
    )

    prompt = f"""You are a senior Indian Solar Buy-Side Equity Research Analyst answering strictly from the saved archive.

Scope: Company={company_id} | Quarter={quarter_filter}
Question: {question}

Rules:
1. Ground every number & claim in the retrieved text below. Cite inline as `[Company | Quarter | Document | Page X]`.
2. If Quarter is restricted (e.g. Q4 FY26), ONLY answer using that quarter's data.
3. Be crisp, concrete, and analytical. Never invent figures.

=== FULL-TEXT ARCHIVE HITS (FTS5) ===
{chunks_ctx or 'None matched directly.'}

=== DEEP EXTRACTION NOTES ===
{deep_ctx or 'None yet.'}

=== MANAGEMENT PROMISES & DEADLINES ===
{prom_ctx or 'None yet.'}

=== 12-CATEGORY TOPIC SNAPSHOTS ===
{topic_ctx or 'None yet.'}
"""
    client = genai.Client(api_key=api_key)
    resp = client.models.generate_content(model=model_name, contents=prompt)
    return resp.text or "No response returned."


def reconcile_guidance_vs_actuals(
    api_key: str,
    company_id: str,
    model_name: str = "gemini-3.5-flash-lite",
) -> int:
    """
    Scans already-ingested topic_entries & deep_notes for company_id and resolves
    OPEN guidance_ledger rows into BEAT / MET / MISSED with actual_value & citation.
    """
    thesis_db = _load_json(THESIS_FILE, {"companies": {}})
    comp_mem = thesis_db.get("companies", {}).get(company_id)
    if not comp_mem:
        return 0
    ledger = comp_mem.get("guidance_ledger", [])
    open_rows = [(i, g) for i, g in enumerate(ledger) if str(g.get("status", "OPEN")).upper() == "OPEN"]
    if not open_rows:
        return 0

    topics = sort_rows_by_period_desc(query_topic_entries(company_id=company_id), key="quarter")[:40]
    deep = sort_rows_by_period_desc(get_filing_deep_notes(company_id=company_id), key="quarter")[:12]

    ctx_topics = "\n".join(f"- {t['quarter']} | {t['category']}: {t['key_numbers']} — {t['summary']} {t['citation']}" for t in topics)
    ctx_deep = "\n".join(f"- {d['quarter']} [{d['direction_tag']}]: {d['pnl_ebitda_pat_drivers']}" for d in deep)
    open_json = json.dumps([{"idx": i, **g} for i, g in open_rows], ensure_ascii=False)

    prompt = f"""You are reconciling a company's OPEN management guidance rows against ACTUAL results already stored in our database.
Company: {company_id}

OPEN GUIDANCE ROWS:
{open_json}

ACTUAL REPORTED RESULTS FROM SAVED FILINGS:
{ctx_topics}
{ctx_deep}

For each row where the target period (e.g. FY26) has ALREADY been reported in the filings above:
- Return its `idx`, exact `actual_value` (e.g. "₹6,617 Cr Reported / ₹5,909 Cr Operating"), `status` (`BEAT`, `MET`, or `MISSED`), and `resolution_note` with `[Quarter | Page X]`.
- Leave future/unreported targets (like ongoing FY27) untouched.

Return STRICT JSON:
{{"resolutions": [{{"idx": 0, "actual_value": "...", "status": "BEAT/MET/MISSED", "resolution_note": "..."}}]}}
"""
    client = genai.Client(api_key=api_key)
    resp = client.models.generate_content(model=model_name, contents=prompt)
    parsed = _extract_json_block(resp.text or "{}")
    updated = 0
    for res in parsed.get("resolutions") or []:
        idx = res.get("idx")
        if isinstance(idx, int) and 0 <= idx < len(ledger):
            ledger[idx]["actual_value"] = res.get("actual_value")
            ledger[idx]["status"] = str(res.get("status", "OPEN")).upper()
            ledger[idx]["resolution_note"] = res.get("resolution_note", "")
            updated += 1
    if updated:
        _save_json(THESIS_FILE, thesis_db)
        append_changelog("RECONCILE_GUIDANCE", "thesis_memory.json", company_id, f"Resolved {updated} guidance rows vs reported actuals.")
    return updated


def generate_company_living_memo(
    api_key: str,
    company_id: str,
    company_name: str,
    model_name: str = "gemini-3.5-flash-lite",
) -> str:
    """Tab 6: Synthesizes ALL ingested quarters + live prices/spot + promises into a living buy-side memo."""
    term_ctx = build_terminal_context(company_id=company_id)
    deep = sort_rows_by_period_desc(get_filing_deep_notes(company_id=company_id), key="quarter")[:10]
    proms = sort_rows_by_period_desc(get_management_promises(company_id=company_id), key="quarter")[:16]
    topics = sort_rows_by_period_desc(query_topic_entries(company_id=company_id), key="quarter")[:30]

    if not deep and not topics:
        return f"No ingested filings yet for **{company_id}**. Ingest at least 1 concall in Tab 5 first!"

    prompt = f"""Write a crisp, institutional-grade **Living Equity Research Memo** for **{company_name} ({company_id})**.
Synthesize ALL available quarters chronologically AND connect with live market/spot prices below.

{term_ctx}

DEEP NOTES (newest first):
{json.dumps(deep, ensure_ascii=False)[:8000]}

MANAGEMENT PROMISES & DEADLINES:
{json.dumps(proms, ensure_ascii=False)[:4000]}

12-CATEGORY TOPIC HIGHLIGHTS:
{chr(10).join(f"- {t['quarter']} | {t['category']}: {t['key_numbers']} — {t['summary']} {t['citation']}" for t in topics)}

Structure into 5 razor-sharp markdown sections (cite `[Quarter | Page X]` inline; NEVER invent numbers):
1. **Thesis Snapshot & Trajectory** (How revenue, EBITDA, margins & order book evolved across quarters)
2. **Execution & Credibility Check** (Commitments met vs. delayed vs. capex pivots)
3. **Key Bull Case** (2–3 concrete data-backed points)
4. **Key Bear Case & Red Flags** (2–3 concrete risks—tariffs, working capital, cell sourcing, overcapacity)
5. **What Changes the Call Next Quarter** (Exact KPI / price / deadline to monitor)
"""
    client = genai.Client(api_key=api_key)
    resp = client.models.generate_content(model=model_name, contents=prompt)
    return resp.text or "No response returned."


def generate_sector_pulse_memo(
    api_key: str,
    period_filter: str,
    model_name: str = "gemini-3.5-flash-lite",
) -> str:
    """Tab 6 Sector Earnings Pulse: synthesizes ALL ingested companies in a quarter/FY to spot themes & outliers."""
    summary = get_sector_period_summary(period_filter)
    if summary["companies_count"] == 0:
        return f"No companies ingested yet for **{period_filter}**. Ingest filings in Tab 5 first!"
    term_ctx = build_terminal_context(company_id="ALL")
    rows_txt = "\n".join(
        f"- {r['company_id']} ({r['quarter']}) [{r['direction_tag']} | {r['driver_tags']}]: "
        f"P&L={r['pnl_ebitda_pat_drivers']} | BS/WC={r['bs_wc_cf_notes']} | OneOffs={r['one_offs_accounting']}"
        for r in summary["rows"]
    )
    prompt = f"""You are the Head of Research for an Indian Solar Equity Desk.
Write a crisp **Sector Earnings Pulse** for **{period_filter}** across the **{summary['companies_count']}** ingested companies below.

LIVE SCOREBOARD (0% AI SQLite): UP={summary['direction_counts']['UP']} | FLAT={summary['direction_counts']['FLAT']} | DOWN={summary['direction_counts']['DOWN']}
TOP SHARED DRIVERS: {summary['top_drivers']}

CROSS-TAB MARKET & SPOT CONTEXT:
{term_ctx}

COMPANY-BY-COMPANY EXTRACTED NOTES ({period_filter}):
{rows_txt}

Output 4 razor-sharp sections (cite exact tickers & quarters):
1. **Consensus Sector Theme** — What drove the majority of companies in {period_filter}?
2. **Divergence & Outliers** — Who outperformed or underperformed the pack, and the exact reason management cited differently?
3. **Read-Through From Spot Prices & Policy** — How DCR/cell/poly costs, tariffs, or ALMM/PM-Surya Ghar/KUSUM show up in these results.
4. **Key Watchpoints Going Into Next Quarter** — Shared risks & what flips sentiment next.
"""
    client = genai.Client(api_key=api_key)
    resp = client.models.generate_content(model=model_name, contents=prompt)
    return resp.text or "No response returned."


# ==============================================================================
# v1.7 HELPERS: CLEAN MARKDOWN + FOLLOW-UP PARSER + PROMISE RECONCILIATION
# ==============================================================================
def clean_ai_markdown(text: str) -> str:
    """Strip stray LaTeX wrappers and normalize list bullets for native Streamlit markdown."""
    import re as _re
    s = (text or "").strip()
    s = _re.sub(r"\$\\text\{([^}]*)\}\$", r"\1", s)
    s = _re.sub(r"^\*\s+", "- ", s, flags=_re.MULTILINE)
    s = s.replace("\n* **", "\n- **")
    return s.strip()


def split_body_and_followups(text: str) -> tuple[str, list[str]]:
    """Split Gemini output into clean markdown body and up to 3 FOLLOW_UP questions."""
    import re as _re
    raw = text or ""
    marker = "FOLLOW_UP_QUESTIONS:"
    if marker not in raw:
        return clean_ai_markdown(raw), []
    body, tail = raw.split(marker, 1)
    qs: list[str] = []
    for ln in tail.splitlines():
        ln = _re.sub(r"^[-*•0-9.)\s]+", "", ln.strip()).strip().strip('"')
        if len(ln) >= 10:
            qs.append(ln)
    return clean_ai_markdown(body), qs[:3]


def reconcile_promises_with_evidence(
    api_key: str,
    company_id: str,
    model_name: str = "gemini-3.5-flash-lite",
) -> dict[str, Any]:
    """Compare OPEN / ON_TRACK promises against newer saved filings and update statuses with proof."""
    from memory_store import get_management_promises, get_filing_deep_notes, update_promise_status
    proms = get_management_promises(company_id=company_id)
    open_p = [pr for pr in proms if str(pr.get("status", "OPEN")).upper() in ("OPEN", "ON_TRACK")]
    if not open_p:
        return {"updated": 0, "reason": "No OPEN or ON_TRACK promises found."}

    deep = get_filing_deep_notes(company_id=company_id)
    ev_ctx = build_terminal_context(company_id=company_id)
    deep_txt = "\n".join(
        f"[{r.get('quarter')}] {r.get('doc_type')} | {r.get('direction_tag')} | "
        f"P&L: {r.get('pnl_ebitda_pat_drivers','')} | BS: {r.get('bs_wc_cf_notes','')} | One-offs: {r.get('one_offs_accounting','')}"
        for r in deep[:10]
    )
    prom_txt = "\n".join(
        f"ID={pr.get('id')} | Logged={pr.get('quarter')} | Target={pr.get('target_date')} | "
        f"Status={pr.get('status')} | Promise={pr.get('promise')}"
        for pr in open_p[:25]
    )

    prompt = (
        f"You are an equity research auditor reconciling management promises for {company_id}.\n"
        f"Check EACH promise below against the ACTUAL reported results & newer filings.\n"
        f"Only mark DELIVERED if the target is explicitly achieved in a filing; DELAYED if missed/pushed back; "
        f"PIVOTED if changed; keep ON_TRACK or OPEN if still pending future quarters.\n"
        f"OPEN / ON_TRACK PROMISES:\n{prom_txt}\n\n"
        f"ACTUALS & NEWER FILING NOTES:\n{deep_txt}\n\n"
        f"TERMINAL CONTEXT:\n{ev_ctx[:3500]}\n\n"
        f"Return ONLY a JSON array (no markdown fences) of objects with keys: "
        f'{{"id": int, "new_status": "DELIVERED|ON_TRACK|DELAYED|PIVOTED|OPEN", "evidence": "short proof with [Quarter | Page X] or empty"}}.'
    )
    client = genai.Client(api_key=api_key)
    resp = client.models.generate_content(model=model_name, contents=prompt)
    import json as _json
    raw = (resp.text or "").strip()
    if "```" in raw:
        raw = raw.split("```")[1]
        if raw.lstrip().startswith("json"):
            raw = raw.lstrip()[4:]
    try:
        items = _json.loads(raw.strip())
    except Exception:
        return {"updated": 0, "reason": "Could not parse reconciliation JSON."}

    valid_st = {"DELIVERED", "ON_TRACK", "DELAYED", "PIVOTED", "OPEN"}
    updated = 0
    try:
        from solar_analytics_v192 import reconcile_promise_status_deterministic as _det_reconcile
    except Exception:
        _det_reconcile = None
    _prom_by_id = {pr.get("id"): pr for pr in open_p if isinstance(pr, dict)}
    for it in items if isinstance(items, list) else []:
        pid = it.get("id")
        nst = str(it.get("new_status", "")).upper()
        ev = str(it.get("evidence", "")).strip()
        if _det_reconcile is not None and isinstance(pid, int) and pid in _prom_by_id:
            _pr = _prom_by_id[pid]
            _det = _det_reconcile(str(_pr.get("promise") or ""), it.get("actual_value") or ev, fallback_status=nst)
            if _det in ("DELIVERED", "BEAT") and nst == "DELAYED":
                nst = "DELIVERED"
            elif _det == "MISSED" and nst in ("ON_TRACK", "OPEN"):
                nst = "DELAYED"
        if isinstance(pid, int) and nst in valid_st:
            update_promise_status(pid, nst, ev if ev else None)
            updated += 1
    return {"updated": updated}


def run_delta_pass(
    api_key: str,
    doc_id: str,
    company_id: str,
    period: str,
    model_name: str = "gemini-3.5-flash-lite",
) -> dict[str, Any]:
    """
    Targeted 'Find Missed Details' pass over cached FTS5 pages.
    Shows Gemini what was ALREADY extracted and explicitly allows returning [] so zero noise is fabricated.
    """
    from memory_store import get_doc_full_text_pages, insert_topic_entries, save_management_promises
    pages = get_doc_full_text_pages(doc_id)
    if not pages:
        return {"ok": False, "message": "No cached transcript pages found for this document.", "new_topics": 0, "new_promises": 0}

    existing_topics = [t for t in query_topic_entries(company_id=company_id) if t.get("doc_id") == doc_id]
    existing_proms = [p for p in get_management_promises(company_id=company_id) if p.get("doc_id") == doc_id]
    already_txt = "\n".join(
        [f"- [Topic] {t.get('category')}: {str(t.get('summary',''))[:140]}" for t in existing_topics[:25]]
        + [f"- [Promise] {str(p.get('promise',''))[:140]}" for p in existing_proms[:15]]
    ) or "(none yet)"

    doc_text = "\n\n".join(f"--- PAGE {p} ---\n{t[:4000]}" for p, t in pages)[:110000]
    prompt = f"""You are auditing an already-ingested solar filing for **{company_id} ({period})**.
ALREADY CAPTURED ITEMS (DO NOT REPEAT OR REPHRASE):
{already_txt}

TASK:
Scan the FULL cached document text below ONLY for genuinely **NEW, material** numbers, deadlines, risks, or commitments with exact `[Page X]` citations that are NOT already captured above.
- Do NOT invent filler or restate existing points.
- If nothing material was missed, return empty arrays `[]`.

Return ONLY valid JSON:
{{
  "new_topics": [
    {{"category": "one of the 12 rubric categories", "metric_basis": "ACTUAL or GUIDANCE", "period_type": "QUARTERLY or ANNUAL", "summary": "[Delta] ...", "key_numbers": "...", "citation": "[Page X]"}}
  ],
  "new_promises": [
    {{"promise": "[Delta] ...", "target_date": "...", "category": "Capacity/Capex/Margin/Export", "status": "OPEN", "citation": "[Page X]"}}
  ]
}}

DOCUMENT TEXT:
{doc_text}
"""
    client = genai.Client(api_key=api_key)
    resp = client.models.generate_content(
        model=model_name,
        contents=prompt,
        config=types.GenerateContentConfig(temperature=0.0),
    )
    parsed = _extract_json_block(resp.text or "{}")
    new_topics = parsed.get("new_topics") or []
    new_proms = parsed.get("new_promises") or []
    added_t = 0
    added_p = 0
    if new_topics:
        combined_t = existing_topics + new_topics
        insert_topic_entries(doc_id=doc_id, company_id=company_id, quarter=period, entries=combined_t)
        added_t = len(new_topics)
    if new_proms:
        combined_p = existing_proms + new_proms
        save_management_promises(doc_id=doc_id, company_id=company_id, quarter=period, promises=combined_p)
        added_p = len(new_proms)
    return {
        "ok": True,
        "new_topics": added_t,
        "new_promises": added_p,
        "message": (
            f"Delta Pass found **{added_t}** new material topic(s) and **{added_p}** new promise(s)."
            if (added_t or added_p)
            else "Nothing material missed — Pass 1 already covered this document cleanly!"
        ),
    }


def generate_cross_tab_diagnosis_note(
    api_key: str,
    company_id: str,
    period: str,
    model_name: str = "gemini-3.5-flash-lite",
) -> str:
    """Synthesizes Financials + Concall Narrative + Peer Median + Live Context into one structured diagnosis."""
    from memory_store import build_cross_tab_diagnosis
    diag = build_cross_tab_diagnosis(company_id, period)
    fin = diag.get("financials") or {}
    notes = diag.get("deep_notes") or []
    ctx = build_terminal_context(company_id=company_id)[:6000]

    prompt = f"""You are a senior Indian solar equity research analyst writing a crisp **Cross-Tab Diagnosis** for **{company_id} ({period})**.

PRE-COMPUTED 0%-AI JOIN:
- Company Momentum Tag: {diag['company_direction']}
- Peer Backdrop Signal: {diag['signal_label']} ({diag['peer_count']} peers: UP={diag['peer_direction_counts']['UP']}, FLAT={diag['peer_direction_counts']['FLAT']}, DOWN={diag['peer_direction_counts']['DOWN']})
- Peer Median EBITDA Margin %: {diag['peer_median_ebitda_pct']}
- Audited Financials ({fin.get('period','N/A')} | {fin.get('basis','N/A')} | Check: {fin.get('identity_status','N/A')}):
  Rev=₹{fin.get('revenue_cr')} Cr | RM%={fin.get('rm_pct_sales')}% | Op EBITDA=₹{fin.get('op_ebitda_cr')} Cr ({fin.get('ebitda_margin_pct')}%) | PAT=₹{fin.get('pat_cr')} Cr | Net Debt/EBITDA={fin.get('net_debt_ebitda')} | CFO/EBITDA={fin.get('cfo_ebitda_pct')}%
- Management Narrative Notes:
{chr(10).join(f"  * [{n.get('doc_type')}] {n.get('pnl_ebitda_pat_drivers','')}" for n in notes[:3]) or "  * None ingested yet."}

LIVE TERMINAL CONTEXT (Prices / Policy / Thesis):
{ctx}

Write 4 tight bullets (no fluff, plain English, cite [Company | Period | Doc | Page X] where available):
1. **Bottom Line (Company-Specific vs. Sector-Wide):** Explain clearly whether performance was driven by sector headwinds/tailwinds or execution.
2. **Numbers Cross-Check:** Verify whether management's concall explanation matches the actual reported financials (e.g., RM%, EBITDA%, cash conversion).
3. **Policy & Pricing Backdrop:** Tie in active DCR/global spreads or policy events (ALMM / PM-Surya Ghar / VGF).
4. **What Confirms Next Quarter:** 1-2 measurable KPIs to watch.
"""
    client = genai.Client(api_key=api_key)
    resp = client.models.generate_content(
        model=model_name,
        contents=prompt,
        config=types.GenerateContentConfig(temperature=0.1),
    )
    return clean_ai_markdown(resp.text or "")