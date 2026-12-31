"""
NSE Corporate Announcements PDF Fetcher (v1.4)
- Strict doc-type filtering (excludes audio/recording links for Concall Transcripts)
- Auto-matches Indian FY Quarter & FY filing windows:
    * Q1 FYxx -> filed Jul-Sep (xx-1)
    * Q2 FYxx -> filed Oct-Dec (xx-1)
    * Q3 FYxx -> filed Jan-Mar (xx)
    * Q4 FYxx -> filed Apr-Jun (xx)
    * Full Year FYxx -> filed Apr-Sep (xx)
- Gracefully falls back to manual upload for BSE-only tickers (e.g. INA.BO)
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import requests

NSE_HOME = "https://www.nseindia.com"
NSE_ANNC_API = "https://www.nseindia.com/api/corporate-announcements"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
    "Accept-Language": "en-US,en;q=0.9",
    "Referer": "https://www.nseindia.com/companies-listing/corporate-filings-announcements",
}

DOC_KEYWORDS = {
    "concall_transcript": ["transcript"],
    "reg33_result": ["financial results", "unaudited", "audited", "outcome of board meeting", "regulation 33", "reg 33"],
    "investor_presentation": ["presentation", "investor presentation", "earnings presentation", "investor deck"],
    "annual_report": ["annual report", "integrated report"],
}

DOC_EXCLUDES = {
    "concall_transcript": ["link of recording", "audio recording", "video recording", "intimation of schedule", "schedule of analyst"],
    "reg33_result": ["transcript", "link of recording"],
    "investor_presentation": ["link of recording", "audio recording"],
    "annual_report": ["link of recording"],
}


def _make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    try:
        s.get(NSE_HOME, timeout=10)
    except Exception:
        pass
    return s


def _parse_nse_date(dt_str: str) -> datetime | None:
    for fmt in ("%d-%b-%Y %H:%M:%S", "%d-%b-%Y", "%Y-%m-%d"):
        try:
            return datetime.strptime(dt_str.strip()[:20], fmt)
        except Exception:
            continue
    return None


def _matches_fy_quarter(dt: datetime | None, quarter: str | None, fy: str | None) -> bool:
    """Checks if an NSE filing date falls in the expected Indian FY quarter release window."""
    if not dt or not quarter or not fy:
        return False
    try:
        fy_end_year = 2000 + int(fy.upper().replace("FY", "").strip())
    except Exception:
        return False

    q = quarter.upper().strip()
    m, y = dt.month, dt.year
    if q == "Q1":
        # Q1 FY27 (Apr-Jun 2026) -> filed Jul-Sep 2026
        return y == fy_end_year - 1 and m in (7, 8, 9)
    if q == "Q2":
        # Q2 FY27 (Jul-Sep 2026) -> filed Oct-Dec 2026
        return y == fy_end_year - 1 and m in (10, 11, 12)
    if q == "Q3":
        # Q3 FY27 (Oct-Dec 2026) -> filed Jan-Mar 2027
        return y == fy_end_year and m in (1, 2, 3)
    if q == "Q4":
        # Q4 FY26 (Jan-Mar 2026) -> filed Apr-Jun 2026
        return y == fy_end_year and m in (4, 5, 6)
    if "FULL" in q:
        return y == fy_end_year and m in (4, 5, 6, 7, 8, 9)
    return False


def fetch_nse_announcements(
    symbol: str,
    doc_type: str = "concall_transcript",
    limit: int = 12,
    quarter: str | None = None,
    fy: str | None = None,
) -> tuple[list[dict[str, Any]], str | None]:
    """
    Returns (list_of_filings, error_message).
    Each filing has: date, date_iso, desc, subject, pdf_url, exact_match.
    Exact quarter/FY matches are sorted to the very top.
    """
    clean_sym = symbol.replace(".NS", "").replace(".BO", "").strip().upper()
    if symbol.endswith(".BO") or clean_sym == "INA":
        return [], "Insolation Energy (INA.BO) is BSE-only. NSE auto-fetch isn't available — please upload the PDF manually below."

    session = _make_session()
    try:
        resp = session.get(
            NSE_ANNC_API,
            params={"index": "equities", "symbol": clean_sym},
            timeout=12,
        )
        if resp.status_code != 200:
            return [], f"NSE returned HTTP {resp.status_code} (common on cloud IPs). Please upload the PDF manually below."
        items = resp.json()
        if not isinstance(items, list) or not items:
            return [], f"No announcements returned by NSE for {clean_sym}. Try uploading the PDF manually."
    except Exception as exc:
        return [], f"Could not reach NSE right now ({type(exc).__name__}). Use manual PDF upload below."

    keywords = DOC_KEYWORDS.get(doc_type, [])
    excludes = DOC_EXCLUDES.get(doc_type, [])
    exact_matches: list[dict[str, Any]] = []
    other_matches: list[dict[str, Any]] = []

    for it in items:
        att = it.get("attchmntFile") or ""
        if not att or not str(att).lower().endswith(".pdf"):
            continue
        desc = str(it.get("desc") or "")
        subj = str(it.get("attchmntText") or "")
        dt_str = str(it.get("an_dt") or it.get("exchdisstime") or "")
        blob = f"{desc} {subj}".lower()

        if any(ex in blob for ex in excludes):
            continue
        if keywords and not any(k in blob for k in keywords):
            continue

        dt_obj = _parse_nse_date(dt_str)
        is_exact = _matches_fy_quarter(dt_obj, quarter, fy)
        row = {
            "date": dt_str,
            "date_iso": dt_obj.strftime("%Y-%m-%d") if dt_obj else "",
            "desc": desc[:90],
            "subject": subj[:140],
            "pdf_url": att,
            "exact_match": is_exact,
        }
        if is_exact:
            exact_matches.append(row)
        else:
            other_matches.append(row)

    results = (exact_matches + other_matches)[:limit]
    if not results:
        return [], f"No {doc_type.replace('_', ' ')} PDFs found on NSE for {clean_sym}. Please upload the PDF manually below."
    return results, None


def download_nse_pdf(pdf_url: str) -> tuple[bytes | None, str | None]:
    session = _make_session()
    try:
        r = session.get(pdf_url, timeout=20)
        if r.status_code != 200 or len(r.content) < 500:
            return None, f"Failed to download PDF (HTTP {r.status_code}). Open the link in your browser and upload manually."
        return r.content, None
    except Exception as exc:
        return None, f"Download error ({type(exc).__name__}). Open the link in your browser and upload manually."
