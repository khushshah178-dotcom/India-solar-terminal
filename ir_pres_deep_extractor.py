"""
ir_pres_deep_extractor.py — 3-Pass Investor Presentation Vision Extractor (Priority Rank 3)

Loads verbatim data/ir_pres_extraction_rules.md:
  - Pass 1: Triage slides into EXTRACT vs SKIP
  - Pass 2: Slice EXTRACT slides into a compact mini-PDF via pypdf -> Gemini Vision AI
  - Pass 3: Detect [DROPPED-SLIDE] topics vs prior quarter & stage plant updates to Tab 9
"""
from __future__ import annotations

import io
import json
import os
import re
from typing import Any

from pypdf import PdfReader, PdfWriter

from memory_store import save_ir_pres_deep

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
RULES_PATH = os.path.join(DATA_DIR, "ir_pres_extraction_rules.md")

SKIP_KEYWORDS = (
    "safe harbor", "disclaimer", "thank you", "q&a", "table of contents",
    "csr", "board of directors", "leadership team", "awards &", "accolades",
)
EXTRACT_KEYWORDS = (
    "financial", "revenue", "ebitda", "margin", "capacity", "expansion",
    "order book", "backlog", "mix", "export", "domestic", "dcr", "utiliz",
    "debt", "working capital", "guidance", "roadmap", "plant", "manufacturing",
    "segment", "kpi", "highlights", "quarterly", "bridge", "waterfall",
)


def load_ir_rules() -> str:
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


def triage_and_slice_ir_pdf(pdf_bytes: bytes, max_slides: int = 18) -> tuple[bytes, list[int], list[int]]:
    """
    Classify slides into EXTRACT vs SKIP using title/text heuristics.
    Returns (mini_pdf_bytes, extracted_1based_slide_nums, skipped_1based_slide_nums).
    """
    reader = PdfReader(io.BytesIO(pdf_bytes))
    extract_idx: list[int] = []
    skip_idx: list[int] = []

    for i, page in enumerate(reader.pages):
        txt = (page.extract_text() or "").lower()
        # Keep pages with very low text (likely chart/infographic slides!)
        if len(txt.strip()) < 60:
            extract_idx.append(i)
            continue
        if any(sk in txt for sk in SKIP_KEYWORDS) and not any(ek in txt for ek in EXTRACT_KEYWORDS):
            skip_idx.append(i)
            continue
        if any(ek in txt for ek in EXTRACT_KEYWORDS):
            extract_idx.append(i)
        else:
            skip_idx.append(i)

    # Fallback if heuristic was too strict
    if not extract_idx:
        extract_idx = list(range(min(len(reader.pages), max_slides)))
        skip_idx = list(range(len(extract_idx), len(reader.pages)))

    selected = extract_idx[:max_slides]
    writer = PdfWriter()
    for idx in selected:
        writer.add_page(reader.pages[idx])
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue(), [i + 1 for i in selected], [i + 1 for i in skip_idx]


def detect_dropped_slides(prev_topics: list[str], curr_topics: list[str]) -> list[str]:
    prev_set = {t.strip().lower() for t in prev_topics if t and t.strip()}
    curr_set = {t.strip().lower() for t in curr_topics if t and t.strip()}
    return sorted(t for t in prev_set if t not in curr_set)


def run_ir_pres_deep_extraction(
    api_key: str,
    doc_id: str,
    company_id: str,
    period: str,
    pdf_bytes: bytes,
    model_name: str = "gemini-3.5-flash-lite",
    prev_slide_topics: list[str] | None = None,
) -> dict[str, Any]:
    """Run slide triage -> pypdf mini-PDF slice -> Gemini Vision extraction."""
    rules_md = load_ir_rules()
    mini_pdf, extracted_slides, skipped_slides = triage_and_slice_ir_pdf(pdf_bytes)

    from google import genai
    from google.genai import types
    client = genai.Client(api_key=api_key)
    prompt = f"""
You are parsing a sliced Investor Presentation PDF (selected data slides: {extracted_slides}) for **{company_id} — {period}**.

FOLLOW THESE VERBATIM RULES STRICTLY:
{rules_md}

Read ALL pie charts, bar graphs, waterfall bridges, and map icons visually. Never guess unlabeled pie slices.
Return ONLY valid JSON:
{{
  "slide_topics": ["recurring metric/slide titles covered in this deck"],
  "cards": [
    {{
      "topic": "Capacity Map / Order Book / Mix / Adjusted EBITDA / Guidance / Retail KPIs",
      "tag": "[ACTUAL]" | "[CHART-READ]" | "[APPROX]" | "[ADJ-METRIC]" | "[GUIDE]" | "[REVISED]" | "[NR]" | "[NA]",
      "metric": "metric name",
      "value": "exact value + unit or [NR]",
      "summary": "1 concise sentence",
      "slide_num": "Slide #"
    }}
  ],
  "plant_status_updates": [
    {{
      "plant_or_location": "name/state",
      "capacity_gw": number or null,
      "stage": "Operational / Under Construction / Announced",
      "cod": "Q#FY## or NR",
      "slide_num": "Slide #"
    }}
  ]
}}
"""
    pdf_part = types.Part.from_bytes(data=mini_pdf, mime_type="application/pdf")
    resp = client.models.generate_content(
        model=model_name,
        contents=[pdf_part, prompt],
    )
    parsed = _extract_json(getattr(resp, "text", "") or "")
    curr_topics = parsed.get("slide_topics") or []
    dropped = detect_dropped_slides(prev_slide_topics or [], curr_topics)

    payload = {
        "extracted_slides": extracted_slides,
        "skipped_slides": skipped_slides,
        "slide_topics": curr_topics,
        "dropped_slides": dropped,
        "cards": parsed.get("cards", []),
        "plant_status_updates": parsed.get("plant_status_updates", []),
    }
    save_ir_pres_deep(
        doc_id=doc_id,
        company_id=company_id,
        period=period,
        payload=payload,
    )
    return payload
