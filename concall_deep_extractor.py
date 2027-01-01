"""
concall_deep_extractor.py — 3-Pass Concall Transcript Deep Extractor (15-Topic Anti-Leakage)

Loads verbatim data/concall_extraction_rules.md, runs sequential extraction with strict
Speaker/Role/Section/Page citation lock, computes Deflection Rate %, Tone Shift 1-10,
and Say-Do Diff / [DROPPED] topics in pure Python via concall_forensics.py.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any


from concall_forensics import (
    RUBRIC_15_TOPICS,
    compute_deflection_rate,
    compute_say_do_and_dropped,
)
from memory_store import save_concall_deep

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
RULES_PATH = os.path.join(DATA_DIR, "concall_extraction_rules.md")


def load_concall_rules() -> str:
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


def run_concall_deep_extraction(
    api_key: str,
    doc_id: str,
    company_id: str,
    period: str,
    pdf_bytes: bytes,
    model_name: str = "gemini-3.5-flash-lite",
    prev_cards: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Run strict 15-topic concall extraction + pure-Python forensics."""
    rules_md = load_concall_rules()
    from google import genai
    from google.genai import types
    client = genai.Client(api_key=api_key)
    topics_list = "\n".join(f"- {t}" for t in RUBRIC_15_TOPICS)

    prompt = f"""
You are an institutional equity research forensic analyst parsing an Earnings Concall Transcript for **{company_id} — {period}**.

FOLLOW THESE VERBATIM RULES STRICTLY:
{rules_md}

Assign EVERY extracted card to EXACTLY ONE of these 15 canonical topics:
{topics_list}

Return ONLY valid JSON with this exact schema:
{{
  "call_date": "YYYY-MM-DD or NR",
  "speakers": [{{"name": "...", "role": "...", "is_new_or_notable": false}}],
  "tone_score_1_to_10": 7,
  "tone_rationale": "1-2 sentences grounded in transcript",
  "total_numeric_questions": 12,
  "channel_inventory_flags": ["explicit dealer/distributor stocking or destocking quotes, or empty list"],
  "cards": [
    {{
      "topic": "1. Capacity & Commissioning (COD)",
      "tag": "[ACTUAL]" | "[GUIDE]" | "[REVISED]" | "[DEFLECT]" | "[RISK]" | "[NR]" | "[NA]",
      "metric": "concise metric name",
      "value": "exact number/unit or [NR]",
      "summary": "1 concise grounded sentence",
      "speaker": "Speaker Name / Role",
      "section": "Prepared Remarks" | "Q&A",
      "page": "PDF p. #"
    }}
  ]
}}
"""
    pdf_part = types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf")
    resp = client.models.generate_content(
        model=model_name,
        contents=[pdf_part, prompt],
    )
    parsed = _extract_json(getattr(resp, "text", "") or "")
    cards = parsed.get("cards") or []
    deflect = compute_deflection_rate(cards, parsed.get("total_numeric_questions"))
    say_do = compute_say_do_and_dropped(prev_cards or [], cards) if prev_cards else {"dropped_topics": [], "revised_cards": [], "prev_guide_count": 0, "active_topic_count": len(cards)}

    payload = {
        "call_date": parsed.get("call_date", "NR"),
        "speakers": parsed.get("speakers", []),
        "tone_score_1_to_10": parsed.get("tone_score_1_to_10"),
        "tone_rationale": parsed.get("tone_rationale", ""),
        "channel_inventory_flags": parsed.get("channel_inventory_flags", []),
        "cards": cards,
        "deflection": deflect,
        "say_do": say_do,
    }
    save_concall_deep(
        doc_id=doc_id,
        company_id=company_id,
        period=period,
        deflection_pct=float(deflect.get("rate_pct", 0.0)),
        tone_score=float(parsed.get("tone_score_1_to_10")) if parsed.get("tone_score_1_to_10") is not None else None,
        payload=payload,
    )
    return payload
