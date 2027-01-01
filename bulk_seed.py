#!/usr/bin/env python3
"""
bulk_seed.py — Resume-Safe Historical PDF Folder Seeder (India Solar Terminal v1.8)

Folder structure expected:
  seed_pdfs/
    WAAREEENER/
      concall/
        WAAREEENER_Q3_FY25_concall.pdf
        WAAREEENER_Q4_FY25_concall.pdf
      annual_report/
        WAAREEENER_FY25_annual_report.pdf
        WAAREEENER_FY26_annual_report.pdf
      reg33/            (optional)
        WAAREEENER_Q2_FY27_reg33.pdf

Usage:
  python bulk_seed.py --pilot WAAREEENER,PREMIERENE --dry-run
  python bulk_seed.py --pilot WAAREEENER,PREMIERENE
  python bulk_seed.py --folder seed_pdfs
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import time
from pathlib import Path
from typing import Any

from memory_store import ensure_v18_schema, find_document_by_hash, get_ingested_periods
from nse_fetcher import validate_pdf_document

ROOT = Path(__file__).resolve().parent
SUBDIR_TO_DOCTYPE = {
    "concall": "concall_transcript",
    "concalls": "concall_transcript",
    "transcript": "concall_transcript",
    "transcripts": "concall_transcript",
    "annual_report": "annual_report",
    "annual_reports": "annual_report",
    "ar": "annual_report",
    "reg33": "reg33_result",
    "financials": "reg33_result",
    "presentation": "investor_presentation",
    "presentations": "investor_presentation",
}


def parse_period_from_filename(filename: str, doc_type: str) -> str:
    """Extracts clean Indian FY period ('Q2 FY27' for quarterlies, 'FY26' for Annual Reports)."""
    stem = Path(filename).stem.upper()
    if doc_type == "annual_report":
        m = re.search(r"(FY\s*\d{2})", stem)
        if m:
            return re.sub(r"\s+", "", m.group(1))
        m2 = re.search(r"20(\d{2})[-_]20?(\d{2})", stem)
        if m2:
            return f"FY{m2.group(2)}"
        return "FY26"
    m_q = re.search(r"(Q[1-4])[-_\s]*(FY\s*\d{2})", stem)
    if m_q:
        fy_clean = re.sub(r"\s+", "", m_q.group(2))
        return f"{m_q.group(1)} {fy_clean}"
    m_fy = re.search(r"(FY\s*\d{2})", stem)
    return re.sub(r"\s+", "", m_fy.group(1)) if m_fy else "UNKNOWN"


def main() -> None:
    parser = argparse.ArgumentParser(description="Resume-safe bulk PDF seeder for India Solar Terminal v1.8")
    parser.add_argument("--folder", default="seed_pdfs", help="Root folder containing <TICKER>/<doc_type>/*.pdf")
    parser.add_argument("--pilot", default="", help="Comma-separated tickers, e.g. WAAREEENER,PREMIERENE")
    parser.add_argument("--model", default="gemini-3.5-flash-lite", help="Gemini model name")
    parser.add_argument("--dry-run", action="store_true", help="Validate PDFs only (no Gemini API calls)")
    parser.add_argument("--skip-existing", action="store_true", default=True, help="Skip already ingested periods/hashes")
    parser.add_argument("--pace-sec", type=float, default=3.0, help="Seconds to pause between API calls")
    args = parser.parse_args()

    ensure_v18_schema()
    comp_path = ROOT / "data" / "companies.json"
    companies = json.loads(comp_path.read_text(encoding="utf-8"))
    comp_by_id = {c["id"]: c for c in companies}

    base = Path(args.folder)
    if not base.exists():
        print(f"Folder not found: {base.resolve()}")
        print("Create it using structure: seed_pdfs/<TICKER>/{concall,annual_report,reg33}/*.pdf")
        return

    pilot_set = {x.strip().upper() for x in args.pilot.split(",") if x.strip()}
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not args.dry_run and not api_key:
        print("ERROR: Set GEMINI_API_KEY environment variable (or pass --dry-run to validate PDFs first).")
        return

    if not args.dry_run:
        from ingest_event import ingest_company_document

    summary: dict[str, dict[str, int]] = {}
    for co_dir in sorted(p for p in base.iterdir() if p.is_dir()):
        cid = co_dir.name.strip().upper()
        if pilot_set and cid not in pilot_set:
            continue
        if cid not in comp_by_id:
            print(f"[SKIP] Unknown ticker folder: {cid}")
            continue

        co_stat = summary.setdefault(cid, {"ingested": 0, "skipped_dup": 0, "blocked": 0, "warn": 0, "failed": 0})
        for sub_dir in sorted(p for p in co_dir.iterdir() if p.is_dir()):
            doc_type = SUBDIR_TO_DOCTYPE.get(sub_dir.name.strip().lower())
            if not doc_type:
                continue
            existing_periods = get_ingested_periods(cid, doc_type=doc_type)

            for pdf_path in sorted(sub_dir.glob("*.pdf")):
                period = parse_period_from_filename(pdf_path.name, doc_type)
                pdf_bytes = pdf_path.read_bytes()
                doc_hash = hashlib.sha256(pdf_bytes).hexdigest()

                if args.skip_existing and (period in existing_periods or find_document_by_hash(doc_hash)):
                    co_stat["skipped_dup"] += 1
                    print(f"[SKIP DUP] {cid} | {period} | {doc_type} | {pdf_path.name}")
                    continue

                gate = validate_pdf_document(pdf_bytes, doc_type=doc_type, title=pdf_path.name, expected_fy=period)
                if not gate["ok"]:
                    co_stat["blocked"] += 1
                    print(f"[BLOCK]    {cid} | {period} | {pdf_path.name} -> {gate['error']}")
                    continue
                if gate["warnings"]:
                    co_stat["warn"] += 1
                    print(f"[WARN]     {cid} | {period} | {pdf_path.name} -> {'; '.join(gate['warnings'])}")

                if args.dry_run:
                    co_stat["ingested"] += 1
                    print(f"[DRY PASS] {cid} | {period} | {doc_type} | {gate['page_count']}p | {pdf_path.name}")
                    continue

                try:
                    res = ingest_company_document(
                        api_key=api_key,
                        company_id=cid,
                        company_name=comp_by_id[cid]["name"],
                        period=period,
                        doc_type=doc_type,
                        title=pdf_path.name,
                        pdf_bytes=pdf_bytes,
                        model_name=args.model,
                    )
                    co_stat["ingested"] += 1
                    print(f"[OK]       {cid} | {period} | {doc_type} | {res['pages']}p | {res['topics_logged']} topics")
                    time.sleep(args.pace_sec)
                except Exception as exc:
                    co_stat["failed"] += 1
                    print(f"[FAIL]     {cid} | {period} | {pdf_path.name} -> {exc}")

    print("\n=== BULK SEED SUMMARY (1 ROW PER COMPANY) ===")
    print(f"{'Company':14s} | {'OK':>4s} | {'DupSkip':>7s} | {'Blocked':>7s} | {'Warn':>4s} | {'Fail':>4s}")
    print("-" * 55)
    for cid, st in sorted(summary.items()):
        print(f"{cid:14s} | {st['ingested']:>4d} | {st['skipped_dup']:>7d} | {st['blocked']:>7d} | {st['warn']:>4d} | {st['failed']:>4d}")


if __name__ == "__main__":
    main()
