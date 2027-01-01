"""
NSE Corporate Announcements PDF Fetcher & Document Gatekeeper (v1.8)
- Strict doc-type filtering (hard-rejects BRSR, Sustainability, AGM Notice, Corrigendum for Annual Reports)
- FY-only matching for Annual Reports (no Q1-Q4 loop)
- Indian FY Quarter filing windows for Concalls, Presentations & Reg 33 Results
- Pre-ingestion PDF validator (validate_pdf_document): blocks wrong PDFs & flags scanned/standalone-only docs
- Gracefully falls back to manual upload for BSE-only tickers (e.g. INA.BO)
"""

from __future__ import annotations

import io
import re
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
    "concall_transcript": ["transcript", "earnings call transcript", "conference call transcript"],
    "reg33_result": ["financial results", "unaudited", "audited", "regulation 33", "reg 33", "outcome of board meeting"],
    "investor_presentation": ["presentation", "investor presentation", "earnings presentation", "investor deck"],
    "annual_report": ["annual report", "integrated report", "integrated annual report"],
}

DOC_EXCLUDES = {
    "concall_transcript": [
        "link of recording", "audio recording", "video recording",
        "intimation of schedule", "schedule of analyst", "outcome of board meeting",
        "notice of", "postal ballot", "brsr",
    ],
    "reg33_result": [
        "transcript", "link of recording", "audio recording", "video recording",
        "investor presentation", "earnings presentation", "brsr",
        "agm notice", "postal ballot", "corrigendum", "intimation of schedule",
    ],
    "investor_presentation": [
        "link of recording", "audio recording", "video recording",
        "transcript", "brsr", "agm notice", "postal ballot",
    ],
    "annual_report": [
        "brsr", "business responsibility", "sustainability report",
        "esg report", "agm notice", "notice of annual general", "notice of agm",
        "postal ballot", "corrigendum", "scrutinizer", "voting results",
        "link of recording", "audio recording", "video recording",
        "investor presentation", "earnings presentation", "transcript",
        "intimation of schedule", "newspaper publication", "book closure",
    ],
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


def _matches_fy_quarter(
    dt: datetime | None,
    quarter: str | None,
    fy: str | None,
    doc_type: str = "concall_transcript",
) -> bool:
    """Checks if an NSE filing date falls in the expected Indian FY window."""
    if not dt or not fy:
        return False
    try:
        fy_end_year = 2000 + int(str(fy).upper().replace("FY", "").strip())
    except Exception:
        return False

    m, y = dt.month, dt.year
    q = (quarter or "").upper().strip()

    # Annual Reports are released once a year, typically Apr–Sep after FY end (occasionally Oct)
    if doc_type == "annual_report" or not q or "FULL" in q or q == "FY":
        return y == fy_end_year and m in (4, 5, 6, 7, 8, 9, 10)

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
    return False


def validate_pdf_document(
    pdf_bytes: bytes,
    doc_type: str,
    title: str = "",
    expected_fy: str | None = None,
    min_ar_pages: int = 50,
) -> dict[str, Any]:
    """
    Strict pre-ingestion gatekeeper (0% AI).
    Blocks wrong PDFs (e.g. BRSR / AGM Notice uploaded or fetched as Annual Report)
    and surfaces clear warnings (scanned PDF, standalone-only, FY mismatch).
    """
    result: dict[str, Any] = {
        "ok": True,
        "status": "PASS",
        "page_count": 0,
        "text_chars": 0,
        "is_scanned": False,
        "has_consolidated": False,
        "warnings": [],
        "error": None,
    }
    title_l = (title or "").lower()

    # Filename check for BRSR / AGM Notice on annual_report
    if doc_type == "annual_report":
        for bad_kw in ("brsr", "business responsibility", "sustainability", "agm_notice", "agm notice", "postal_ballot"):
            if bad_kw in title_l:
                result["ok"] = False
                result["status"] = "BLOCK"
                result["error"] = f"Rejected: Filename looks like '{bad_kw.upper()}', not a full Annual Report."
                return result

    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(pdf_bytes))
        n_pages = len(reader.pages)
        result["page_count"] = n_pages
    except Exception as exc:
        result["ok"] = False
        result["status"] = "BLOCK"
        result["error"] = f"Could not read PDF file ({type(exc).__name__})."
        return result

    if n_pages == 0:
        result["ok"] = False
        result["status"] = "BLOCK"
        result["error"] = "PDF has 0 pages."
        return result

    # Sample up to first 12 pages + middle check for fast, accurate gating
    sample_indices = list(range(min(10, n_pages)))
    if n_pages > 20:
        sample_indices.extend([n_pages // 4, n_pages // 2, (3 * n_pages) // 4])
    sample_text_parts: list[str] = []
    for idx in sorted(set(sample_indices)):
        try:
            sample_text_parts.append(reader.pages[idx].extract_text() or "")
        except Exception:
            continue
    sample_text = "\n".join(sample_text_parts)
    sample_l = sample_text.lower()
    result["text_chars"] = len(sample_text.strip())

    # Scanned PDF detection
    if len(sample_text.strip()) < 200 and n_pages >= 2:
        result["is_scanned"] = True
        result["status"] = "WARN"
        result["warnings"].append("Low selectable text — appears photo-scanned (OCR/Gemini vision fallback required).")

    # Consolidated check
    if "consolidated" in sample_l:
        result["has_consolidated"] = True

    if doc_type == "annual_report":
        # Hard-reject BRSR / AGM Notice by content when page count is small
        first_pages = sample_l[:5000]
        is_brsr_only = (
            ("business responsibility and sustainability" in first_pages or "brsr" in first_pages)
            and "independent auditor" not in sample_l
            and "balance sheet" not in sample_l
            and n_pages < 90
        )
        if is_brsr_only:
            result["ok"] = False
            result["status"] = "BLOCK"
            result["error"] = f"Rejected: Detected BRSR / Sustainability Report ({n_pages}p), NOT a full Annual Report."
            return result

        if n_pages < min_ar_pages:
            result["ok"] = False
            result["status"] = "BLOCK"
            result["error"] = (
                f"Rejected: Only {n_pages} pages (expected ≥{min_ar_pages}p for a full Annual Report). "
                "Likely a BRSR, AGM Notice, or excerpt — upload the full Annual Report PDF."
            )
            return result

        if not result["has_consolidated"] and n_pages >= min_ar_pages:
            result["status"] = "WARN"
            result["warnings"].append("Keyword 'Consolidated' not spotted in sampled cover/index pages — verify Consolidated statements are inside.")

        if expected_fy:
            m = re.search(r"FY\s*(\d{2})", expected_fy.upper())
            if m:
                yr_short = m.group(1)
                yr_full = f"20{yr_short}"
                yr_prev = f"20{int(yr_short)-1}"
                if yr_full not in first_pages and f"{yr_prev}-{yr_short}" not in first_pages and f"fy{yr_short}" not in first_pages and f"fy {yr_short}" not in first_pages:
                    result["status"] = "WARN"
                    result["warnings"].append(f"Expected {expected_fy} ({yr_prev}-{yr_short} / {yr_full}) not clearly visible on cover pages — verify the fiscal year.")

    elif doc_type == "reg33_result":
        if "standalone" in sample_l and "consolidated" not in sample_l:
            result["status"] = "WARN"
            result["warnings"].append("Appears Standalone-only (no 'Consolidated' detected in sampled pages).")
        if "transcript" in sample_l[:1500] and "financial results" not in sample_l[:3000]:
            result["ok"] = False
            result["status"] = "BLOCK"
            result["error"] = "Rejected: File looks like a Concall Transcript, not a Reg 33 Financial Result."
            return result

    return result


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
        blob = f"{desc} {subj} {str(att).split('/')[-1]}".lower()

        if any(ex in blob for ex in excludes):
            continue
        if keywords and not any(k in blob for k in keywords):
            continue

        dt_obj = _parse_nse_date(dt_str)
        is_exact = _matches_fy_quarter(dt_obj, quarter, fy, doc_type=doc_type)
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
        r = session.get(pdf_url, timeout=25)
        if r.status_code != 200 or len(r.content) < 500:
            return None, f"Failed to download PDF (HTTP {r.status_code}). Open the link in your browser and upload manually."
        return r.content, None
    except Exception as exc:
        return None, f"Download error ({type(exc).__name__}). Open the link in your browser and upload manually."
