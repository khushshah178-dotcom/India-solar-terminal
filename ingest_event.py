"""
Structured Ingestion, 10-Vertical Gap Scanner, Contradiction Checker & Belief Revision
India Solar Intelligence Terminal v1.1

Upgrades:
- Scans ALL 10 solar verticals (including subsidiaries like WESSPL, greenfield SPVs)
- Passes current capacity_gw.json row to Gemini to catch contradictions vs. site data
- Detects scanned/image-only PDFs (empty pypdf text) and passes raw PDF bytes directly to Gemini
- Writes proposed DB updates, contradictions, and suggested charts/metrics to data/pending_updates.json
- Strictly APPEND-ONLY updates to thesis_memory.json, research_claims.json, and changelog.json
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

from memory_store import index_document

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
THESIS_FILE = DATA_DIR / "thesis_memory.json"
CLAIMS_FILE = DATA_DIR / "research_claims.json"
CAPACITY_FILE = DATA_DIR / "capacity_gw.json"
PENDING_FILE = DATA_DIR / "pending_updates.json"
CHANGELOG_FILE = DATA_DIR / "changelog.json"
HISTORY_FILE = DATA_DIR / "capacity_history.jsonl"

IST = timezone(timedelta(hours=5, minutes=30))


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


def append_capacity_history(entity_id: str, field: str, old_val: Any, new_val: Any, source: str, event: str = "APPROVED_UPDATE") -> None:
    HISTORY_FILE.parent.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp_ist": _now_ist(),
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
    pending = _load_json(PENDING_FILE, {"schema_version": "1.1", "proposed_updates": [], "contradictions": [], "suggested_charts": []})
    pending["updated_at_ist"] = _now_ist()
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
    model_name: str = "gemini-2.5-flash",
) -> dict[str, Any]:
    """
    Indexes PDF into SQLite FTS5, checks 10 verticals (including subsidiaries),
    flags contradictions vs capacity_gw.json, updates thesis_memory.json append-only,
    and pushes proposals/contradictions/suggested charts to Data Inbox.
    """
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

    thesis_db = _load_json(THESIS_FILE, {"companies": {}})
    prior_thesis = thesis_db.get("companies", {}).get(company_id, {})
    current_cap_row = _get_company_capacity_row(company_id)

    claims_db = _load_json(CLAIMS_FILE, {"claims": []})
    active_claims = [c for c in claims_db.get("claims", []) if c.get("status") in ("Open", "Confirmed", None)][:20]

    prompt = f"""You are a senior Indian Solar Equity Research Analyst performing structured extraction,
10-vertical subsidiary capacity scanning, contradiction checking, and Bayesian belief revision.

Company: {company_name} ({company_id})
Period: {period}
Document Type: {doc_type}
Prior Thesis Memory (append-only state): {json.dumps(prior_thesis, ensure_ascii=False)}
Current Site Capacity Row (`data/capacity_gw.json`): {json.dumps(current_cap_row, ensure_ascii=False)}
Stored Solar Sector Research Claims to Cross-Check: {json.dumps(active_claims, ensure_ascii=False)}

Instructions:
1. Extract ONLY facts explicitly stated in the attached document. Use exact citations `[Page X]`.
2. Scan ALL 10 solar verticals (including subsidiaries, JVs, or SPVs like WESSPL etc.):
   Polysilicon, Ingot/Wafer, Solar Cell, Solar Module, BESS (GWh/MWh), Inverters, Transformers, Electrolyzers, EPC, IPP, Glass/EVA/Frames.
   Emit any new or changed capacity under `new_capacity_detected`.
3. Compare EVERY extracted number against `Current Site Capacity Row`. If the filing says a different GW/GWh/util/OB number, emit it in `contradictions_vs_site`.
4. Propose concrete DB field updates in `proposed_db_updates` (target_file = "capacity_gw.json", entity_id = "{company_id}").
5. Suggest up to 2 useful new charts or metrics for the terminal in `suggested_charts`.

Return STRICT JSON with this exact schema:
{{
  "executive_summary": "3-4 crisp bullets as a single string",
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
  ]
}}
"""

    client = genai.Client(api_key=api_key)
    if scanned_fallback:
        contents = [
            types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
            prompt,
        ]
    else:
        doc_text = "\n\n".join(f"--- PAGE {p} ---\n{t[:6000]}" for p, t in pages if t.strip())
        if len(doc_text) > 120000:
            doc_text = doc_text[:120000]
        contents = f"{prompt}\n\nDOCUMENT TEXT:\n{doc_text}"

    resp = client.models.generate_content(model=model_name, contents=contents)
    parsed = _extract_json_block(resp.text or "{}")

    # Append-only Thesis Memory Update
    comp_mem = thesis_db.setdefault("companies", {}).setdefault(company_id, {
        "company_name": company_name,
        "stance": "Neutral",
        "stance_change_log": [],
        "guidance_ledger": [],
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
    comp_mem.setdefault("ingested_docs", []).append({
        "doc_id": doc_id,
        "title": title,
        "period": period,
        "doc_type": doc_type,
        "pages": len(pages),
        "scanned_pdf_direct_mode": scanned_fallback,
        "ingested_at_ist": _now_ist(),
    })
    _save_json(THESIS_FILE, thesis_db)

    # Append-only Research Claim verification notes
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

    # Stage Data Inbox items
    proposals = []
    for p in parsed.get("proposed_db_updates") or []:
        proposals.append({
            "id": f"prop_{doc_id}_{len(proposals)+1}",
            "created_at_ist": _now_ist(),
            "status": "PENDING",
            **p,
        })
    for cap in parsed.get("new_capacity_detected") or []:
        if cap.get("field") and cap.get("new_value") is not None:
            proposals.append({
                "id": f"cap_{doc_id}_{len(proposals)+1}",
                "created_at_ist": _now_ist(),
                "status": "PENDING",
                "target_file": "capacity_gw.json",
                "entity_id": company_id,
                "field": cap["field"],
                "current_value": current_cap_row.get(cap["field"], "Not tracked"),
                "proposed_value": cap["new_value"],
                "citation": f"[{company_id} | {period} | {doc_type} | {cap.get('citation', '')}]",
                "note": f"NEW_CAPACITY_DETECTED ({cap.get('vertical', '')} / {cap.get('subsidiary_or_entity', '')})",
            })

    contradictions = [
        {"id": f"con_{doc_id}_{i+1}", "created_at_ist": _now_ist(), "entity_id": company_id, "source": f"{company_id} {period}", "status": "PENDING", **c}
        for i, c in enumerate(parsed.get("contradictions_vs_site") or [])
    ]
    charts = [
        {"id": f"cht_{doc_id}_{i+1}", "created_at_ist": _now_ist(), "status": "PENDING", **ch}
        for i, ch in enumerate(parsed.get("suggested_charts") or [])
    ]
    _append_pending(proposals, contradictions, charts)

    append_changelog(
        action="INGEST_COMPANY_DOC",
        target_file="thesis_memory.json + pending_updates.json",
        entity=company_id,
        summary=f"Ingested {period} {doc_type} ('{title}', {len(pages)}p). Staged {len(proposals)} proposals, {len(contradictions)} contradictions.",
    )

    return {
        "doc_id": doc_id,
        "pages": len(pages),
        "chunks_indexed": chunk_count,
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
    model_name: str = "gemini-2.5-flash",
) -> dict[str, Any]:
    """
    Indexes an India/Global solar research paper permanently into SQLite FTS5,
    appends structured claims to data/research_claims.json, and proposes new
    charts/DB updates into data/pending_updates.json.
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

    prompt = f"""You are a senior Indian Solar Sector Strategist reading a research report.
Title: {title}
Publisher: {publisher}
Date: {publish_date}

Extract key testable quantitative claims, data points, and recommended charts/tables that should be added to our India Solar Intelligence Terminal database. Cite `[Page X]`.

Return STRICT JSON:
{{
  "summary": "3-4 bullet executive digest",
  "claims": [
    {{
      "id": "SHORT_UNIQUE_ID",
      "claim": "Testable quantitative claim (e.g. India solar additions FY28E = 50 GW)",
      "metric": "e.g. demand_gw / cell_supply_gw / margin_pct / policy",
      "horizon": "e.g. FY27E / FY28E / 2030",
      "value": "...",
      "citation": "[Page X]"
    }}
  ],
  "suggested_charts": [
    {{"title": "...", "chart_type": "bar/line/waterfall/scatter/table", "why_useful": "...", "data_fields": "...", "source": "{publisher} ({publish_date})"}}
  ],
  "proposed_db_updates": [
    {{"target_file": "demand_supply_bridge.json or policy_events.json", "entity_id": "SECTOR", "field": "...", "current_value": "Check site", "proposed_value": "...", "citation": "[{publisher} | {publish_date} | p.X]"}}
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
        {"id": f"ppr_{doc_id}_{i+1}", "created_at_ist": _now_ist(), "status": "PENDING", **p}
        for i, p in enumerate(parsed.get("proposed_db_updates") or [])
    ]
    charts = [
        {"id": f"chp_{doc_id}_{i+1}", "created_at_ist": _now_ist(), "status": "PENDING", **ch}
        for i, ch in enumerate(parsed.get("suggested_charts") or [])
    ]
    _append_pending(proposals, [], charts)

    append_changelog(
        action="INGEST_RESEARCH_PAPER",
        target_file="research_claims.json + pending_updates.json",
        entity="SECTOR",
        summary=f"Ingested '{title}' ({publisher}, {publish_date}). Added {added} permanent claims & {len(charts)} chart suggestions.",
    )

    return {
        "doc_id": doc_id,
        "pages": len(pages),
        "chunks_indexed": chunk_count,
        "claims_added": added,
        "charts_suggested": len(charts),
        "summary": parsed.get("summary", ""),
    }
