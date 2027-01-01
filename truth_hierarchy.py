"""
truth_hierarchy.py — Pure-Python Truth Hierarchy & Variance Auto-Flag Engine (0% AI)

Priority order (lower = more authoritative):
  Audited Annual Report (1) > Reg 33 Results (2) > Investor Presentation (3) > Concall Transcript (4)

Thresholds:
  - Margin / % metrics: |Gap| > 100 bps (1.0 percentage point)
  - Absolute metrics (₹ Cr, GW, MWp, Order Book, Capex): |Gap| > 5%
  - Project COD / Commissioning dates: slippage > 1 month or quarter shift
"""
from __future__ import annotations

import re
from typing import Any

PRIORITY_RANK: dict[str, int] = {
    "annual_report": 1,
    "ar": 1,
    "audited_ar": 1,
    "reg33_result": 2,
    "reg33": 2,
    "investor_presentation": 3,
    "ir_presentation": 3,
    "ir_pres": 3,
    "concall": 4,
    "concall_transcript": 4,
    "transcript": 4,
}

SOURCE_LABELS: dict[int, str] = {
    1: "Audited AR",
    2: "Reg 33 PDF",
    3: "Investor Pres.",
    4: "Concall",
}

MARGIN_BPS_THRESHOLD = 100.0   # 1.0 percentage point
ABS_PCT_THRESHOLD = 5.0        # 5%
COD_MONTH_THRESHOLD = 1        # > 1 month


def get_priority_rank(doc_type: str) -> int:
    key = str(doc_type or "").strip().lower().replace(" ", "_")
    return PRIORITY_RANK.get(key, 99)


def get_source_label(doc_type_or_rank: str | int) -> str:
    rank = doc_type_or_rank if isinstance(doc_type_or_rank, int) else get_priority_rank(doc_type_or_rank)
    return SOURCE_LABELS.get(rank, str(doc_type_or_rank))


def _parse_quarter_index(label: str) -> int | None:
    """Convert e.g. 'Q4FY27' / 'Q2 FY26' / 'Q1FY28' into monotonic integer."""
    if not label:
        return None
    s = str(label).upper().replace(" ", "")
    m = re.search(r"Q([1-4])FY(\d{2,4})", s)
    if m:
        q = int(m.group(1))
        fy = int(m.group(2))
        if fy < 100:
            fy += 2000
        return fy * 4 + q
    return None


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    if isinstance(val, (int, float)):
        return float(val)
    s = str(val).replace(",", "").replace("₹", "").replace("%", "").strip()
    if not s or s.upper() in ("NR", "NA", "[NR]", "[NA]", "N/A", "-"):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def format_variance_badge(
    gap_text: str,
    lower_source: str,
    lower_val_text: str,
    official_source: str,
    official_val_text: str,
    driver_note: str = "",
) -> str:
    reason = driver_note.strip() if driver_note and driver_note.strip() else "Unexplained — verify"
    return (
        f"⚠️ Verbal vs. Audited Gap: {gap_text} "
        f"({lower_source}: {lower_val_text} vs. {official_source}: {official_val_text} "
        f"— likely driver: {reason})"
    )


def check_numeric_variance(
    official_val: Any,
    official_source: str,
    lower_val: Any,
    lower_source: str,
    metric_kind: str = "absolute",
    driver_note: str = "",
) -> dict[str, Any] | None:
    """
    Compare lower-priority value vs official value.
    metric_kind: 'margin' (percentage points, threshold 1.0% / 100 bps) or 'absolute' (5%).
    Returns dict with flag details if threshold breached, else None.
    """
    off = _to_float(official_val)
    low = _to_float(lower_val)
    if off is None or low is None:
        return None

    off_label = get_source_label(official_source)
    low_label = get_source_label(lower_source)

    if metric_kind == "margin":
        diff_pp = low - off
        diff_bps = diff_pp * 100.0
        if abs(diff_bps) > MARGIN_BPS_THRESHOLD:
            sign = "+" if diff_bps > 0 else ""
            gap_text = f"{sign}{diff_bps:.0f} bps"
            return {
                "flagged": True,
                "metric_kind": "margin",
                "diff_bps": round(diff_bps, 1),
                "gap_text": gap_text,
                "lower_source": low_label,
                "lower_val": low,
                "official_source": off_label,
                "official_val": off,
                "badge": format_variance_badge(
                    gap_text, low_label, f"{low:.2f}%", off_label, f"{off:.2f}%", driver_note
                ),
            }
        return None

    # Absolute metric (% difference)
    if abs(off) < 1e-9:
        return None
    diff_pct = (low - off) / abs(off) * 100.0
    if abs(diff_pct) > ABS_PCT_THRESHOLD:
        sign = "+" if diff_pct > 0 else ""
        gap_text = f"{sign}{diff_pct:.1f}%"
        return {
            "flagged": True,
            "metric_kind": "absolute",
            "diff_pct": round(diff_pct, 2),
            "gap_text": gap_text,
            "lower_source": low_label,
            "lower_val": low,
            "official_source": off_label,
            "official_val": off,
            "badge": format_variance_badge(
                gap_text, low_label, f"{low:,.2f}", off_label, f"{off:,.2f}", driver_note
            ),
        }
    return None


def check_cod_slippage(
    old_cod: str,
    old_source: str,
    new_cod: str,
    new_source: str,
    driver_note: str = "",
) -> dict[str, Any] | None:
    """Flag COD slippage if quarter shifts."""
    q_old = _parse_quarter_index(old_cod)
    q_new = _parse_quarter_index(new_cod)
    if q_old is None or q_new is None:
        return None
    q_diff = q_new - q_old
    if abs(q_diff) >= 1:
        months = q_diff * 3
        sign = "+" if months > 0 else ""
        gap_text = f"{sign}{months} mo ({q_diff:+d}Q)"
        return {
            "flagged": True,
            "metric_kind": "cod",
            "quarter_shift": q_diff,
            "gap_text": gap_text,
            "badge": format_variance_badge(
                gap_text,
                get_source_label(new_source),
                str(new_cod),
                get_source_label(old_source),
                str(old_cod),
                driver_note,
            ),
        }
    return None


def resolve_official_metric(
    records: list[dict[str, Any]],
    metric_kind: str = "absolute",
) -> dict[str, Any]:
    """
    Given multiple source records for the SAME (company_id, period, metric_name):
      each record: {"doc_type": ..., "value": ..., "citation": ..., "driver_note": ...}
    Returns:
      {
        "official": {... , "is_official": True, "priority_rank": int} | None,
        "superseded": [{..., "is_official": False, "priority_rank": int}, ...],
        "flags": [badge_str, ...],
      }
    """
    enriched = []
    for r in records:
        val = r.get("value")
        if val is None or str(val).strip().upper() in ("", "NR", "NA", "[NR]", "[NA]"):
            continue
        item = dict(r)
        rank = get_priority_rank(str(r.get("doc_type", "")))
        item["priority_rank"] = rank
        item["source_label"] = get_source_label(rank)
        enriched.append(item)

    if not enriched:
        return {"official": None, "superseded": [], "flags": []}

    enriched.sort(key=lambda x: (x["priority_rank"], str(x.get("filing_date_time") or "")))
    official = dict(enriched[0])
    official["is_official"] = True

    superseded = []
    flags = []
    for lower in enriched[1:]:
        low_copy = dict(lower)
        low_copy["is_official"] = False
        superseded.append(low_copy)
        chk = check_numeric_variance(
            official_val=official.get("value"),
            official_source=official["source_label"],
            lower_val=low_copy.get("value"),
            lower_source=low_copy["source_label"],
            metric_kind=metric_kind,
            driver_note=str(low_copy.get("driver_note") or ""),
        )
        if chk and chk.get("flagged"):
            low_copy["variance_flag"] = chk
            flags.append(chk["badge"])

    return {"official": official, "superseded": superseded, "flags": flags}
