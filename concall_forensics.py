"""
concall_forensics.py — Pure-Python Concall Forensics & 15-Topic Rubric Helpers (0% AI)

Computes:
  - Canonical 15-Topic rubric list
  - Deflection Rate % = count([DEFLECT]) / total_numeric_questions * 100
  - Tone Shift delta (1-10)
  - Say-Do Diff & [DROPPED] recurring topic detection across quarters
  - Hide empty [NR]/[NA] filter for clean UI display
"""
from __future__ import annotations

from typing import Any

RUBRIC_15_TOPICS: list[str] = [
    "1. Capacity & Commissioning (COD)",
    "2. Production, Volumes & Utilization",
    "3. Order Book & Pipeline",
    "4. Pricing, ASP & Realizations",
    "5. Margins & Cost Structure",
    "6. Capex & Funding",
    "7. Working Capital, Cash & Debt",
    "8. Exports, US Market & Tariffs",
    "9. Domestic Policy & Regulatory (ALMM/DCR/BCD)",
    "10. Technology Roadmap (TOPCon/HJT/BC)",
    "11. Subsidiaries, JVs & Backward Integration",
    "12. Customer Mix & Segment Diversification",
    "13. Guidance & Forward Targets",
    "14. Risks, Bottlenecks & Headwinds",
    "15. One-Offs, Litigation & Governance",
]


def _is_empty_card(card: dict[str, Any]) -> bool:
    tag = str(card.get("tag") or "").upper().strip()
    summary = str(card.get("summary") or card.get("text") or "").strip().upper()
    if tag in ("[NR]", "[NA]", "NR", "NA"):
        return True
    if not summary or summary in ("[NR]", "[NA]", "NR", "NA", "NOT DISCUSSED", "NOT REPORTED"):
        return True
    return False


def compute_deflection_rate(cards: list[dict[str, Any]], total_numeric_questions: int | None = None) -> dict[str, Any]:
    """Deflection Rate % = count([DEFLECT]) / total_numeric_questions * 100."""
    deflect_count = sum(1 for c in cards if "[DEFLECT]" in str(c.get("tag") or "").upper() or str(c.get("tag") or "").upper() == "DEFLECT")
    if total_numeric_questions is None or total_numeric_questions <= 0:
        qa_cards = [c for c in cards if "Q&A" in str(c.get("section") or "").upper() or "DEFLECT" in str(c.get("tag") or "").upper()]
        total_numeric_questions = max(len(qa_cards), deflect_count)
    if total_numeric_questions == 0:
        return {"deflect_count": deflect_count, "total_questions": 0, "rate_pct": 0.0}
    return {
        "deflect_count": deflect_count,
        "total_questions": total_numeric_questions,
        "rate_pct": round((deflect_count / total_numeric_questions) * 100.0, 1),
    }


def compute_tone_delta(prev_score: float | int | None, curr_score: float | int | None) -> dict[str, Any]:
    if prev_score is None or curr_score is None:
        return {"prev": prev_score, "curr": curr_score, "delta": None, "label": "Baseline"}
    d = round(float(curr_score) - float(prev_score), 1)
    if d >= 1.0:
        lbl = f"↑ +{d} (More confident)"
    elif d <= -1.0:
        lbl = f"↓ {d} (More cautious)"
    else:
        lbl = f"→ {d:+.1f} (Stable)"
    return {"prev": prev_score, "curr": curr_score, "delta": d, "label": lbl}


def compute_say_do_and_dropped(
    prev_cards: list[dict[str, Any]],
    curr_cards: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compare prior quarter cards vs current quarter to detect [DROPPED] topics and [REVISED] updates."""
    prev_active_topics = {
        str(c.get("topic") or "").strip()
        for c in prev_cards
        if not _is_empty_card(c) and c.get("topic")
    }
    curr_active_topics = {
        str(c.get("topic") or "").strip()
        for c in curr_cards
        if not _is_empty_card(c) and c.get("topic")
    }
    dropped_topics = sorted(prev_active_topics - curr_active_topics)
    revised_cards = [
        c for c in curr_cards
        if "REVISED" in str(c.get("tag") or "").upper()
    ]
    prev_guides = [
        c for c in prev_cards
        if "GUIDE" in str(c.get("tag") or "").upper() and not _is_empty_card(c)
    ]
    return {
        "dropped_topics": dropped_topics,
        "revised_cards": revised_cards,
        "prev_guide_count": len(prev_guides),
        "active_topic_count": len(curr_active_topics),
    }


def filter_cards_hide_empty(cards: list[dict[str, Any]], hide_empty: bool = True) -> list[dict[str, Any]]:
    if not hide_empty:
        return list(cards)
    return [c for c in cards if not _is_empty_card(c)]


def group_cards_by_topic(cards: list[dict[str, Any]], hide_empty: bool = True) -> dict[str, list[dict[str, Any]]]:
    grouped: dict[str, list[dict[str, Any]]] = {t: [] for t in RUBRIC_15_TOPICS}
    for c in cards:
        if hide_empty and _is_empty_card(c):
            continue
        t = str(c.get("topic") or "").strip()
        matched = next((rt for rt in RUBRIC_15_TOPICS if rt.lower() == t.lower() or rt.split(".")[0] == t.split(".")[0]), None)
        if matched:
            grouped[matched].append(c)
        elif t:
            grouped.setdefault(t, []).append(c)
    if hide_empty:
        grouped = {k: v for k, v in grouped.items() if v}
    return grouped
