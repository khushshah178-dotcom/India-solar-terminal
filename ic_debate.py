"""
Multi-Agent Investment Committee (Bull / Bear / CIO) & Grounded Sector Copilot
Reads ONLY from the verified local JSON memory + SQLite FTS5 transcript/paper store.
Every factual claim is required to carry a [Source | Period | Page] citation.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from memory_store import search_memory
from ingest_event import build_terminal_context

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"

DEFAULT_MODEL = "gemini-2.5-flash"


def _load_json(name: str, default: Any) -> Any:
    p = DATA_DIR / name
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else default


def _build_evidence_pack(query: str, company_id: str = "ALL", max_chunks: int = 8) -> dict[str, Any]:
    prices = _load_json("prices_daily.json", {})
    capacity = _load_json("capacity_gw.json", {})
    policy = _load_json("policy_events.json", [])
    thesis = _load_json("thesis_memory.json", {})
    claims = _load_json("research_claims.json", {"claims": []})
    chunks = search_memory(query, company_id=company_id, limit=max_chunks)

    return {
        "solar_index_stats": prices.get("solar_index_stats", {}),
        "capacity_snapshot": capacity,
        "recent_policy_events": policy[-5:],
        "thesis_memory": thesis.get("companies", {}) if company_id == "ALL" else {company_id: thesis.get("companies", {}).get(company_id, {})},
        "recalled_research_paper_claims": claims.get("claims", [])[:15],
        "retrieved_transcript_and_paper_chunks": [
            {
                "doc_id": c["doc_id"],
                "doc_type": c["doc_type"],
                "company_id": c["company_id"],
                "period": c["period"],
                "page": c["page_num"],
                "excerpt": c["content"][:900],
            }
            for c in chunks
        ],
    }


def _call_gemini(prompt: str, api_key: str, model: str = DEFAULT_MODEL) -> str:
    from google import genai

    client = genai.Client(api_key=api_key)
    resp = client.models.generate_content(model=model, contents=prompt)
    return resp.text or ""


def ask_copilot(question: str, company_id: str = "ALL", api_key: str | None = None, model: str = DEFAULT_MODEL) -> str:
    api_key = api_key or os.getenv("GEMINI_API_KEY", "")
    if not api_key:
        return "Add your `GEMINI_API_KEY` in the sidebar or Streamlit Secrets to run the grounded Sector Copilot."
    pack = _build_evidence_pack(question, company_id=company_id)
    prompt = f"""
You are the Grounded India Solar Sector Copilot.
Answer the user's question STRICTLY using the EVIDENCE PACK below.
- Do NOT invent numbers, dates, or forecasts missing from the pack.
- Cite every key claim inline as [Source | Period | Page] or [JSON table name].
- If the evidence pack lacks the answer, say exactly what filing/paper needs to be uploaded.

QUESTION: {question}

EVIDENCE PACK:
{json.dumps(pack, indent=2, ensure_ascii=False)[:90000]}
"""
    return _call_gemini(prompt, api_key=api_key, model=model)


def run_ic_debate(topic: str, company_id: str = "ALL", api_key: str | None = None, model: str = DEFAULT_MODEL) -> dict[str, str]:
    """Runs a 3-role Investment Committee debate: Bull Analyst -> Bear/Forensic Analyst -> CIO Synthesizer."""
    api_key = api_key or os.getenv("GEMINI_API_KEY", "")
    if not api_key:
        msg = "Add your `GEMINI_API_KEY` in the sidebar or Streamlit Secrets to run the Bull / Bear / CIO debate."
        return {"bull": msg, "bear": msg, "cio": msg}

    pack = _build_evidence_pack(topic, company_id=company_id, max_chunks=10)
    pack_str = json.dumps(pack, indent=2, ensure_ascii=False)[:85000]

    bull_prompt = f"""
You are the BULL / GROWTH ANALYST on an Indian Solar Investment Committee.
Build the strongest evidence-backed bull case for: "{topic}".
Focus on order book visibility, DCR/ALMM moat, integration ramp, policy tailwinds, and valuation support.
Cite every point strictly from the Evidence Pack. Keep it crisp (4-6 bullets, max 220 words).

EVIDENCE PACK:
{pack_str}
"""
    bull_memo = _call_gemini(bull_prompt, api_key=api_key, model=model)

    bear_prompt = f"""
You are the BEAR / FORENSIC ANALYST on an Indian Solar Investment Committee.
Attack the thesis for: "{topic}".
Focus on overcapacity glut risk, margin compression, export/tariff exposure, working capital/CWIP/pledge red flags, and contradicted research paper claims.
Cite every point strictly from the Evidence Pack. Keep it crisp (4-6 bullets, max 220 words).

EVIDENCE PACK:
{pack_str}
"""
    bear_memo = _call_gemini(bear_prompt, api_key=api_key, model=model)

    cio_prompt = f"""
You are the CIO / SYNTHESIZER on an Indian Solar Investment Committee.
Weigh the Bull and Bear memos against the Evidence Pack for: "{topic}".
Output:
1. **Stance & Conviction (0–10)**
2. **Core Decision Rationale** (2-3 sentences weighing risk/reward & evidence)
3. **Top 2 Things That Would Change My Mind**
4. **Data Gaps to Verify Next**
Keep it direct, honest, and cited. Do not hedge endlessly.

BULL MEMO:
{bull_memo}

BEAR MEMO:
{bear_memo}

EVIDENCE PACK:
{pack_str[:30000]}
"""
    cio_memo = _call_gemini(cio_prompt, api_key=api_key, model=model)
    return {"bull": bull_memo, "bear": bear_memo, "cio": cio_memo}
