"""
Canonical Indian FY Period Parsing & Sorting Helper (v1.6)
Single source of truth used by Tabs 5, 6, 8, memory_store.py, and ingest_event.py
so string sorting bugs like "Q4 FY25" > "Q2 FY27" can never happen.
"""
from __future__ import annotations

import re
from typing import Any


def parse_period_rank(period_str: str | None) -> tuple[int, int] | None:
    """
    Returns (fy_year_4digit, quarter_1_to_4) or None if unparseable.
    - 'Q1 FY25' -> (2025, 1)
    - 'Q4 FY26' -> (2026, 4)
    - 'FY26' / 'Full Year FY26' -> (2026, 4)
    """
    if not period_str:
        return None
    s = str(period_str).strip().upper()
    m_q = re.search(r"Q\s*([1-4])\s*(?:FY|F\.Y\.?)?\s*'?(\d{2,4})", s)
    if m_q:
        q = int(m_q.group(1))
        yr = int(m_q.group(2))
        if yr < 100:
            yr += 2000
        return (yr, q)
    m_fy = re.search(r"\bFY\s*'?(\d{2,4})\b", s)
    if m_fy:
        yr = int(m_fy.group(1))
        if yr < 100:
            yr += 2000
        return (yr, 4)
    return None


def sort_periods_desc(periods: list[str] | set[str]) -> list[str]:
    def _key(p: str) -> tuple[int, int, int, str]:
        rk = parse_period_rank(p)
        if rk is None:
            return (0, 0, 0, str(p))
        is_full_yr = 1 if ("Q" not in str(p).upper()) else 0
        return (1, rk[0] * 10 + rk[1], is_full_yr, str(p))
    return sorted(set(str(x).strip() for x in periods if str(x).strip()), key=_key, reverse=True)


def sort_rows_by_period_desc(rows: list[dict[str, Any]], key: str = "quarter") -> list[dict[str, Any]]:
    def _rkey(r: dict[str, Any]) -> tuple[int, int, str]:
        p = str(r.get(key) or r.get("period") or "")
        rk = parse_period_rank(p)
        if rk is None:
            return (0, 0, p)
        return (1, rk[0] * 10 + rk[1], p)
    return sorted(rows, key=_rkey, reverse=True)


def is_older_period(candidate: str | None, existing: str | None) -> bool:
    """
    Safely returns True ONLY when BOTH labels parse cleanly AND candidate < existing.
    If either label is ambiguous/malformed, returns False (never auto-archive).
    """
    rc = parse_period_rank(candidate)
    re_ = parse_period_rank(existing)
    if rc is None or re_ is None:
        return False
    return rc < re_


def period_matches_fy(period_str: str | None, fy_str: str | None) -> bool:
    """Returns True if period belongs to the selected FY (e.g., 'Q2 FY26' in 'FY26')."""
    if not fy_str or fy_str == "ALL":
        return True
    if str(fy_str).upper().startswith("FY"):
        rk_p = parse_period_rank(period_str)
        rk_f = parse_period_rank(fy_str)
        if rk_p is None or rk_f is None:
            return False
        return rk_p[0] == rk_f[0]
    return str(period_str).strip().upper() == str(fy_str).strip().upper()
