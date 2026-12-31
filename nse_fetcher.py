"""
NSE Corporate Announcements PDF Fetcher
Reuses a resilient session + cookie warm-up pattern (similar to Earnings Flash)
to list and download recent filing PDFs directly from NSE India.
Gracefully falls back to manual upload for BSE-only tickers (e.g. INA.BO) or
when NSE rate-limits cloud IPs.
"""

from __future__ import annotations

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
    "concall_transcript": ["transcript", "earnings call", "conference call", "concall"],
    "reg33_result": ["financial results", "unaudited", "audited", "outcome of board meeting", "regulation 33"],
    "investor_presentation": ["presentation", "investor presentation", "earnings presentation"],
    "annual_report": ["annual report", "integrated report"],
}


def _make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    try:
        s.get(NSE_HOME, timeout=10)
    except Exception:
        pass
    return s


def fetch_nse_announcements(
    symbol: str,
    doc_type: str = "concall_transcript",
    limit: int = 8,
) -> tuple[list[dict[str, Any]], str | None]:
    """
    Returns (list_of_filings, error_message).
    Each filing has: date, desc, subject, pdf_url.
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
    matched: list[dict[str, Any]] = []
    fallback: list[dict[str, Any]] = []

    for it in items:
        att = it.get("attchmntFile") or ""
        if not att or not str(att).lower().endswith(".pdf"):
            continue
        desc = str(it.get("desc") or "")
        subj = str(it.get("attchmntText") or "")
        dt = str(it.get("an_dt") or it.get("exchdisstime") or "")
        blob = f"{desc} {subj}".lower()
        row = {
            "date": dt,
            "desc": desc[:90],
            "subject": subj[:140],
            "pdf_url": att,
        }
        if any(k in blob for k in keywords):
            matched.append(row)
        else:
            fallback.append(row)

    results = (matched or fallback)[:limit]
    if not results:
        return [], f"No PDF filings found for {clean_sym} matching {doc_type}. Use manual upload below."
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
