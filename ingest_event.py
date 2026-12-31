"""
Event Ingestion & Stateful Belief-Revision Pipeline
Handles:
  1. Solar Concall / Reg 33 / Presentation PDFs -> extracts facts, guidance, quotes,
     updates thesis_memory.json, and recalls matching past research paper claims.
  2. Solar Research Papers (CRISIL/ICRA/IEA/BNEF/broker notes) -> extracts structured
     claims into permanent data/research_claims.json AND indexes full text into SQLite FTS5.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from memory_store import index_document, search_memory

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
THESIS_FILE = DATA_DIR / "thesis_memory.json"
CLAIMS_FILE = DATA_DIR / "research_claims.json"

DEFAULT_MODEL = "gemini-2.5-flash"


def _load_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _save_json(path: Path, obj: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, indent=2, ensure_ascii=False), encoding="utf-8")


def extract_pdf_pages(pdf_bytes: bytes) -> list[tuple[int, str]]:
    reader = PdfReader(io.BytesIO(pdf_bytes))
    pages: list[tuple[int, str]] = []
    for idx, page in enumerate(reader.pages, start=1):
        try:
            txt = page.extract_text() or ""
        except Exception:
            txt = ""
        pages.append((idx, txt))
    return pages


def _extract_json_block(raw: str) -> dict[str, Any]:
    raw = raw.strip()
    fence = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", raw, re.DOTALL)
    if fence:
        return json.loads(fence.group(1))
    start = raw.find("{")
    end = raw.rfind("}")
    if start != -1 and end != -1 and end > start:
        return json.loads(raw[start : end + 1])
    raise ValueError("Model did not return valid JSON.")


def _call_gemini(prompt: str, api_key: str, model: str = DEFAULT_MODEL) -> str:
    from google import genai

    client = genai.Client(api_key=api_key)
    resp = client.models.generate_content(model=model, contents=prompt)
    return resp.text or ""


def ingest_solar_paper(
    pdf_bytes: bytes,
    filename: str,
    title: str,
    source_org: str,
    pub_date: str,
    api_key: str | None = None,
    model: str = DEFAULT_MODEL,
) -> dict[str, Any]:
    """Permanently indexes a solar-sector research paper and extracts claims into research_claims.json."""
    api_key = api_key or os.getenv("GEMINI_API_KEY", "")
    pages = extract_pdf_pages(pdf_bytes)
    doc_id = "PAPER_" + hashlib.sha1(f"{filename}:{len(pdf_bytes)}".encode()).hexdigest()[:10].upper()
    chunks_indexed = index_document(
        doc_id=doc_id,
        doc_type="solar_research_paper",
        title=title or filename,
        pages=pages,
        company_id="SECTOR",
        period=pub_date or "UNKNOWN",
        source=source_org or filename,
    )

    claims_db = _load_json(CLAIMS_FILE, {"schema_version": "1.0", "papers": [], "claims": []})
    paper_entry = {
        "paper_id": doc_id,
        "title": title or filename,
        "source_org": source_org or "Unknown",
        "pub_date": pub_date or datetime.utcnow().strftime("%Y-%m-%d"),
        "filename": filename,
        "page_count": len(pages),
        "chunks_indexed": chunks_indexed,
        "ingested_at": datetime.utcnow().isoformat(timespec="seconds") + "Z",
    }

    extracted_claims: list[dict[str, Any]] = []
    summary = "Indexed into searchable memory. Add GEMINI_API_KEY to extract structured claims."
    if api_key:
        combined = "\n\n".join(f"[PAGE {p}]\n{t}" for p, t in pages)[:120000]
        prompt = f"""
You are an institutional Indian Solar sector research analyst.
Read this solar research paper and extract concrete, verifiable claims, forecasts, and assumptions.
Return STRICT JSON only with this exact schema:
{{
  "summary": "2-3 sentence executive summary of the paper",
  "topics": ["list of 3-6 tags e.g. cell_supply, almm, demand_fy28, us_tariffs, margins"],
  "claims": [
    {{
      "topic": "short snake_case tag",
      "metric": "exact metric name e.g. India Solar Addition GW or TOPCon EBITDA Margin %",
      "value_or_range": "exact value/range stated",
      "target_year": "e.g. FY27E or 2026",
      "claim_text": "concise factual claim",
      "page": 1,
      "verbatim_quote": "short exact quote from the text"
    }}
  ]
}}

DOCUMENT TITLE: {title or filename}
SOURCE: {source_org}
DATE: {pub_date}

TEXT:
{combined}
"""
        raw = _call_gemini(prompt, api_key=api_key, model=model)
        parsed = _extract_json_block(raw)
        summary = parsed.get("summary", summary)
        paper_entry["summary"] = summary
        paper_entry["topics"] = parsed.get("topics", [])
        for idx, c in enumerate(parsed.get("claims", []), start=1):
            c_obj = {
                "claim_id": f"{doc_id}_C{idx:02d}",
                "paper_id": doc_id,
                "paper_title": paper_entry["title"],
                "source_org": paper_entry["source_org"],
                "pub_date": paper_entry["pub_date"],
                "topic": c.get("topic", "general"),
                "metric": c.get("metric", ""),
                "value_or_range": c.get("value_or_range", ""),
                "target_year": c.get("target_year", ""),
                "claim_text": c.get("claim_text", ""),
                "page": c.get("page"),
                "verbatim_quote": c.get("verbatim_quote", ""),
                "status": "Open",
                "verification_notes": [],
            }
            extracted_claims.append(c_obj)

    # Dedupe paper entry & save
    claims_db["papers"] = [p for p in claims_db["papers"] if p["paper_id"] != doc_id] + [paper_entry]
    claims_db["claims"] = [c for c in claims_db["claims"] if c["paper_id"] != doc_id] + extracted_claims
    _save_json(CLAIMS_FILE, claims_db)

    return {
        "doc_id": doc_id,
        "chunks_indexed": chunks_indexed,
        "summary": summary,
        "claims_extracted": len(extracted_claims),
    }


def ingest_company_filing(
    pdf_bytes: bytes,
    filename: str,
    company_id: str,
    period: str,
    doc_type: str = "concall_transcript",
    api_key: str | None = None,
    model: str = DEFAULT_MODEL,
) -> dict[str, Any]:
    """
    Ingests a company concall / Reg 33 / presentation PDF, recalls matching past
    solar research paper claims, and runs stateful Belief Revision into thesis_memory.json.
    """
    api_key = api_key or os.getenv("GEMINI_API_KEY", "")
    pages = extract_pdf_pages(pdf_bytes)
    doc_id = f"{company_id}_{period}_{doc_type[:4].upper()}_" + hashlib.sha1(filename.encode()).hexdigest()[:6].upper()
    chunks_indexed = index_document(
        doc_id=doc_id,
        doc_type=doc_type,
        title=f"{company_id} {period} ({doc_type})",
        pages=pages,
        company_id=company_id,
        period=period,
        source=filename,
    )

    thesis_db = _load_json(
        THESIS_FILE,
        {"schema_version": "1.0", "last_updated": None, "sector_thesis": {}, "companies": {}, "stance_change_log": [], "guidance_ledger": []},
    )
    claims_db = _load_json(CLAIMS_FILE, {"schema_version": "1.0", "papers": [], "claims": []})

    if not api_key:
        return {
            "doc_id": doc_id,
            "chunks_indexed": chunks_indexed,
            "note": "Indexed permanently in SQLite FTS5. Provide GEMINI_API_KEY to run Belief Revision & Paper Cross-Check.",
        }

    # Recall existing company memory & relevant solar research paper claims
    prior_company_view = thesis_db.get("companies", {}).get(company_id, {})
    open_claims = claims_db.get("claims", [])[:25]
    combined = "\n\n".join(f"[PAGE {p}]\n{t}" for p, t in pages)[:110000]

    prompt = f"""
You are a senior Indian Solar buy-side analyst maintaining a living thesis memory.
Analyze this new document for {company_id} ({period}, {doc_type}).
Compare it against the company's PRIOR VIEW and the stored SOLAR RESEARCH PAPER CLAIMS below.

Return STRICT JSON only:
{{
  "quarter_summary": "3-4 bullet summary of what actually changed vs prior quarter",
  "key_numbers": {{
    "revenue_cr": null,
    "ebitda_cr": null,
    "ebitda_margin_pct": null,
    "order_book_gw_or_cr": null,
    "capacity_update": ""
  }},
  "guidance_items": [
    {{ "metric": "", "guided_value": "", "timeline": "", "page": 1, "quote": "" }}
  ],
  "red_flags": [
    {{ "flag": "", "severity": "LOW|MEDIUM|HIGH", "page": 1, "quote": "" }}
  ],
  "updated_stance": "Bullish|Constructive|Neutral|Cautious|Bearish",
  "conviction_0_to_10": 5,
  "stance_change_reason": "why stance stayed same or shifted",
  "cross_company_ripples": ["impact on named peers in Indian solar"],
  "paper_claim_checks": [
    {{
      "claim_id": "exact claim_id from list below",
      "new_status": "Open|Confirmed|Contradicted",
      "evidence_note": "short cited comparison"
    }}
  ]
}}

PRIOR VIEW FOR {company_id}:
{json.dumps(prior_company_view, indent=2)}

STORED SOLAR RESEARCH PAPER CLAIMS:
{json.dumps(open_claims, indent=2)}

NEW DOCUMENT TEXT:
{combined}
"""
    raw = _call_gemini(prompt, api_key=api_key, model=model)
    parsed = _extract_json_block(raw)

    now_iso = datetime.utcnow().isoformat(timespec="seconds") + "Z"
    old_stance = prior_company_view.get("stance", "Uninitialized")
    new_stance = parsed.get("updated_stance", old_stance)

    thesis_db["last_updated"] = now_iso
    thesis_db.setdefault("companies", {})[company_id] = {
        "latest_period": period,
        "latest_doc_id": doc_id,
        "stance": new_stance,
        "conviction_0_to_10": parsed.get("conviction_0_to_10"),
        "quarter_summary": parsed.get("quarter_summary", ""),
        "key_numbers": parsed.get("key_numbers", {}),
        "red_flags": parsed.get("red_flags", []),
        "cross_company_ripples": parsed.get("cross_company_ripples", []),
        "updated_at": now_iso,
    }
    thesis_db.setdefault("stance_change_log", []).insert(
        0,
        {
            "date": now_iso,
            "company_id": company_id,
            "period": period,
            "from_stance": old_stance,
            "to_stance": new_stance,
            "reason": parsed.get("stance_change_reason", ""),
            "doc_id": doc_id,
        },
    )
    for g in parsed.get("guidance_items", []):
        thesis_db.setdefault("guidance_ledger", []).append(
            {
                "company_id": company_id,
                "period_given": period,
                "doc_id": doc_id,
                **g,
            }
        )
    _save_json(THESIS_FILE, thesis_db)

    # Update recalled solar research paper claim statuses
    claim_map = {c["claim_id"]: c for c in claims_db.get("claims", [])}
    updated_claims = 0
    for chk in parsed.get("paper_claim_checks", []):
        cid = chk.get("claim_id")
        if cid in claim_map and chk.get("new_status") in {"Open", "Confirmed", "Contradicted"}:
            claim_map[cid]["status"] = chk["new_status"]
            claim_map[cid].setdefault("verification_notes", []).append(
                {
                    "date": now_iso,
                    "source": f"{company_id} {period}",
                    "note": chk.get("evidence_note", ""),
                }
            )
            updated_claims += 1
    if updated_claims:
        _save_json(CLAIMS_FILE, claims_db)

    return {
        "doc_id": doc_id,
        "chunks_indexed": chunks_indexed,
        "old_stance": old_stance,
        "new_stance": new_stance,
        "paper_claims_updated": updated_claims,
        "result": parsed,
    }
