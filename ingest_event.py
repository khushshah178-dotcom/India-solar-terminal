"""
Structured Ingestion, 12-Category Institutional Concall Rubric, Smart AR Filter & Belief Revision
India Solar Intelligence Terminal v1.4

Upgrades vs v1.3:
- Passes live `data/demand_supply_bridge.json` into `ingest_research_paper()` so Gemini
  flags exact Chart vs. Report contradictions for Tab 4's Overcapacity vs. Demand Bridge
- Strictly APPEND-ONLY updates to thesis_memory.json, research_claims.json, changelog.json
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

from google import genai
from google.genai import types
from pypdf import PdfReader

from memory_store import (
    index_document, insert_topic_entries,
    save_filing_deep_notes, save_management_promises,
    search_memory, query_topic_entries, get_filing_deep_notes, get_management_promises,
)

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
THESIS_FILE = DATA_DIR / "thesis_memory.json"
CLAIMS_FILE = DATA_DIR / "research_claims.json"
CAPACITY_FILE = DATA_DIR / "capacity_gw.json"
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
    reader = PdfReader(BytesIO(pdf_bytes))
    pages: list[tuple[int, str]] = []
    for i, page in enumerate(reader.pages, start=1):
        try:
            txt = page.extract_text() or ""
        except Exception:
            txt = ""
        pages.append((i, txt))
    return pages


def _select_relevant_ar_pages(pages: list[tuple[int, str]], max_pages: int = 18) -> list[tuple[int, str]]:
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
    cleaned = text.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*\})\s*```", cleaned, flags=re.DOTALL)
    if fence:
        cleaned = fence.group(1)
    else:
        brace = re.search(r"(\{.*\})", cleaned, flags=re.DOTALL)
        if brace:
            cleaned = brace.group(1)
    return json.loads(cleaned)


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
    scanned_fallback = total_chars < 300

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
        used_pages = _select_relevant_ar_pages(pages, max_pages=18)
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
  "direction_tag": "UP / FLAT / DOWN (based on EBITDA & earnings trajectory vs prior quarter/year)",
  "driver_tags": ["choose 2-5 short tags e.g. Volume, Pricing/ASP, Cell Cost, Product Mix, Export/Tariff, One-Off, Subsidy/PLI, Capex Ramp, Working Capital"],
  "pnl_ebitda_pat_drivers": "2-4 crisp sentences on WHY Revenue, EBITDA, EBITDA %, and PAT moved (explicitly noting anything outside the 12 boxes, with [Page X])",
  "bs_wc_cf_notes": "1-3 sentences on Balance Sheet, receivables, inventory, debt, CWIP, and CFO/cash flow shifts with [Page X]",
  "one_offs_accounting": "Any one-off gains/losses, warranty provisions, depreciation/accounting policy changes, or 'None disclosed'",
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

    resp = client.models.generate_content(model=model_name, contents=contents)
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
            "id": f"prop_{doc_id}_{len(proposals)+1}",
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
                "id": f"cap_{doc_id}_{len(proposals)+1}",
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
                "id": f"prc_{doc_id}_{len(proposals)+1}",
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

    contradictions = [
        {
            "id": f"con_{doc_id}_{i+1}",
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
            "id": f"cht_{doc_id}_{i+1}",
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
            "id": f"ppr_{doc_id}_{i+1}",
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
            "id": f"con_{doc_id}_{i+1}",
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
            "id": f"chp_{doc_id}_{i+1}",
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

def answer_concall_question(
    api_key: str,
    company_id: str,
    question: str,
    model_name: str = "gemini-3.5-flash-lite",
) -> str:
    """Grounded Q&A analyst over saved FTS5 full-page transcripts + deep notes + promises."""
    scope = None if company_id == "ALL" else company_id
    fts_hits = search_memory(question, company_id=scope, limit=10)
    topics = query_topic_entries(company_id=scope)[:24]
    deep_notes = get_filing_deep_notes(company_id=scope)[:8]
    promises = get_management_promises(company_id=scope)[:20]

    if not fts_hits and not topics and not deep_notes:
        return (
            f"No ingested filings found yet for **{company_id}** in `solar_memory.db`. "
            "Upload or auto-fetch at least one transcript / Reg 33 / Annual Report in Tab 5 first!"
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

    prompt = f"""You are a senior Indian Solar Buy-Side Equity Research Analyst answering a question STRICTLY from the user's saved filing archive below.

Scope: {company_id}
Question: {question}

Rules:
1. Ground every number and claim in the retrieved excerpts below. Cite inline as `[Company | Quarter | Document | Page X]`.
2. If the archive does not contain the answer, say clearly what is missing instead of guessing.
3. Be crisp, analytical, and concrete (explain P&L/EBITDA/PAT/BS/WC drivers, management tone shifts, delays, or peer divergence directly).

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
