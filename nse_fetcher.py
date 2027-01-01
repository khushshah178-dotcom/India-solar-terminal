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
NSE_AR_API = "https://www.nseindia.com/api/annual-reports"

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
    "concall_transcript": [
        "transcript", "earnings call transcript", "conference call transcript",
        "transcript of earnings", "analyst/investor meet transcript", "post earnings call transcript",
    ],
    "reg33_result": [
        "financial results", "unaudited", "audited", "regulation 33", "reg 33",
        "outcome of board meeting", "standalone and consolidated financial", "quarterly financial results",
    ],
    "investor_presentation": [
        "presentation", "investor presentation", "earnings presentation",
        "investor deck", "corporate presentation", "results presentation", "earnings deck",
    ],
    "annual_report": [
        "annual report", "integrated report", "integrated annual report",
        "notice of agm and annual report", "annual report for fy",
    ],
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
        "esg report",
        "postal ballot", "corrigendum", "scrutinizer", "voting results",
        "link of recording", "audio recording", "video recording",
        "investor presentation", "earnings presentation", "transcript",
        "intimation of schedule", "newspaper publication", "book closure",
    ],
}


_RAW_ANNC_CACHE: dict[str, tuple[list[dict[str, Any]], int | None, str | None]] = {}
_RAW_AR_CACHE: dict[str, list[dict[str, Any]]] = {}


def clear_nse_cache() -> None:
    """Clear per-company NSE announcement cache between batch runs."""
    _RAW_ANNC_CACHE.clear()
    _RAW_AR_CACHE.clear()


def _make_session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    try:
        s.get(NSE_HOME, timeout=10)
    except Exception:
        pass
    return s


def get_shared_nse_session() -> requests.Session:
    """Create a single warmed requests.Session for batch loops."""
    return _make_session()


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


def detect_doc_type_and_fy(pdf_bytes: bytes, filename: str = "") -> dict[str, Any]:
    """Quick cover-page auto-detector to prevent mis-tagging Annual Reports as Reg 33."""
    import io, re as _re
    out: dict[str, Any] = {"detected_type": None, "detected_fy": None, "page_count": 0}
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(pdf_bytes))
        n_pages = len(reader.pages)
        out["page_count"] = n_pages
        cover = ""
        for i in range(min(4, n_pages)):
            cover += (reader.pages[i].extract_text() or "") + "\n"
        cl = f"{filename} {cover}".lower()
        if n_pages >= 50 or ("annual report" in cl and "financial results" not in cl[:600]):
            out["detected_type"] = "annual_report"
        elif "transcript" in cl and ("earnings" in cl or "conference call" in cl):
            out["detected_type"] = "concall_transcript"
        elif "regulation 33" in cl or "unaudited financial results" in cl or "audited financial results" in cl:
            out["detected_type"] = "reg33_result"
        elif "investor presentation" in cl or "earnings presentation" in cl:
            out["detected_type"] = "investor_presentation"
        # Detect FY e.g. FY26 / FY 2025-26 / 2025-26
        m = _re.search(r"fy\s*20(2\d)\b", cl)
        if m:
            out["detected_fy"] = f"FY{m.group(1)}"
        else:
            m2 = _re.search(r"\b20(2\d)[\-–](2\d)\b", cl)
            if m2:
                out["detected_fy"] = f"FY{m2.group(2)}"
            else:
                m3 = _re.search(r"\bfy\s*(2\d)\b", cl)
                if m3:
                    out["detected_fy"] = f"FY{m3.group(1)}"
    except Exception:
        pass
    return out


def _fetch_ar_endpoint(session: requests.Session, clean_sym: str, fy: str | None) -> list[dict[str, Any]]:
    """Queries NSE dedicated /api/annual-reports with automatic equities -> sme fallback."""
    out: list[dict[str, Any]] = []
    target_fy = str(fy or "").upper().replace("FY", "").strip()
    target_end = f"20{target_fy}" if len(target_fy) == 2 and target_fy.isdigit() else ""
    for idx_type in ("equities", "sme"):
        try:
            r = session.get(NSE_AR_API, params={"index": idx_type, "symbol": clean_sym}, timeout=12)
            if r.status_code != 200:
                continue
            payload = r.json()
            rows = payload.get("data", []) if isinstance(payload, dict) else (payload if isinstance(payload, list) else [])
            if not rows:
                continue
            for it in rows:
                file_url = str(it.get("fileName") or "").strip()
                if not file_url or not file_url.lower().endswith(".pdf"):
                    continue
                if file_url.startswith("/"):
                    file_url = f"https://www.nseindia.com{file_url}"
                from_yr = str(it.get("fromYr") or "").strip()
                to_yr = str(it.get("toYr") or "").strip()
                fy_lbl = f"FY{to_yr[-2:]}" if len(to_yr) >= 2 and to_yr[-2:].isdigit() else ""
                is_exact = bool(target_end and to_yr == target_end)
                out.append({
                    "date": str(it.get("broadcast_dttm") or f"{from_yr}-{to_yr}"),
                    "date_iso": f"{to_yr}-08-01" if len(to_yr) == 4 and to_yr.isdigit() else "",
                    "desc": f"Annual Report {from_yr}-{to_yr}" if (from_yr and to_yr) else "Annual Report",
                    "subject": f"{clean_sym} Annual Report {fy_lbl} ({idx_type.upper()})",
                    "pdf_url": file_url,
                    "exact_match": is_exact,
                })
            if out:
                break
        except Exception:
            continue
    return out


def fetch_nse_announcements(
    symbol: str,
    doc_type: str = "concall_transcript",
    limit: int = 12,
    quarter: str | None = None,
    fy: str | None = None,
    session: requests.Session | None = None,
    use_cache: bool = True,
) -> tuple[list[dict[str, Any]], str | None]:
    """
    Returns (list_of_filings, error_message).
    - Auto-tries index='equities' then index='sme' (fixes ALPEXSOLAR & NSE Emerge SME stocks).
    - For annual_report, tries NSE dedicated /api/annual-reports first, then /api/corporate-announcements.
    - Allows combined 'Notice of AGM and Annual Report' filings while rejecting standalone AGM notices/BRSRs.
    """
    clean_sym = symbol.replace(".NS", "").replace(".BO", "").strip().upper()
    if symbol.endswith(".BO") or clean_sym == "INA":
        return [], "Insolation Energy (INA.BO) is BSE-only. NSE auto-fetch isn't available — please upload the PDF manually below."

    sess = session if session is not None else _make_session()

    # Dedicated Annual Reports endpoint first
    if doc_type == "annual_report":
        ar_cache_key = f"{clean_sym}:{fy or ''}"
        if use_cache and ar_cache_key in _RAW_AR_CACHE:
            ar_rows = _RAW_AR_CACHE[ar_cache_key]
        else:
            ar_rows = _fetch_ar_endpoint(sess, clean_sym, fy)
            if use_cache and ar_rows:
                _RAW_AR_CACHE[ar_cache_key] = ar_rows
        if ar_rows:
            ar_exact = [x for x in ar_rows if x.get("exact_match")]
            ar_other = [x for x in ar_rows if not x.get("exact_match")]
            return (ar_exact + ar_other)[:limit], None

    items: list[dict[str, Any]] = []
    last_status = None
    fetch_err: str | None = None
    if use_cache and clean_sym in _RAW_ANNC_CACHE:
        items, last_status, fetch_err = _RAW_ANNC_CACHE[clean_sym]
    else:
        for idx_type in ("equities", "sme"):
            try:
                resp = sess.get(
                    NSE_ANNC_API,
                    params={"index": idx_type, "symbol": clean_sym},
                    timeout=12,
                )
                last_status = resp.status_code
                if resp.status_code != 200:
                    continue
                cand = resp.json()
                if isinstance(cand, list) and cand:
                    items = cand
                    break
            except Exception as exc:
                if idx_type == "sme" and not items:
                    fetch_err = f"Could not reach NSE right now ({type(exc).__name__}). Use manual PDF upload below."
        if use_cache:
            _RAW_ANNC_CACHE[clean_sym] = (items, last_status, fetch_err)
    if fetch_err and not items:
        return [], fetch_err

    if not items:
        if last_status and last_status != 200:
            return [], f"NSE returned HTTP {last_status} (common on cloud IPs). Please upload the PDF manually below."
        return [], f"No announcements returned by NSE (equities/sme) for {clean_sym}. Try uploading the PDF manually."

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
        # For Annual Reports: reject standalone AGM notice, ALLOW combined "Notice of AGM & Annual Report"
        if doc_type == "annual_report":
            is_agm = any(t in blob for t in ("agm notice", "notice of agm", "notice of annual general"))
            if is_agm and "annual report" not in blob and "integrated report" not in blob:
                continue
        if keywords and not any(k in blob for k in keywords):
            continue

        dt_obj = _parse_nse_date(dt_str)
        is_exact = _matches_fy_quarter(dt_obj, quarter, fy, doc_type=doc_type)
        # Safe title fallback if filing landed slightly outside the standard 3-month window
        if not is_exact and doc_type != "annual_report" and quarter and fy:
            q_clean = quarter.upper().strip()
            fy_clean = str(fy).upper().replace("FY", "").strip()
            if q_clean in ("Q1", "Q2", "Q3", "Q4") and len(fy_clean) == 2 and fy_clean.isdigit():
                q_pats = (
                    f"{q_clean.lower()} fy{fy_clean}",
                    f"{q_clean.lower()}fy{fy_clean}",
                    f"{q_clean.lower()} fy 20{fy_clean}",
                    f"{q_clean.lower()}-fy{fy_clean}",
                )
                if any(qp in blob for qp in q_pats):
                    is_exact = True
        # Also allow FY text match on AR announcement title
        if doc_type == "annual_report" and not is_exact and fy:
            fy_num = str(fy).upper().replace("FY", "").strip()
            if len(fy_num) == 2 and fy_num.isdigit():
                prev_num = f"{int(fy_num)-1:02d}"
                if f"20{prev_num}-{fy_num}" in blob or f"fy{fy_num}" in blob or f"fy {fy_num}" in blob or f"fy 20{fy_num}" in blob:
                    is_exact = True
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


def download_nse_pdf(pdf_url: str, session: requests.Session | None = None) -> tuple[bytes | None, str | None]:
    sess = session if session is not None else _make_session()
    try:
        r = sess.get(pdf_url, timeout=25)
        if r.status_code != 200 or len(r.content) < 500:
            return None, f"Failed to download PDF (HTTP {r.status_code}). Open the link in your browser and upload manually."
        return r.content, None
    except Exception as exc:
        return None, f"Download error ({type(exc).__name__}). Open the link in your browser and upload manually."


def get_direct_filing_links(symbol: str, bse_code: str = "") -> dict[str, str]:
    """Return 1-click direct NSE & BSE corporate filings page links for fallback on 403 / INA.BO."""
    clean = str(symbol or "").strip().upper().replace(".NS", "").replace(".BO", "")
    links = {
        "nse_announcements": f"https://www.nseindia.com/get-quotes/equity?symbol={clean}#corporate_announcements",
        "nse_financials": f"https://www.nseindia.com/get-quotes/equity?symbol={clean}#financial_results",
        "nse_annual_reports": f"https://www.nseindia.com/get-quotes/equity?symbol={clean}#annual_reports",
        "bse_filings": f"https://www.bseindia.com/corporates/ann.html?scrip={bse_code}" if bse_code else "https://www.bseindia.com/corporates/ann.html",
        "screener": f"https://www.screener.in/company/{clean}/consolidated/",
    }
    return links
