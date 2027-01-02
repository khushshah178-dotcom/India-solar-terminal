"""
India Solar Intelligence Terminal v1.5
8-Tab Clean Light Institutional Research Desk
Append-Only / Zero-Deletion Philosophy · Local-First JSON + SQLite FTS5
"""

from __future__ import annotations

import email.utils
import json
import os
import re as _re
import time
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
import zipfile
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

from google import genai
from ic_debate import run_ic_debate
from ingest_event import (
    RUBRIC_CATEGORIES,
    answer_concall_question_v16,
    append_capacity_history,
    append_changelog,
    build_terminal_context,
    clean_ai_markdown,
    generate_company_living_memo,
    generate_sector_pulse_memo,
    ingest_company_document,
    ingest_research_paper,
    reconcile_guidance_vs_actuals,
    reconcile_promises_with_evidence,
    split_body_and_followups,
)
from memory_store import (
    get_available_quarters,
    get_company_doc_count,
    get_filing_deep_notes,
    get_ingested_periods,
    get_management_promises,
    get_sector_period_summary,
    query_topic_entries,
    search_memory,
)
import uuid as _uuid
from nse_fetcher import detect_doc_type_and_fy, download_nse_pdf, fetch_nse_announcements, validate_pdf_document
from github_sync import is_github_sync_configured, sync_data_files_to_github
from ar_deep_extractor import run_ar_4pass_extraction
from ar_formulas import build_ar_excel_bytes, build_ar_scorecard, compute_year_ratios, run_tie_outs_and_traps
from ui_v19_panels import (
    append_price_benchmark,
    lookup_live_current_value,
    render_ar_deep_tab_section,
    render_coverage_snapshot,
    render_major_moves_strip,
    render_price_benchmarks_panel,
    render_qoq_financial_charts,
    render_revert_applied_control,
    render_saved_data_manager,
    render_direct_filing_links_bar,
    render_concall_3mode_panel,
    render_reg33_ir_deep_section,
    render_peer_comps_strip,
    render_deep_extractor_upload_box,
    transcribe_voice_if_provided,
)
APP_VERSION = "v2.2"

def _v195_policy_status(ev: dict) -> str:
    st_raw = str(ev.get("status") or "ACTIVE")
    end_s = str(ev.get("end_date") or ev.get("next_cutoff") or "").strip()
    if len(end_s) == 10 and end_s[4] == "-" and end_s[7] == "-":
        try:
            if end_s < datetime.now(IST).strftime("%Y-%m-%d") and "CUTOFF" not in st_raw.upper():
                return "⚠ Cutoff Passed — Verify"
        except Exception:
            pass
    return st_raw

from solar_analytics_v192 import (
    get_data_completeness_badges,
    normalize_period_label,
    normalize_inr_millions_text,
    is_non_earnings_boilerplate,
    format_direction_pill,
    normalize_direction,
    canonical_promise_category,
    is_uninformative_guidance,
    flag_overdue_promise,
    render_ev_gw_and_sensitivity_panel,
    render_conversion_spread_panel,
    render_overcapacity_clock_upgrade,
    render_pre_earnings_tearsheet,
    render_company_tearsheet_download,
)
from memory_store import (
    delete_document_and_claims,
    get_ar_deep,
    get_coverage_matrix,
    list_ar_deep,
)
from policy_discovery import scan_policy_announcements
from memory_store import (
    build_cross_tab_diagnosis, delete_document_records, ensure_v18_schema,
    find_document_by_hash, get_data_health_matrix, get_financials_extracted,
    get_scorecard_consolidated,
    list_documents,
)
from ingest_event import generate_cross_tab_diagnosis_note, run_delta_pass
ensure_v18_schema()
from period_utils import is_older_period, parse_period_rank, sort_periods_desc, sort_rows_by_period_desc
from sun_to_grid_html import SUN_TO_GRID_HTML

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
IST = timezone(timedelta(hours=5, minutes=30))

st.set_page_config(
    page_title="India Solar Intelligence Terminal",
    page_icon="☀️",
    layout="wide",
    initial_sidebar_state="expanded",
)

# --- Clean Light Institutional Research Desk CSS ---
st.markdown(
    """
    <style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700;800&family=JetBrains+Mono:wght@500;600&display=swap');

    html, body, [class*="css"] {
        font-family: 'Inter', -apple-system, BlinkMacSystemFont, sans-serif;
        color: #0f172a;
    }
    .stApp { background-color: #f4f6f9; }
    section[data-testid="stSidebar"] {
        background-color: #ffffff;
        border-right: 1px solid #e2e8f0;
    }
    .block-container {
        padding-top: 2.9rem !important;
        padding-bottom: 2.5rem !important;
        max-width: 1480px;
    }
    .tabular { font-variant-numeric: tabular-nums; font-family: 'JetBrains Mono', 'Inter', monospace; }

    /* Brand Header Bar */
    .term-header {
        display: flex;
        align-items: center;
        justify-content: space-between;
        background: #ffffff;
        border: 1px solid #e2e8f0;
        border-left: 4px solid #0f172a;
        border-radius: 12px;
        padding: 14px 18px;
        margin-bottom: 14px;
        box-shadow: 0 1px 3px rgba(15, 23, 42, 0.05);
    }
    .term-title {
        display: flex;
        align-items: center;
        gap: 10px;
        font-size: 21px;
        font-weight: 800;
        letter-spacing: -0.02em;
        color: #0f172a;
        line-height: 1.2;
    }
    .term-subtitle {
        font-size: 11.5px;
        color: #64748b;
        margin-top: 4px;
        font-weight: 500;
    }
    .term-meta {
        font-size: 11px;
        font-weight: 600;
        color: #475569;
        background: #f1f5f9;
        border: 1px solid #e2e8f0;
        padding: 5px 10px;
        border-radius: 999px;
        white-space: nowrap;
    }
    @keyframes pulseDot {
        0%, 100% { opacity: 1; transform: scale(1); }
        50% { opacity: 0.45; transform: scale(0.92); }
    }
    .live-dot {
        width: 9px;
        height: 9px;
        border-radius: 50%;
        background: #16a34a;
        display: inline-block;
        animation: pulseDot 2.2s ease-in-out infinite;
        flex-shrink: 0;
    }

    /* Unified Pill Tab Bar (kills Streamlit's default blue underline) */
    div[data-baseweb="tab-list"] {
        gap: 5px;
        background: #e9edf3;
        padding: 5px;
        border-radius: 11px;
        border: 1px solid #dde3ec;
        margin-bottom: 14px;
    }
    div[data-baseweb="tab-highlight"] { display: none !important; }
    div[data-baseweb="tab-border"] { display: none !important; }
    button[data-baseweb="tab"] {
        border-radius: 8px !important;
        padding: 6px 12px !important;
        font-size: 12.5px !important;
        font-weight: 600 !important;
        color: #475569 !important;
        background: transparent !important;
        border: none !important;
        transition: background 0.15s ease, color 0.15s ease;
    }
    button[data-baseweb="tab"]:hover {
        background: rgba(255, 255, 255, 0.7) !important;
        color: #0f172a !important;
    }
    button[data-baseweb="tab"][aria-selected="true"] {
        background: #0f172a !important;
        color: #ffffff !important;
        box-shadow: 0 1px 3px rgba(15, 23, 42, 0.18);
    }

    /* Multiselect Tags — unified slate */
    span[data-baseweb="tag"] {
        background-color: #e2e8f0 !important;
        color: #0f172a !important;
        border: 1px solid #cbd5e1 !important;
        border-radius: 6px !important;
        font-size: 11.5px !important;
        font-weight: 600 !important;
    }
    span[data-baseweb="tag"] span { color: #e2e8f0 !important; }

    /* Cards & Expanders */
    .kpi-card, .hz-card, .panel-card {
        background: #ffffff;
        border: 1px solid #e2e8f0;
        border-radius: 10px;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
        transition: transform 0.15s ease, box-shadow 0.15s ease, border-color 0.15s ease;
    }
    .kpi-card { padding: 12px 15px; margin-bottom: 8px; }
    .hz-card { padding: 10px 8px; text-align: center; }
    .panel-card { padding: 14px 16px; margin-bottom: 10px; color: #0f172a !important; }
    .kpi-card:hover, .hz-card:hover, .panel-card:hover {
        border-color: #cbd5e1;
        box-shadow: 0 4px 10px rgba(15, 23, 42, 0.06);
        transform: translateY(-1px);
    }
    .panel-card h4, .panel-card strong, .panel-card b { color: #0f172a !important; }

    .kpi-label { font-size: 11px; color: #64748b; font-weight: 700; text-transform: uppercase; letter-spacing: 0.4px; margin-bottom: 3px; }
    .kpi-val { font-size: 22px; color: #0f172a; font-weight: 700; font-variant-numeric: tabular-nums; line-height: 1.15; }
    .kpi-sub { font-size: 11px; margin-top: 3px; font-variant-numeric: tabular-nums; color: #475569; }
    .hz-lbl { font-size: 11px; color: #64748b; font-weight: 700; letter-spacing: 0.35px; text-transform: uppercase; }
    .hz-val { font-size: 15.5px; font-weight: 700; font-variant-numeric: tabular-nums; margin: 3px 0; color: #0f172a; }
    .hz-sub { font-size: 11px; color: #64748b; font-variant-numeric: tabular-nums; line-height: 1.3; }

    .pos { color: #15803d; font-weight: 600; }
    .neg { color: #dc2626; font-weight: 600; }
    .amb { color: #b45309; font-weight: 600; }
    .mut { color: #64748b; }

    /* Quiet Source Captions (no dashed clutter) */
    .src-cap {
        font-size: 11.5px;
        color: #64748b;
        margin: 0 0 12px 0;
        padding: 0;
        line-height: 1.4;
    }
    .src-cap b { color: #334155; }
    .src-cap code { background: #e2e8f0; color: #0f172a; padding: 1px 5px; border-radius: 4px; font-size: 11px; }
    .src-cap a { color: #0f172a; font-weight: 600; text-decoration: underline; text-decoration-color: #cbd5e1; }

    /* Clean Expanders & Inputs */
    div[data-testid="stExpander"] {
        background: #ffffff;
        border: 1px solid #e2e8f0;
        border-radius: 10px;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
        margin-bottom: 10px;
    }
    div[data-testid="stMetric"] {
        background: #ffffff;
        border: 1px solid #e2e8f0;
        border-radius: 10px;
        padding: 10px 14px;
        box-shadow: 0 1px 2px rgba(15, 23, 42, 0.03);
    }

    /* Pills */
    .pill {
        display: inline-block;
        padding: 2px 9px;
        border-radius: 999px;
        font-size: 11px;
        font-weight: 700;
        letter-spacing: 0.25px;
        vertical-align: middle;
    }
    .pill-live { background: #dcfce7; color: #166534; border: 1px solid #86efac; }
    .pill-blue { background: #e2e8f0; color: #0f172a; border: 1px solid #cbd5e1; }
    .pill-green { background: #dcfce7; color: #166534; border: 1px solid #86efac; }
    .pill-amber { background: #fef3c7; color: #92400e; border: 1px solid #fcd34d; }
    .pill-red { background: #fee2e2; color: #991b1b; border: 1px solid #fca5a5; }
    .pill-outlay { background: #ede9fe; color: #5b21b6; border: 1px solid #c4b5fd; font-size: 11px; }
    .pill-fresh { background: #f1f5f9; color: #334155; border: 1px solid #cbd5e1; font-size: 11px; font-weight: 600; margin-left: 6px; }
    .sec-hdr { border-left: 3px solid #0f172a; padding: 3px 0 3px 11px; margin: 18px 0 10px 0; }
    .sec-title { font-size: 16px; font-weight: 700; color: #0f172a; line-height: 1.25; }
    .sec-sub { font-size: 11.5px; color: #64748b; margin-top: 2px; }
    .empty-card { background: #ffffff; border: 1px dashed #cbd5e1; border-radius: 10px; padding: 14px 16px; font-size: 12.5px; color: #475569; margin: 8px 0; }
    /* v1.95-slate-tags */
span[data-baseweb="tag"] { background-color: #1e293b !important; color: #e2e8f0 !important; border: 1px solid #334155 !important; }
span[data-baseweb="tag"] svg { fill: #475569 !important; }
</style>
    """,
    unsafe_allow_html=True,
)


# --- Helpers ---
def load_json(filename: str, default: Any = None) -> Any:
    p = DATA_DIR / filename
    if not p.exists():
        return default
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return default


def save_json(filename: str, data: Any) -> None:
    p = DATA_DIR / filename
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def load_jsonl(filename: str) -> list[dict]:
    p = DATA_DIR / filename
    if not p.exists():
        return []
    rows = []
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            rows.append(json.loads(line))
        except Exception:
            pass
    return rows


def src_caption(text: str) -> None:
    html = _re.sub(r"\[([^\]]+)\]\((https?://[^)]+)\)", r'<a href="\2" target="_blank">\1</a>', text)
    html = _re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", html)
    html = _re.sub(r"(?<!\*)\*([^*]+?)\*(?!\*)", r"<i>\1</i>", html)
    html = _re.sub(r"`([^`]+)`", r"<code>\1</code>", html)
    st.markdown(f'<div class="src-cap">{html}</div>', unsafe_allow_html=True)


def fmt_pct(v: Any) -> str:
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return "—"
    try:
        return f"{float(v):+.2f}%"
    except Exception:
        return "—"


def fmt_cell(v: Any) -> str:
    if v is None or v == "":
        return "Unverified"
    if isinstance(v, (int, float)):
        return f"{v:g}"
    return str(v)


def fmt_human_date(d: str | None) -> str:
    """Converts YYYY-MM-DD to '1 Apr 2021' so dates are never misread."""
    if not d:
        return "—"
    s = str(d).strip()
    if _re.match(r"^\d{4}-\d{2}-\d{2}$", s):
        try:
            dt = datetime.strptime(s, "%Y-%m-%d")
            return f"{dt.day} {dt.strftime('%b %Y')}"
        except Exception:
            pass
    return s


def is_stale(date_str: str | None, days: int = 90) -> bool:
    if not date_str:
        return True
    try:
        dt = datetime.strptime(date_str[:10], "%Y-%m-%d").replace(tzinfo=IST)
        return (datetime.now(IST) - dt).days > days
    except Exception:
        return False


def get_api_key() -> str:
    key = st.session_state.get("gemini_api_key_input", "").strip()
    if key:
        return key
    try:
        return str(st.secrets.get("GEMINI_API_KEY", "")).strip()
    except Exception:
        return os.environ.get("GEMINI_API_KEY", "").strip()


def build_data_bundle_zip() -> bytes:
    buf = BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(DATA_DIR.rglob("*")):
            if p.is_file():
                zf.write(p, arcname=f"data/{p.relative_to(DATA_DIR)}")
    buf.seek(0)
    return buf.getvalue()


@st.cache_data(ttl=1800, show_spinner=False)
def fetch_policy_rss(query: str, window: str = "30d", max_items: int = 20) -> list[dict[str, Any]]:
    q_full = f"{query} when:{window}" if window else query
    url = f"https://news.google.com/rss/search?q={urllib.parse.quote(q_full)}&hl=en-IN&gl=IN&ceid=IN:en"
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            xml_bytes = resp.read()
        root = ET.fromstring(xml_bytes)
        items = []
        for item in root.findall(".//item")[:max_items]:
            title = (item.findtext("title") or "").strip()
            link = (item.findtext("link") or "").strip()
            pub_raw = (item.findtext("pubDate") or "").strip()
            source = (item.findtext("source") or "Google News").strip()
            ts = 0.0
            pub_clean = pub_raw[:16]
            if pub_raw:
                try:
                    dt_parsed = email.utils.parsedate_to_datetime(pub_raw)
                    ts = dt_parsed.timestamp()
                    pub_clean = f"{dt_parsed.day} {dt_parsed.strftime('%b %Y')}"
                except Exception:
                    pass
            if title and link:
                items.append({
                    "title": title,
                    "link": link,
                    "pub_date": pub_clean,
                    "ts": ts,
                    "source": source,
                })
        # Strictly newest-first
        items.sort(key=lambda x: x["ts"], reverse=True)
        return items
    except Exception:
        return []


def kpi_card(col, label: str, val: str, sub: str = "", sub_cls: str = "mut") -> None:
    col.markdown(
        f"<div class='kpi-card'><div class='kpi-label'>{label}</div>"
        f"<div class='kpi-val'>{val}</div>"
        f"<div class='kpi-sub {sub_cls}'>{sub}</div></div>",
        unsafe_allow_html=True,
    )


@st.dialog("Scheme Deep Brief", width="large")
def show_scheme_modal(e: dict[str, Any]) -> None:
    stt = e.get("status", "ACTIVE")
    pcls = {"ACTIVE": "pill-green", "RESTARTING": "pill-blue", "UPCOMING": "pill-amber", "PAUSED": "pill-red", "WATCH": "pill-red"}.get(stt, "pill-slate")
    badge = e.get("outlay_badge") or e.get("budget_outlay", "")
    st.markdown(
        f"<span class='pill {pcls}'>{stt}</span> "
        f"<span class='pill pill-slate'>{e.get('category', '')}</span> "
        f"<span class='pill pill-outlay'>{badge}</span>",
        unsafe_allow_html=True,
    )
    st.markdown(f"### {e.get('title', '')}")

    m1, m2, m3, m4 = st.columns(4)
    kpi_card(m1, "Outlay / Type", e.get("budget_outlay", "—"), "")
    kpi_card(m2, "Start Date", fmt_human_date(e.get("date")), "")
    kpi_card(m3, "End / Next Cutoff", fmt_human_date(e.get("end_date", "Ongoing")), e.get("end_note", ""))
    kpi_card(m4, "Target", e.get("target_capacity", "—"), "")

    if e.get("actual_delivered"):
        st.info(f"**Actual Delivered So Far:** {e['actual_delivered']}")

    st.markdown("#### Why It Matters (Plain-English Brief)")
    st.write(e.get("why_it_matters") or e.get("summary", ""))

    if e.get("tiers_or_mechanics"):
        st.markdown("#### How It Works — Tiers & Mechanics")
        for b in e["tiers_or_mechanics"]:
            st.markdown(f"- {b}")

    wc1, wc2 = st.columns(2)
    with wc1:
        st.markdown("#### Winners (Listed Tickers)")
        st.markdown(" ".join(f"<span class='pill pill-green'>{t}</span>" for t in e.get("winners_tickers", [])) or "—", unsafe_allow_html=True)
    with wc2:
        st.markdown("#### Pressured (Listed Tickers)")
        st.markdown(" ".join(f"<span class='pill pill-red'>{t}</span>" for t in e.get("pressured_tickers", [])) or "—", unsafe_allow_html=True)

    if e.get("timeline"):
        st.markdown("#### Milestone Timeline")
        for t in e["timeline"]:
            st.markdown(f"- **{fmt_human_date(t.get('date'))} — {t.get('event', '')}:** {t.get('note', '')}")

    if e.get("risks_watch"):
        st.markdown("#### Key Risks & What to Watch Next")
        st.warning(e["risks_watch"])

    if e.get("source_url"):
        st.markdown(f"🔗 **Official Source:** [{e.get('source', 'Open Official Document')}]({e['source_url']})")


def render_topic_matrix(company_id: str | None = None, key_prefix: str = "tm") -> None:
    rows = query_topic_entries(company_id=company_id)
    if not rows:
        t_companies = thesis_db.get("companies", {})
        keys = [company_id] if (company_id and company_id != "ALL") else list(t_companies.keys())
        for cid in keys:
            for e in t_companies.get(cid, {}).get("topic_tracker", []):
                rows.append({"company_id": cid, **e})
    if not rows:
        st.info("No 12-category concall notes logged yet. Upload a transcript above to start building the Quarter-by-Quarter Matrix.")
        return

    tdf = pd.DataFrame(rows)
    quarters = sort_periods_desc(tdf["quarter"].dropna().unique().tolist())

    def _classify_fact_type(kn: str, sm: str, basis: str) -> str:
        txt = f"{kn} {sm}".lower()
        if any(k in txt for k in ("acquisition", "amalgamation", "reclassif", "board approved", "ceo", "director", "promoter", "stake", "subsidiary", "rating", "equity shares")):
            return "EVENT"
        if any(ch in f"{kn} {sm}" for ch in ("₹", "%", "cr", "gw", "mw", "yoy", "qoq", "inr")):
            return "NUMERIC"
        return "QUAL" if not basis or basis.upper() in ("QUALITATIVE", "ACTUAL") else basis.upper()[:10]

    tm_c1, tm_c2 = st.columns([3, 1])
    view_mode = tm_c1.radio(
        "View Mode",
        ["Single Topic Timeline", "Compare 2 Quarters", "Single Quarter Tearsheet", "Peer Matrix (All Cos)"],
        horizontal=True,
        key=f"{key_prefix}_mode_{company_id or 'ALL'}",
    )
    hide_dups = tm_c2.toggle("Hide repeated facts", value=True, key=f"{key_prefix}_hdup_{company_id or 'ALL'}")

    def _fmt_cell_txt(q_sub: pd.DataFrame) -> str:
        if q_sub.empty:
            return "—"
        parts = []
        for _, item in q_sub.head(2).iterrows():
            kn = str(item.get("key_numbers", "")).strip()
            sm = str(item.get("summary", "")).strip()
            cit = str(item.get("citation", "")).strip()
            basis = str(item.get("metric_basis", "")).strip()
            prefix = f"[{item.get('company_id')}] " if (not company_id or company_id == "ALL") else ""
            btag = f" ({basis})" if basis and basis != "ACTUAL" else ""
            parts.append(f"{prefix}{kn + ' — ' if kn else ''}{sm}{btag} {cit}".strip())
        return " | ".join(parts)

    if view_mode == "Peer Matrix (All Cos)":
        sel_pcat = st.selectbox("Select Topic for Horizontal Peer Comparison", options=RUBRIC_CATEGORIES, key=f"{key_prefix}_pcat_{company_id or 'ALL'}")
        all_rows = query_topic_entries(company_id="ALL") or rows
        pdf_all = pd.DataFrame(all_rows)
        if pdf_all.empty:
            st.info("No topic entries available for Peer Matrix yet.")
            return
        all_qs = sort_periods_desc(pdf_all["quarter"].dropna().unique().tolist())[:6]
        cat_key = sel_pcat.split(". ")[-1][:10].lower()
        p_sub = pdf_all[pdf_all["category"].str.lower().str.contains(_re.escape(cat_key), na=False)]
        if p_sub.empty:
            st.info(f"No entries logged yet for {sel_pcat}.")
        else:
            pm_rows = []
            for cid_p in sorted(p_sub["company_id"].dropna().unique().tolist()):
                r_dict = {"Company": cid_p}
                c_sub = p_sub[p_sub["company_id"] == cid_p]
                for q_p in all_qs:
                    qs_df = c_sub[c_sub["quarter"] == q_p]
                    if qs_df.empty:
                        r_dict[q_p] = "—"
                    else:
                        first_r = qs_df.iloc[0]
                        kn_p = str(first_r.get("key_numbers") or "").strip()
                        sm_p = str(first_r.get("summary") or "").strip()
                        r_dict[q_p] = (kn_p if kn_p else sm_p)[:70] + ("…" if len(kn_p if kn_p else sm_p) > 70 else "")
                pm_rows.append(r_dict)
            st.dataframe(pd.DataFrame(pm_rows), use_container_width=True, hide_index=True)

    elif view_mode == "Single Topic Timeline":
        f1, f2 = st.columns([2.2, 1])
        sel_cat = f1.selectbox("Select Rubric Topic", options=RUBRIC_CATEGORIES, key=f"{key_prefix}_cat_{company_id or 'ALL'}")
        sel_ftype = f2.selectbox("Entry Type", ["All Types", "NUMERIC", "EVENT", "QUAL"], key=f"{key_prefix}_ft_{company_id or 'ALL'}")
        cat_sub = tdf[tdf["category"].str.lower().str.contains(_re.escape(sel_cat.split(". ")[-1][:10].lower()), na=False)]
        tbl_rows = []
        seen_sigs = set()
        for q in quarters:
            q_sub = cat_sub[cat_sub["quarter"] == q]
            for _, item in q_sub.iterrows():
                kn = str(item.get("key_numbers", "")).strip()
                sm = str(item.get("summary", "")).strip()
                cit = str(item.get("citation", "")).strip()
                basis = str(item.get("metric_basis", "")).strip()
                ftype = _classify_fact_type(kn, sm, basis)
                if sel_ftype != "All Types" and ftype != sel_ftype:
                    continue
                sig = _re.sub(r"[^a-z0-9]", "", (kn or sm).lower())[:38]
                if hide_dups and sig and sig in seen_sigs:
                    continue
                seen_sigs.add(sig)
                badge_map = {"NUMERIC": "🔵 NUMERIC", "EVENT": "🟣 EVENT", "QUAL": "⚪ QUAL"}
                row_out = {
                    "Quarter": q,
                    "Type": badge_map.get(ftype, ftype),
                    "Key Figures": kn or "—",
                    "Takeaway": sm,
                    "Citation": cit or "—",
                }
                if not company_id or company_id == "ALL":
                    row_out["Company"] = item.get("company_id", "")
                tbl_rows.append(row_out)
        if tbl_rows:
            _tmdf = pd.DataFrame(tbl_rows)
            st.caption(f"Showing **{len(_tmdf)}** row(s) sorted newest → oldest (Indian FY). Toggle **Hide repeated facts** to inspect duplicates.")
            st.dataframe(_tmdf, use_container_width=True, hide_index=True)
            st.download_button(
                "⬇ Export Topic Timeline (.csv)",
                data=_tmdf.to_csv(index=False).encode("utf-8"),
                file_name=f"topic_{company_id or 'ALL'}_{sel_cat.split('.')[0]}.csv",
                mime="text/csv",
                key=f"{key_prefix}_csv_{company_id or 'ALL'}_{sel_cat.split('.')[0]}",
            )
        else:
            st.info(f"No entries logged yet for {sel_cat} with current filter.")
    elif view_mode == "Compare 2 Quarters":
        if len(quarters) < 2:
            st.info("Ingest at least 2 quarters to compare side-by-side.")
            return
        cc1, cc2 = st.columns(2)
        q_new = cc1.selectbox("Newer / Target Quarter", options=quarters, index=0, key=f"{key_prefix}_qnew_{company_id or 'ALL'}")
        q_old = cc2.selectbox("Prior / Comparison Quarter", options=quarters, index=min(1, len(quarters) - 1), key=f"{key_prefix}_qold_{company_id or 'ALL'}")
        rows_html = []
        for cat in RUBRIC_CATEGORIES:
            cat_sub = tdf[tdf["category"].str.lower().str.contains(_re.escape(cat.split(". ")[-1][:10].lower()), na=False)]
            t_old = _fmt_cell_txt(cat_sub[cat_sub["quarter"] == q_old])
            t_new = _fmt_cell_txt(cat_sub[cat_sub["quarter"] == q_new])
            rows_html.append(
                f"<tr><td style='font-weight:600; width:22%; padding:7px 8px; border-bottom:1px solid #e2e8f0; vertical-align:top;'>{cat}</td>"
                f"<td style='width:39%; padding:7px 8px; border-bottom:1px solid #e2e8f0; vertical-align:top; color:#334155;'>{t_old}</td>"
                f"<td style='width:39%; padding:7px 8px; border-bottom:1px solid #e2e8f0; vertical-align:top; color:#0f172a;'>{t_new}</td></tr>"
            )
        st.markdown(
            f"<table style='width:100%; border-collapse:collapse; font-size:12px; background:#fff; border:1px solid #e2e8f0; border-radius:6px;'>"
            f"<thead><tr style='background:#f8fafc; text-align:left;'>"
            f"<th style='padding:8px; border-bottom:1px solid #cbd5e1;'>Category</th>"
            f"<th style='padding:8px; border-bottom:1px solid #cbd5e1;'>{q_old}</th>"
            f"<th style='padding:8px; border-bottom:1px solid #cbd5e1;'>{q_new}</th></tr></thead>"
            f"<tbody>{''.join(rows_html)}</tbody></table>",
            unsafe_allow_html=True,
        )
    else:
        sel_q = st.selectbox("Select Quarter", options=quarters, index=0, key=f"{key_prefix}_sq_{company_id or 'ALL'}")
        q_df = tdf[tdf["quarter"] == sel_q]
        for cat in RUBRIC_CATEGORIES:
            cat_sub = q_df[q_df["category"].str.lower().str.contains(_re.escape(cat.split(". ")[-1][:10].lower()), na=False)]
            txt = _fmt_cell_txt(cat_sub)
            if txt != "—":
                st.markdown(
                    f"<div class='panel-card' style='padding:8px 12px; margin-bottom:5px; font-size:12.5px; line-height:1.45;'>"
                    f"<b>{cat}:</b> {txt}</div>",
                    unsafe_allow_html=True,
                )


# --- Load Datasets ---
companies = load_json("companies.json", [])
prices_db = load_json("prices_daily.json", {})
alerts_db = load_json("desk_alerts.json", {"alerts": []})
capacity_db = load_json("capacity_gw.json", {"manufacturing": [], "ipp": []})
bridge_db = load_json("demand_supply_bridge.json", {"years": [], "value_chain_economics": []})
policy_events = load_json("policy_events.json", [])
forensics_db = load_json("forensics.json", {"companies": {}, "metrics_definition": {}})
thesis_db = load_json("thesis_memory.json", {"companies": {}})
claims_db = load_json("research_claims.json", {"claims": []})
pending_db = load_json("pending_updates.json", {"proposed_updates": [], "contradictions": [], "suggested_charts": []})
try:
    from memory_store import DB_PATH as _DB_MTIME_P
    _db_mtime = _DB_MTIME_P.stat().st_mtime if _DB_MTIME_P.exists() else 0.0
    _db_date_lbl = datetime.fromtimestamp(_db_mtime, IST).strftime("%Y-%m-%d") if _db_mtime > 0 else "N/A"
except Exception:
    _db_mtime, _db_date_lbl = 0.0, "N/A"
if st.session_state.get("v197_init_mtime") != _db_mtime:
    st.session_state["v197_init_mtime"] = _db_mtime
    try:
        from v197_engine import ensure_v197_schema as _ev197, sync_legacy_to_v197_tables as _sv197
        _ev197()
        _sv197()
    except Exception:
        pass
    st.session_state["v197_init_done"] = True
if not st.session_state.get("v198_init_done"):
    try:
        from v198_engine import ensure_v198_schema as _ev198, evaluate_kill_switches as _eks
        _ev198()
        st.session_state["v198_triggered_ks"] = _eks(prices_db=prices_db)
    except Exception:
        st.session_state["v198_triggered_ks"] = []
    st.session_state["v198_init_done"] = True
changelog = load_json("changelog.json", [])
history_rows = load_jsonl("capacity_history.jsonl")

input_prices_path = DATA_DIR / "input_prices.csv"
input_df = pd.read_csv(input_prices_path) if input_prices_path.exists() else pd.DataFrame()
stock_hist_path = DATA_DIR / "prices_history_stocks.csv"

comp_by_id = {c["id"]: c for c in companies}
stock_by_id = {s["id"]: s for s in prices_db.get("stocks", [])}
all_layers = sorted({(c.get("bucket") or c.get("layer") or "Other") for c in companies})
last_trade_date = prices_db.get("last_date") or (
    next((s.get("last_date") for s in prices_db.get("stocks", []) if s.get("last_date")), "N/A")
)

LATEST_QTR_UTIL_NOTES = {
    "WAAREEENER": {"qtr": "Q2 FY27", "util_pct": 55.0, "note": "User Q2 FY27 note (~55% Indian capacity util vs 71% FY26 full-year)."},
}

# --- Sidebar ---
with st.sidebar:
    st.markdown("### ☀️ India Solar Terminal")
    _unsynced = st.session_state.get("unsynced_changes", 0)
    if _unsynced > 0:
        st.markdown(f"<span class='pill pill-amber'><span class='pulse-dot pulse-amber'></span>{_unsynced} Unsynced</span>", unsafe_allow_html=True)
    else:
        st.markdown("<span class='pill pill-green'><span class='pulse-dot pulse-green'></span>All Synced</span>", unsafe_allow_html=True)
    _pu_cnt = len(load_json("pending_updates.json", {}).get("proposed_updates", []))
    _api_ok = bool(get_api_key())
    st.caption(f"API Key: {'🟢 Set' if _api_ok else '🔴 Missing'} · Inbox Queue: **{_pu_cnt}** · {APP_VERSION}")
    if _pu_cnt > 0 or st.session_state.get("v195_dirty_sync"):
        st.warning("Unsynced changes — click Sync before redeploying.")
    if st.button("🟢 SYNC CHANGES TO GITHUB", key="sb_gh_sync", use_container_width=True):
        _sr = sync_data_files_to_github()
        if _sr["ok"]:
            st.session_state["unsynced_changes"] = 0
            st.session_state["v195_dirty_sync"] = False
            st.success(_sr["message"])
            st.rerun()
        else:
            st.warning(_sr["message"])
    st.caption(f"{APP_VERSION} · {len(companies)}-Stock Universe · Institutional AI Desk")

    gemini_model = st.selectbox(
        "Gemini Model",
        options=["gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-2.5-pro"],
        index=0,
        help="Use gemini-3.5-flash-lite for fast high-quota PDF ingestion; 2.5-pro for deep cross-company & IC debates.",
    )
    st.text_input(
        "Gemini API Key (optional override)",
        type="password",
        key="gemini_api_key_input",
        placeholder="Uses Streamlit Secrets if blank",
    )
    _default_layers = list(all_layers)
    selected_layers = st.multiselect(
        "Filter Value Chain Layers",
        options=all_layers,
        default=_default_layers,
        help="All layers including Diversified Giants are selected by default. Uncheck Diversified Giants to isolate pure-play Solar math.",
    )
    pending_count = sum(1 for x in pending_db.get("proposed_updates", []) if x.get("status") == "PENDING")
    contra_count = sum(1 for x in pending_db.get("contradictions", []) if x.get("status") == "PENDING")
    if pending_count or contra_count:
        st.markdown(
            f'<span class="pill pill-amber">Inbox: {pending_count} updates · {contra_count} flags</span>',
            unsafe_allow_html=True,
        )
    st.divider()
    st.caption(
        f"Market close: **`{last_trade_date}`**\n\n"
        f"Updated: `{prices_db.get('updated_at_ist', 'Not fetched yet')}`\n\n"
        f"DB Philosophy: **Append-Only** (never deletes past facts; saves to SQLite + JSON logs)."
    )

# --- Header (v1.9.4 Brand Bar + Data Freshness Pill) ---
_hdr_docs = list_documents()
_hdr_doc_cnt = len(_hdr_docs)
_hdr_co_cnt = len({str(d.get('company_id','')).upper() for d in _hdr_docs if d.get('company_id')})
st.markdown(
    f"""
    <div class="term-header">
        <div class="term-header-left">
            <div class="term-title">
                <span class="live-dot"></span>
                India Solar Intelligence Terminal
                <span class="pill pill-live">{APP_VERSION} LIVE</span>
            </div>
            <div class="term-subtitle">{len(companies)}-Stock Coverage · NSE / BSE · ₹ Cr · Audited AR &gt; Reg 33 &gt; IR Pres &gt; Concall</div>
        </div>
        <div class="term-header-right">
            <span class="term-meta">Prices: {last_trade_date} · DB: {_db_date_lbl} · {_hdr_doc_cnt} Docs ({_hdr_co_cnt}/{len(companies)} Cos)</span>
        </div>
    </div>
    """,
    unsafe_allow_html=True,
)

tabs = st.tabs([
    "Overview",
    "Pulse",
    "Prices",
    "Policy",
    "Concalls",
    "AR & Reg 33",
    "Sector",
    "CIO Lab",
    "Inbox",
    "Data",
])

# ==============================================================================
# TAB 1: OVERVIEW & FULL 32-STOCK VALUE CHAIN
# ==============================================================================
with tabs[0]:
    src_caption("**Click any node** for animated mini-diagrams, cost stacks, *Inverter vs. Transformer* comparison & listed Indian tickers · Try the **Day / Night** button!")
    try:
        from v197_engine import get_capex_summary_by_asset as _gcsa
        _cap_sum = _gcsa()
        if _cap_sum:
            _cap_bits = [
                f"**{_at}**: {_m.get('live', 0):.1f} live · {_m.get('uc', 0):.1f} UC ({_m.get('n_cos', 0)} cos)"
                for _at, _m in sorted(_cap_sum.items())
            ]
            st.caption("🏭 Live `capex_projects` counts: " + "  |  ".join(_cap_bits))
    except Exception:
        pass
    components.html(SUN_TO_GRID_HTML, height=580, scrolling=False)

    mfg_rows = capacity_db.get("manufacturing", [])
    st.markdown(f"### 1. Manufacturing & Ancillary Universe ({len(mfg_rows)} Stocks)")
    src_caption(
        f"**Source:** Screener.in, press releases & company disclosures (as of `{capacity_db.get('as_of_date', 'N/A')}`) · "
        "3-state fields: `Number` / `N/A` / `Unverified` · Flags rows >90 days old as `DATA_STALE`"
    )
    if mfg_rows:
        display_rows = []
        for r in mfg_rows:
            stale = "DATA_STALE" if is_stale(r.get("last_verified_date")) else "CURRENT"
            display_rows.append({
                "Ticker": r.get("id"),
                "Company": r.get("company_name"),
                "Module (GW)": fmt_cell(r.get("module_gw_live")),
                "Cell Live (GW)": fmt_cell(r.get("cell_gw_live")),
                "Cell UC (GW)": fmt_cell(r.get("cell_gw_uc_planned")),
                "Ingot-Wafer": fmt_cell(r.get("ingot_wafer_gw")),
                "BESS Live (GWh)": fmt_cell(r.get("bess_gwh_live")),
                "BESS Target (GWh)": fmt_cell(r.get("bess_gwh_target")),
                "Inverter": fmt_cell(r.get("inverter_gw")),
                "Transformer": fmt_cell(r.get("transformer_mva")),
                "Electrolyzer": fmt_cell(r.get("electrolyzer_mw")),
                "Glass/EVA/Frame": fmt_cell(r.get("glass_eva_frames")),
                "FY26 Util %": (f"{r.get('fy26_module_util_pct'):g}%" if isinstance(r.get("fy26_module_util_pct"), (int, float)) else fmt_cell(r.get("fy26_module_util_pct"))),
                "OB (GW)": fmt_cell(r.get("order_book_gw")),
                "OB (₹ Cr)": (f"₹{r.get('order_book_cr'):,.0f} Cr" if isinstance(r.get("order_book_cr"), (int, float)) else fmt_cell(r.get("order_book_cr"))),
                "Freshness": stale,
                "Verified": r.get("last_verified_date", ""),
                "Source": r.get("source_doc", ""),
            })
        mfg_df = pd.DataFrame(display_rows)
        c1, c2, c3 = st.columns([1.8, 1.8, 0.85])
        q_mfg = c1.text_input("Search manufacturer / vertical", key="mfg_search", placeholder="e.g. Waaree, BESS, Unverified")
        all_mfg_cols = list(mfg_df.columns)
        with c2.popover("⚙️ Columns"):
            sel_mfg_cols = st.multiselect("Visible Columns", options=all_mfg_cols, default=all_mfg_cols, key="mfg_cols_pick")
        if q_mfg.strip():
            mask = mfg_df.astype(str).apply(lambda s: s.str.contains(q_mfg.strip(), case=False, na=False)).any(axis=1)
            mfg_df = mfg_df[mask]
        if sel_mfg_cols:
            mfg_df = mfg_df[sel_mfg_cols]
        c3.markdown("<div style='height:27px'></div>", unsafe_allow_html=True)
        c3.download_button(
            "⬇ Download CSV",
            mfg_df.to_csv(index=False).encode("utf-8"),
            file_name="india_solar_10_vertical_capacity.csv",
            mime="text/csv",
            use_container_width=True,
        )

        def style_capacity(val: Any) -> str:
            s = str(val)
            if s == "Unverified" or s == "DATA_STALE":
                return "background-color: #fef3c7; color: #92400e; font-weight: 600;"
            if s == "CURRENT":
                return "background-color: #dcfce7; color: #166534; font-weight: 600;"
            if s == "N/A":
                return "color: #64748b;"
            return ""

        def _num_sum(items: list[dict], key: str) -> tuple[float, int]:
            vals = [float(x[key]) for x in items if isinstance(x.get(key), (int, float))]
            return (sum(vals), len(vals))

        def _parse_iw_gw(items: list[dict]) -> tuple[float, int]:
            import re as _re_iw
            tot, cnt = 0.0, 0
            for x in items:
                raw_iw = str(x.get("ingot_wafer_gw") or "")
                m = _re_iw.search(r"([0-9]+(?:\.[0-9]+)?)\s*GW", raw_iw, flags=_re_iw.I)
                if m:
                    tot += float(m.group(1))
                    cnt += 1
            return (tot, cnt)

        _m_mod, _m_mod_n = _num_sum(mfg_rows, "module_gw_live")
        _m_cell, _m_cell_n = _num_sum(mfg_rows, "cell_gw_live")
        _m_cell_uc, _m_cell_uc_n = _num_sum(mfg_rows, "cell_gw_uc_planned")
        _m_iw, _m_iw_n = _parse_iw_gw(mfg_rows)
        _m_bess, _m_bess_n = _num_sum(mfg_rows, "bess_gwh_live")
        _m_bess_t, _m_bess_t_n = _num_sum(mfg_rows, "bess_gwh_target")
        _m_ob, _m_ob_n = _num_sum(mfg_rows, "order_book_gw")
        _m_ob_cr, _m_ob_cr_n = _num_sum(mfg_rows, "order_book_cr")
        _tot_row = {col: "—" for col in mfg_df.columns}
        if "Ticker" in _tot_row: _tot_row["Ticker"] = "TOTAL"
        if "Company" in _tot_row: _tot_row["Company"] = f"Verified Floor ({len(mfg_rows)} cos)"
        if "Module (GW)" in _tot_row: _tot_row["Module (GW)"] = f"{_m_mod:,.2f} ({_m_mod_n}/{len(mfg_rows)})"
        if "Cell Live (GW)" in _tot_row: _tot_row["Cell Live (GW)"] = f"{_m_cell:,.2f} ({_m_cell_n}/{len(mfg_rows)})"
        if "Cell UC (GW)" in _tot_row: _tot_row["Cell UC (GW)"] = f"{_m_cell_uc:,.2f} ({_m_cell_uc_n}/{len(mfg_rows)})"
        if "Ingot-Wafer" in _tot_row: _tot_row["Ingot-Wafer"] = f"{_m_iw:,.1f} GW UC ({_m_iw_n} cos)"
        if "BESS Live (GWh)" in _tot_row: _tot_row["BESS Live (GWh)"] = f"{_m_bess:,.2f} ({_m_bess_n})"
        if "BESS Target (GWh)" in _tot_row: _tot_row["BESS Target (GWh)"] = f"{_m_bess_t:,.1f} ({_m_bess_t_n})"
        if "OB (GW)" in _tot_row: _tot_row["OB (GW)"] = f"{_m_ob:,.1f} ({_m_ob_n})"
        if "OB (₹ Cr)" in _tot_row: _tot_row["OB (₹ Cr)"] = f"₹{_m_ob_cr:,.0f} Cr ({_m_ob_cr_n})"
        mfg_df_disp = pd.concat([mfg_df, pd.DataFrame([_tot_row])], ignore_index=True)

        # Combined Listed Sector Capacity Strip (0% AI)
        st.markdown("#### Listed Sector Capacity Summary (0% AI — Verified Floor)")
        _cs1, _cs2, _cs3, _cs4, _cs5 = st.columns(5)
        kpi_card(_cs1, "Module Live (GW)", f"{_m_mod:,.1f}", f"{_m_mod_n} verified pure-play", "pos")
        kpi_card(_cs2, "Cell Live / UC (GW)", f"{_m_cell:,.1f} / {_m_cell_uc:,.1f}", "Pure-play core", "mut")
        kpi_card(_cs3, "Ingot-Wafer UC (GW)", f"{_m_iw:,.1f}", f"{_m_iw_n} announced/UC", "amb")
        kpi_card(_cs4, "BESS Mfg (GWh)", f"{_m_bess:,.2f} → {_m_bess_t:,.0f}", "Live → Target GWh", "mut")
        _ipp_all_pure = [r for r in capacity_db.get("ipp", []) if r.get("id") not in {c["id"] for c in companies if "diversified" in (c.get("bucket") or c.get("layer") or "").lower()}]
        _ipp_bess_sum = sum(float(r["deployed_bess_mwh"]) for r in _ipp_all_pure if isinstance(r.get("deployed_bess_mwh"), (int, float)))
        kpi_card(_cs5, "IPP Deployed BESS", f"{_ipp_bess_sum:,.0f} MWh", f"{len(_ipp_all_pure)} pure-play IPPs", "mut")

        st.dataframe(mfg_df_disp.style.map(style_capacity), use_container_width=True, hide_index=True, height=420)

    _giant_ids = {c["id"] for c in companies if "diversified" in (c.get("bucket") or c.get("layer") or "").lower()}
    ipp_rows = [r for r in capacity_db.get("ipp", []) if r.get("id") not in _giant_ids]
    st.markdown(f"### 2. Renewable IPP Developers — Deployed BESS ({len(ipp_rows)} Stocks)")
    src_caption(f"**Source:** Screener.in (Dec 2026) · Note: IPP storage is **Deployed MWh** (distinct from Mfg **GWh**) · Live close as of `{last_trade_date}`")
    if ipp_rows:
        st.dataframe(
            pd.DataFrame([
                {
                    "Ticker": r.get("id"),
                    "Company": r.get("company_name"),
                    "In-House Mfg": comp_by_id.get(r.get("id"), {}).get("in_house_mfg", "N/A (Pure IPP)"),
                    "Operational (MW)": fmt_cell(r.get("operational_mw")),
                    "Solar (MW)": fmt_cell(r.get("solar_mw")),
                    "Under Construction (MW)": fmt_cell(r.get("uc_mw")),
                    "Deployed BESS (MWh)": fmt_cell(r.get("deployed_bess_mwh")),
                    "Close (₹)": f"₹{stock_by_id[r['id']]['last_close']:,.2f}" if (r.get("id") in stock_by_id and stock_by_id[r["id"]].get("last_close")) else "—",
                    "1M %": fmt_pct(stock_by_id.get(r.get("id"), {}).get("ret_1m")),
                    "1Y %": fmt_pct(stock_by_id.get(r.get("id"), {}).get("ret_1y")),
                    "Verified": r.get("last_verified_date"),
                    "Source": r.get("source_doc", ""),
                }
                for r in ipp_rows
            ] + [{
                "Ticker": "TOTAL",
                "Company": f"Pure-Play Floor ({len(ipp_rows)} IPPs)",
                "In-House Mfg": "—",
                "Operational (MW)": f"{sum(float(x['operational_mw']) for x in ipp_rows if isinstance(x.get('operational_mw'), (int, float))):,.0f}",
                "Solar (MW)": f"{sum(float(x['solar_mw']) for x in ipp_rows if isinstance(x.get('solar_mw'), (int, float))):,.0f}",
                "Under Construction (MW)": f"{sum(float(x['uc_mw']) for x in ipp_rows if isinstance(x.get('uc_mw'), (int, float))):,.0f}",
                "Deployed BESS (MWh)": f"{sum(float(x['deployed_bess_mwh']) for x in ipp_rows if isinstance(x.get('deployed_bess_mwh'), (int, float))):,.0f}",
                "Close (₹)": "—", "1M %": "—", "1Y %": "—", "Verified": "—", "Source": "Live sum (0% AI)",
            }]),
            use_container_width=True,
            hide_index=True,
        )

    other_layers = {"Solar EPC & O&M", "Grid & Transformers", "Pumps & BOS"}
    epc_grid_cos = [c for c in companies if (c.get("bucket") or c.get("layer") or "") in other_layers]
    st.markdown(f"### 3. Solar EPC, Grid Transformers & Agri-Pumps ({len(epc_grid_cos)} Stocks)")
    src_caption(f"**Source:** `companies.json` + Yahoo Finance (`yfinance`, close as of `{last_trade_date}`) · Pure-play **28-stock** core (`{len(companies)}` total with Diversified Giants)")
    if epc_grid_cos:
        st.dataframe(
            pd.DataFrame([
                {
                    "Ticker": c.get("id"),
                    "Company": c.get("name"),
                    "Value Chain Layer": c.get("bucket") or c.get("layer"),
                    "In-House Mfg": c.get("in_house_mfg", "N/A"),
                    "Exchange": "BSE" if str(c.get("ticker_yf", "")).endswith(".BO") else "NSE",
                    "Close (₹)": f"₹{stock_by_id[c['id']]['last_close']:,.2f}" if (c.get("id") in stock_by_id and stock_by_id[c["id"]].get("last_close")) else "—",
                    "1D %": fmt_pct(stock_by_id.get(c.get("id"), {}).get("ret_1d")),
                    "1M %": fmt_pct(stock_by_id.get(c.get("id"), {}).get("ret_1m")),
                    "1Y %": fmt_pct(stock_by_id.get(c.get("id"), {}).get("ret_1y")),
                    "DD 52W %": fmt_pct(stock_by_id.get(c.get("id"), {}).get("drawdown_52w_pct")),
                    "Primary Catalyst / Focus": c.get("notes", c.get("sub_theme", "Solar EPC / Grid / Pumps")),
                }
                for c in epc_grid_cos
            ]),
            use_container_width=True,
            hide_index=True,
        )

    _giant_cos = [c for c in companies if c["id"] in _giant_ids]
    if "Diversified Giants" in selected_layers:
        st.markdown(f"### 4. Diversified Giants — Toggleable Bucket ({len(_giant_cos)} Stocks)")
        src_caption(f"**Source:** `companies.json` + Yahoo Finance (`yfinance`, close as of `{last_trade_date}`) · Toggle off in sidebar **Filter Value Chain Layers** · Excluded from pure-play Solar Sub-Index math")
        st.dataframe(
            pd.DataFrame([
                {
                    "Ticker": c.get("id"),
                    "Company": c.get("name"),
                    "Value Chain Layer": c.get("bucket") or c.get("layer"),
                    "In-House Mfg": c.get("in_house_mfg", "N/A"),
                    "Exchange": "BSE" if str(c.get("ticker_yf", "")).endswith(".BO") else "NSE",
                    "Close (₹)": f"₹{stock_by_id[c['id']]['last_close']:,.2f}" if (c.get("id") in stock_by_id and stock_by_id[c["id"]].get("last_close")) else "—",
                    "1D %": fmt_pct(stock_by_id.get(c.get("id"), {}).get("ret_1d")),
                    "1M %": fmt_pct(stock_by_id.get(c.get("id"), {}).get("ret_1m")),
                    "1Y %": fmt_pct(stock_by_id.get(c.get("id"), {}).get("ret_1y")),
                    "DD 52W %": fmt_pct(stock_by_id.get(c.get("id"), {}).get("drawdown_52w_pct")),
                    "Solar Focus / Catalyst": c.get("notes", c.get("sub_theme", "Diversified Energy & Solar")),
                }
                for c in _giant_cos
            ]),
            use_container_width=True,
            hide_index=True,
        )
    else:
        st.caption(f"ℹ️ **4 Diversified Giants** (`RELIANCE`, `TATAPOWER`, `JSWENERGY`, `NTPC`) are hidden. Select **`Diversified Giants`** in the left sidebar → **Filter Value Chain Layers** to display them.")

    with st.expander("📋 Universe Methodology & Exclusion Policy (32 Active / 12 Documented Exclusions)"):
        st.markdown(
            "**Pure-Play Solar Core (28 Stocks):** Included across all charts, sub-indices & leaderboards. "
            "Added in v1.6: `CLEANMAX` (₹15,177 Cr), `UTLSOLAR` (Fujiyama Power Systems, ₹7,898 Cr), `OSWALPUMPS` (₹2,264 Cr), "
            "`GKENERGY` (₹1,523 Cr), `SWELECTES` (₹889 Cr), `ZODIAC` (₹277 Cr).\n\n"
            "**Toggleable Diversified Giants Bucket (4 Stocks, unchecked by default in sidebar):** "
            "`RELIANCE`, `TATAPOWER` (₹1,02,826 Cr), `JSWENERGY` (₹89,378 Cr), `NTPC` (₹3,06,415 Cr) — "
            "kept separate so mega-cap fossil/telecom/retail balance sheets don't distort pure-play Solar Sub-Index math.\n\n"
            "**Documented Exclusions:**\n"
            "- **Distress / Surveillance:** `GENSOL` (₹33 Cr, BZ/GSM distress)\n"
            "- **Micro-Cap / SME (< ₹400 Cr low liquidity):** `APS` (₹351 Cr SME), `GGBL` (₹307 Cr SME), `SAHAJSOLAR` (₹160 Cr SME), `SURANASOL` (₹105 Cr)\n"
            "- **Subsidiary Duplicate:** `WAAREEINDO` (Waaree Group duplicate of `WAAREEENER`/`WAAREERTL`)\n"
            "- **Non-Solar / Wind / EV Pivot:** `NHPC`, `TORNTPOWER`, `UEL`, `KPEL`, `ORIENTGREEN`\n"
            "- **Name-Trap:** `SOLARINDS` (industrial explosives, not PV solar)"
        )

    with st.expander("📜 Append-Only Capacity History Timeline (`capacity_history.jsonl`)"):
        src_caption("**Zero-Deletion Log:** Every approved capacity change is appended permanently with Indian FY `quarter` and old → new values.")
        if history_rows:
            hdf = pd.DataFrame(history_rows).iloc[::-1]
            cols_order = [col for col in ["timestamp_ist", "quarter", "entity_id", "field", "old_value", "new_value", "event", "source"] if col in hdf.columns]
            st.dataframe(hdf[cols_order], use_container_width=True, hide_index=True)
        else:
            st.info("No history entries yet.")


# ==============================================================================
# TAB 2: DESK BRIEF & MARKET PULSE (SINGLE 9-CARD ROW — ZERO DUPLICATES)
# ==============================================================================
with tabs[1]:
    try:
        _ks_hits = st.session_state.get("v198_triggered_ks") or []
        if _ks_hits:
            _ks_msgs = "  |  ".join(f"**{h['company_id']}**: `{h['metric']}={h['live_value']}` ({h['op']} {h['threshold']}, {h['period']})" for h in _ks_hits)
            st.error("🚨 **Kill-Switch Triggered:** " + _ks_msgs)
        from v198_engine import get_earnings_sequence_summary as _gess
        _seq_sum = _gess("Q2 FY27", companies)
        _rep_n = len(_seq_sum["reported"])
        _pen_n = len(_seq_sum["pending_ids"])
        _rt_n = len(_seq_sum["read_through"])
        if _rep_n > 0:
            st.caption(f"⏱ **Earnings Sequence (Q2 FY27):** {_rep_n} Reported · {_pen_n} Pending · {_rt_n} Read-Through Exposed Peers (see Tab 7 Peer Lens)")
    except Exception:
        pass
    sub_indices = prices_db.get("sub_indices", {})
    stocks_raw = prices_db.get("stocks", [])
    idx_series = prices_db.get("index_series", [])

    t_col1, t_col2 = st.columns([2.2, 1])
    sub_choice = t_col1.radio(
        "Solar Sub-Index View",
        options=["all_22", "mfg_10", "epc_ipp_9"],
        format_func=lambda k: {
            "all_22": f"All Value Chain ({len(companies)})",
            "mfg_10": "Pure-Play Manufacturing (10)",
            "epc_ipp_9": "EPC + IPP (9)",
        }[k],
        horizontal=True,
    )
    ret_mode = t_col2.radio(
        "3Y / 5Y Display Mode",
        options=["Absolute %", "CAGR %"],
        horizontal=True,
        help="Applies to 3Y & 5Y returns in both the KPI strip below and the Universe Leaderboard table.",
    )

    stats = sub_indices.get(sub_choice, prices_db.get("solar_index_stats", {}))
    all_stats = prices_db.get("solar_index_stats", {})

    # Top 1D Movers Strip
    if stocks_raw:
        top_strip = sorted(
            [s for s in stocks_raw if s.get("status") in ("OK", "IPO_LT_50D") and s.get("ret_1d") is not None],
            key=lambda x: abs(x["ret_1d"]),
            reverse=True,
        )[:8]
        if top_strip:
            strip_html = " &nbsp;|&nbsp; ".join(
                f"<b>{s['id']}</b> ₹{s['last_close']} <span class='{'pos' if s['ret_1d'] >= 0 else 'neg'}'>{s['ret_1d']:+.2f}%</span>"
                for s in top_strip
            )
            st.markdown(
                f"<div class='panel-card' style='padding:8px 14px; font-size:12px;'>"
                f"<span class='pill pill-slate'>TOP 1D MOVERS (as of {last_trade_date})</span> &nbsp;{strip_html}</div>",
                unsafe_allow_html=True,
            )

    # ONE SINGLE 9-CARD ROW (zero repeated 1M / 3M / 6M / 1Y!)
    tot_const = stats.get("total_constituents") or {"all_22": 22, "mfg_10": 10, "epc_ipp_9": 9}[sub_choice]
    horizons = [
        ("1D", "ret_1d", "nifty500_ret_1d", "n_1d", 1),
        ("1M", "ret_1m", "nifty500_ret_1m", "n_1m", 21),
        ("3M", "ret_3m", "nifty500_ret_3m", "n_3m", 63),
        ("6M", "ret_6m", "nifty500_ret_6m", "n_6m", 126),
        ("1Y", "ret_1y", "nifty500_ret_1y", "n_1y", 252),
        (f"3Y {'CAGR' if ret_mode=='CAGR %' else 'Abs'}", "cagr_3y" if ret_mode == "CAGR %" else "ret_3y", "nifty500_cagr_3y" if ret_mode == "CAGR %" else "nifty500_ret_3y", "n_3y", 756),
        (f"5Y {'CAGR' if ret_mode=='CAGR %' else 'Abs'}", "cagr_5y" if ret_mode == "CAGR %" else "ret_5y", "nifty500_cagr_5y" if ret_mode == "CAGR %" else "nifty500_ret_5y", "n_5y", 1260),
    ]
    hcols = st.columns(9)
    for col, (lbl, skey, bkey, nkey, lb_days) in zip(hcols[:7], horizons):
        sval = stats.get(skey)
        bval = stats.get(bkey)
        n_val = stats.get(nkey)
        cls = "pos" if (sval is not None and sval >= 0) else ("neg" if (sval is not None and sval < 0) else "mut")
        col.markdown(
            f"<div class='hz-card'>"
            f"<div class='hz-lbl'>{lbl}</div>"
            f"<div class='hz-val {cls}'>{fmt_pct(sval)}</div>"
            f"<div class='hz-sub'>N500: {fmt_pct(bval)}<br>n = {n_val if n_val is not None else '—'}/{tot_const}</div>"
            f"</div>",
            unsafe_allow_html=True,
        )

    dd = stats.get("drawdown_52w_pct")
    dd_cls = "neg" if (dd is not None and dd <= -15) else "amb"
    hcols[7].markdown(
        f"<div class='hz-card'>"
        f"<div class='hz-lbl'>DD 52W</div>"
        f"<div class='hz-val {dd_cls}'>{fmt_pct(dd)}</div>"
        f"<div class='hz-sub'>vs 52W High<br>Sub-Index</div>"
        f"</div>",
        unsafe_allow_html=True,
    )
    b50 = all_stats.get("pct_above_50dma")
    cnt50, tot50 = all_stats.get("above_50dma_count", 0), all_stats.get("dma50_total", 0)
    b50_cls = "pos" if (b50 or 0) >= 50 else "neg"
    hcols[8].markdown(
        f"<div class='hz-card'>"
        f"<div class='hz-lbl'>&gt;50-DMA</div>"
        f"<div class='hz-val {b50_cls}'>{f'{b50:.0f}%' if b50 is not None else '—'}</div>"
        f"<div class='hz-sub'>{cnt50}/{tot50} stocks<br>&gt;200D: {all_stats.get('pct_above_200dma', '—')}%</div>"
        f"</div>",
        unsafe_allow_html=True,
    )

    st.markdown("<div style='height:8px'></div>", unsafe_allow_html=True)

    left, right = st.columns([1.6, 1])
    with left:
        st.markdown("#### Equal-Weight Solar Index vs. Nifty 500 & Nifty 50")
        src_caption(f"**Live:** Yahoo Finance (`yfinance`) · Close as of `{last_trade_date}` · Updated `{prices_db.get('updated_at_ist', 'N/A')}` · Rebased to 100")
        tf = st.radio(
            "Chart Timeframe",
            options=["1M", "3M", "6M", "1Y", "3Y", "5Y", "MAX"],
            index=3,
            horizontal=True,
            label_visibility="collapsed",
        )
        if idx_series:
            idf = pd.DataFrame(idx_series)
            idf["date"] = pd.to_datetime(idf["date"])
            col_map = {"all_22": "solar_all", "mfg_10": "solar_mfg", "epc_ipp_9": "solar_epc_ipp"}
            y_col = col_map[sub_choice] if col_map[sub_choice] in idf.columns else "solar_ew"
            days_map = {"1M": 22, "3M": 64, "6M": 127, "1Y": 252, "3Y": 756, "5Y": 1260, "MAX": len(idf)}
            sub_df = idf.tail(days_map[tf]).copy().dropna(subset=[y_col])
            if not sub_df.empty:
                sub_df["solar_rb"] = (sub_df[y_col] / float(sub_df[y_col].iloc[0])) * 100.0
                fig_idx = go.Figure()
                fig_idx.add_trace(go.Scatter(x=sub_df["date"], y=sub_df["solar_rb"], name="Solar Sub-Index (EW)", line=dict(color="#0284c7", width=2.5)))
                if "nifty500" in sub_df.columns and sub_df["nifty500"].notna().any():
                    first_b = float(sub_df["nifty500"].dropna().iloc[0])
                    sub_df["n500_rb"] = (sub_df["nifty500"] / first_b) * 100.0
                    fig_idx.add_trace(go.Scatter(x=sub_df["date"], y=sub_df["n500_rb"], name="Nifty 500", line=dict(color="#475569", width=1.8, dash="dot")))
                if "nifty50" in sub_df.columns and sub_df["nifty50"].notna().any():
                    first_n50 = float(sub_df["nifty50"].dropna().iloc[0])
                    sub_df["n50_rb"] = (sub_df["nifty50"] / first_n50) * 100.0
                    fig_idx.add_trace(go.Scatter(x=sub_df["date"], y=sub_df["n50_rb"], name="Nifty 50", line=dict(color="#059669", width=1.5, dash="dash")))
                fig_idx.update_layout(
                    template="plotly_white",
                    paper_bgcolor="#ffffff",
                    plot_bgcolor="#ffffff",
                    height=330,
                    margin=dict(l=35, r=15, t=44, b=28),
                    legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0, font=dict(size=11)),
                    yaxis_title="Rebased = 100",
                )
                st.plotly_chart(fig_idx, use_container_width=True)
        else:
            st.info("Run the daily GitHub Action to populate `prices_daily.json`.")

    with right:
        st.markdown(f"#### Desk Alerts <span style='font-size:12px; color:#64748b; font-weight:500;'>(as of {last_trade_date})</span>", unsafe_allow_html=True)
        src_caption("**Deterministic Rules:** ≥5% move, ≥2.5x vol, breadth <30%, drawdown ≤-15%")
        alerts = alerts_db.get("alerts", [])
        if alerts:
            for a in alerts[:6]:
                sev = a.get("severity", "MEDIUM")
                cls = "pill-red" if sev == "HIGH" else "pill-amber"
                st.markdown(
                    f"<div class='panel-card' style='padding:9px 12px; margin-bottom:6px;'>"
                    f"<span class='pill {cls}'>{sev}</span> <b>{a.get('entity', '')}</b> — {a.get('message', '')}</div>",
                    unsafe_allow_html=True,
                )
        else:
            st.info("No threshold alerts triggered today.")

        valid_today = [s for s in stocks_raw if s.get("ret_1d") is not None]
        if valid_today:
            best = sorted(valid_today, key=lambda x: x["ret_1d"], reverse=True)[:5]
            worst = sorted(valid_today, key=lambda x: x["ret_1d"])[:5]
            wc1, wc2 = st.columns(2)
            with wc1:
                st.caption(f"Top Gainers (1D · {last_trade_date})")
                for s in best:
                    st.markdown(f"**{s['id']}** <span class='pos'>{s['ret_1d']:+.2f}%</span>", unsafe_allow_html=True)
            with wc2:
                st.caption(f"Top Losers (1D · {last_trade_date})")
                for s in worst:
                    st.markdown(f"**{s['id']}** <span class='neg'>{s['ret_1d']:+.2f}%</span>", unsafe_allow_html=True)

    st.markdown("#### Universe Leaderboard")
    src_caption(f"**Live:** Yahoo Finance (`yfinance`, close as of `{last_trade_date}`) · **Legend:** `DD` = Drawdown from 52W High · `>50` = Above 50-Day Moving Avg (`Y`/`N`) · `Vol` = Today's Volume vs. 20-Day Avg (`1.5x+` = heavy) · Filtered by sidebar layers")
    if stocks_raw:
        k3y = "cagr_3y" if ret_mode == "CAGR %" else "ret_3y"
        k5y = "cagr_5y" if ret_mode == "CAGR %" else "ret_5y"
        lbl_3y = "3Y CAGR" if ret_mode == "CAGR %" else "3Y Abs"
        lbl_5y = "5Y CAGR" if ret_mode == "CAGR %" else "5Y Abs"
        def _short_layer(raw: str) -> str:
            r = (raw or "").lower()
            if "integrated" in r:
                return "Integrated"
            if "ancillary" in r or "module" in r:
                return "Mod & Anc"
            if "pump" in r or "bos" in r:
                return "Pumps/BOS"
            if "epc" in r or "o&m" in r:
                return "EPC/O&M"
            if "grid" in r or "transform" in r:
                return "Grid/T&D"
            if "ipp" in r or "renew" in r:
                return "IPP"
            return (raw or "Other")[:10]

        def _short_co(name: str) -> str:
            s = _re.sub(r"\s*(Limited|Ltd\.?|India|\(India\)|Technologies|Renewables|Energy|Energies|Photovoltaic Power|Solar System|System)\s*", " ", name or "", flags=_re.I)
            s = _re.sub(r"\s+", " ", s).strip()
            return s if len(s) >= 3 else (name or "")[:14]

        lb_rows = []
        for s in stocks_raw:
            sid = s.get("id", "")
            c = comp_by_id.get(sid, {})
            full_layer = c.get("bucket") or c.get("layer") or s.get("layer") or "Other"
            if selected_layers and full_layer not in selected_layers:
                continue
            vr = s.get("vol_vs_20d")
            abv50 = s.get("above_50dma")
            badge_50 = "Y" if abv50 is True else ("N" if abv50 is False else "—")
            lb_rows.append({
                "Ticker": sid,
                "Company": _short_co(c.get("name") or s.get("name") or sid),
                "Layer": _short_layer(full_layer),
                "Close": s.get("last_close"),
                "1D": s.get("ret_1d"),
                "1M": s.get("ret_1m"),
                "3M": s.get("ret_3m"),
                "6M": s.get("ret_6m"),
                "1Y": s.get("ret_1y"),
                "3Y": s.get(k3y),
                "5Y": s.get(k5y),
                "DD": s.get("drawdown_52w_pct"),
                ">50": badge_50,
                "Vol": (f"{float(vr):.1f}x" if vr is not None else "—"),
            })
        lb_df = pd.DataFrame(lb_rows)
        sc1, sc2, sc3 = st.columns([1.8, 1.8, 0.85])
        q_lb = sc1.text_input("Search ticker or company", key="lb_search", placeholder="e.g. WAAREE, EPC, KPI")
        if not lb_df.empty:
            all_lb_cols = list(lb_df.columns)
            with sc2.popover("⚙️ Columns"):
                sel_lb_cols = st.multiselect("Visible Columns", options=all_lb_cols, default=all_lb_cols, key="lb_cols_pick")
            if q_lb.strip():
                mask = lb_df.astype(str).apply(lambda col: col.str.contains(q_lb.strip(), case=False, na=False)).any(axis=1)
                lb_df = lb_df[mask]
            if sel_lb_cols:
                lb_df = lb_df[sel_lb_cols]
        else:
            sc2.empty()
        sc3.markdown("<div style='height:27px'></div>", unsafe_allow_html=True)
        sc3.download_button(
            "⬇ Download CSV",
            lb_df.to_csv(index=False).encode("utf-8"),
            file_name="india_solar_leaderboard.csv",
            mime="text/csv",
            use_container_width=True,
        )

        def style_ret(v: Any) -> str:
            if v is None or (isinstance(v, float) and pd.isna(v)):
                return "color: #64748b;"
            try:
                fv = float(v)
                if fv > 0:
                    return "color: #15803d; font-weight: 600;"
                if fv < 0:
                    return "color: #dc2626; font-weight: 600;"
            except Exception:
                pass
            return ""

        def style_dma(v: Any) -> str:
            if v in ("YES", "Y"):
                return "background-color: #dcfce7; color: #166534; font-weight: 700;"
            if v in ("NO", "N"):
                return "background-color: #fee2e2; color: #991b1b; font-weight: 700;"
            return "background-color: #f1f5f9; color: #475569;"

        if lb_df.empty:
            st.info("No stocks match your current layer filter or search query.")
        else:
            ret_cols = [c for c in lb_df.columns if c in ("1D", "1M", "3M", "6M", "1Y", "3Y", "5Y", "DD")]
            styler = lb_df.style
            if ret_cols:
                styler = styler.map(style_ret, subset=ret_cols)
            if ">50" in lb_df.columns:
                styler = styler.map(style_dma, subset=[">50"])
            fmt_dict = {c: (lambda x: "—" if pd.isna(x) else f"{x:+.1f}%") for c in ret_cols}
            if "Close" in lb_df.columns:
                fmt_dict["Close"] = lambda x: "—" if pd.isna(x) else f"₹{x:,.1f}"
            st.dataframe(
                styler.format(fmt_dict, na_rep="—"),
                use_container_width=True,
                hide_index=True,
                height=500,
                column_config={
                    "Ticker": st.column_config.TextColumn("Ticker", width="small"),
                    "Company": st.column_config.TextColumn("Company", width="medium"),
                    "Layer": st.column_config.TextColumn("Layer", width="medium"),
                    "Close": st.column_config.TextColumn("Close (₹)", width="small"),
                    ">50D": st.column_config.TextColumn(">50D", width="small"),
                    "Vol/20D": st.column_config.TextColumn("Vol/20D", width="small"),
                },
            )


# ==============================================================================
# TAB 3: GLOBAL INPUT PRICES (5Y) & FY28E PROJECTED EBITDA SIMULATOR
# ==============================================================================
with tabs[2]:
    left_p, right_p = st.columns([1.25, 1])
    with left_p:
        st.markdown("### 5Y Input Prices (2022–2026) & India DCR Premium")
        src_caption(
            "**Verified Benchmarks:** [Bernreuter Research (Dec 23, 2026)](https://www.bernreuter.com/polysilicon/price-trend/) · "
            "[IMARC Group (Dec 2026)](https://www.imarcgroup.com/polysilicon-price-trend) · "
            "**Editable History:** `data/input_prices.csv` (**Append-Only**)"
        )
        st.warning("⚠ Starter placeholder data — hand-entered seed prices & FX values. Last verified: Dec 2026.")
        curr_mode = st.radio(
            "Display Currency (updates KPIs, Both Charts & Table)",
            options=["INR (₹)", "USD ($)", "Both (₹ & $)"],
            horizontal=True,
        )
        if not input_df.empty:
            pdf = input_df.copy()
            pdf["poly_inr_kg"] = pdf["polysilicon_usd_kg"] * pdf["usd_inr"]
            pdf["global_mod_inr_w"] = pdf["module_global_usd_w"] * pdf["usd_inr"]
            pdf["cell_inr_w"] = pdf["topcon_cell_usd_w"] * pdf["usd_inr"]
            pdf["dcr_mod_usd_w"] = pdf["india_dcr_module_inr_w"] / pdf["usd_inr"]
            pdf["dcr_prem_inr_w"] = pdf["india_dcr_module_inr_w"] - pdf["global_mod_inr_w"]
            pdf["dcr_prem_usd_w"] = pdf["dcr_mod_usd_w"] - pdf["module_global_usd_w"]
            pdf["dcr_prem_pct"] = (pdf["dcr_prem_inr_w"] / pdf["global_mod_inr_w"]) * 100.0

            latest = pdf.iloc[-1]
            m1, m2, m3 = st.columns(3)
            if curr_mode == "INR (₹)":
                kpi_card(m1, "Polysilicon Spot", f"₹{latest['poly_inr_kg']:,.0f}/kg", f"Bernreuter Dec '26 (${latest['polysilicon_usd_kg']:.2f}/kg)")
                kpi_card(m2, "DCR Premium", f"₹{latest['dcr_prem_inr_w']:.2f}/W", f"+{latest['dcr_prem_pct']:.1f}% vs Global")
                kpi_card(m3, "TOPCon Cell", f"₹{latest['cell_inr_w']:.2f}/W", f"${latest['topcon_cell_usd_w']:.3f}/W spot")
            elif curr_mode == "USD ($)":
                kpi_card(m1, "Polysilicon Spot", f"${latest['polysilicon_usd_kg']:.2f}/kg", "Bernreuter Dec '26")
                kpi_card(m2, "DCR Premium", f"${latest['dcr_prem_usd_w']:.3f}/W", f"+{latest['dcr_prem_pct']:.1f}% vs Global")
                kpi_card(m3, "TOPCon Cell", f"${latest['topcon_cell_usd_w']:.3f}/W", f"₹{latest['cell_inr_w']:.2f}/W equiv")
            else:
                kpi_card(m1, "Polysilicon Spot", f"${latest['polysilicon_usd_kg']:.2f}/kg", f"₹{latest['poly_inr_kg']:,.0f}/kg · Bernreuter Dec '26")
                kpi_card(m2, "DCR Premium", f"₹{latest['dcr_prem_inr_w']:.2f}/W", f"${latest['dcr_prem_usd_w']:.3f}/W (+{latest['dcr_prem_pct']:.1f}%)")
                kpi_card(m3, "TOPCon Cell", f"${latest['topcon_cell_usd_w']:.3f}/W", f"₹{latest['cell_inr_w']:.2f}/W")

            show_inr_chart = curr_mode in ("INR (₹)", "Both (₹ & $)")
            fig_p = go.Figure()
            if show_inr_chart:
                fig_p.add_trace(go.Scatter(x=pdf["month"], y=pdf["india_dcr_module_inr_w"], name="India DCR Module (₹/W)", line=dict(color="#f59e0b", width=2.5), mode="lines+markers"))
                fig_p.add_trace(go.Scatter(x=pdf["month"], y=pdf["global_mod_inr_w"], name="Global Module (₹/W)", line=dict(color="#0284c7", width=2.2), mode="lines+markers"))
                fig_p.add_trace(go.Scatter(x=pdf["month"], y=pdf["cell_inr_w"], name="TOPCon Cell (₹/W)", line=dict(color="#16a34a", width=2), mode="lines+markers"))
                ytitle = "₹ / W"
            else:
                fig_p.add_trace(go.Scatter(x=pdf["month"], y=pdf["dcr_mod_usd_w"], name="India DCR Module ($/W)", line=dict(color="#f59e0b", width=2.5), mode="lines+markers"))
                fig_p.add_trace(go.Scatter(x=pdf["month"], y=pdf["module_global_usd_w"], name="Global Module ($/W)", line=dict(color="#0284c7", width=2.2), mode="lines+markers"))
                fig_p.add_trace(go.Scatter(x=pdf["month"], y=pdf["topcon_cell_usd_w"], name="TOPCon Cell ($/W)", line=dict(color="#16a34a", width=2), mode="lines+markers"))
                ytitle = "$ / W"
            fig_p.update_layout(
                template="plotly_white",
                paper_bgcolor="#ffffff",
                plot_bgcolor="#ffffff",
                height=280,
                margin=dict(l=35, r=15, t=44, b=28),
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0, font=dict(size=10.5)),
                yaxis_title=ytitle,
            )
            st.plotly_chart(fig_p, use_container_width=True)

            # Mini Polysilicon chart synced to currency toggle!
            fig_poly = go.Figure()
            poly_y = pdf["poly_inr_kg"] if show_inr_chart else pdf["polysilicon_usd_kg"]
            poly_unit = "₹/kg" if show_inr_chart else "$/kg"
            fig_poly.add_trace(go.Scatter(
                x=pdf["month"], y=poly_y,
                name=f"Polysilicon ({poly_unit})",
                line=dict(color="#7c3aed", width=2.2),
                fill="tozeroy",
                fillcolor="rgba(124,58,237,0.08)",
                mode="lines+markers",
            ))
            fig_poly.update_layout(
                title=dict(text=f"Polysilicon Spot Trend ({poly_unit}) — Bernreuter / IMARC", font=dict(size=12, color="#0f172a")),
                template="plotly_white",
                paper_bgcolor="#ffffff",
                plot_bgcolor="#ffffff",
                height=180,
                margin=dict(l=35, r=15, t=34, b=24),
                yaxis_title=poly_unit,
            )
            st.plotly_chart(fig_poly, use_container_width=True)

            with st.expander("➕ Append New Price Rows (CSV Upload — Zero Deletion)"):
                up_csv = st.file_uploader("Upload CSV with matching columns (`month,polysilicon_usd_kg,...`)", type=["csv"], key="price_csv_up")
                if up_csv is not None and st.button("Append Rows to input_prices.csv"):
                    try:
                        new_df = pd.read_csv(up_csv)
                        combined = pd.concat([input_df, new_df], ignore_index=True)
                        combined = combined.drop_duplicates(subset=["month"], keep="last").sort_values("month")
                        combined.to_csv(input_prices_path, index=False)
                        append_changelog("APPEND_PRICES_CSV", "input_prices.csv", "SECTOR", f"Appended/updated {len(new_df)} price rows.")
                        st.success(f"Appended {len(new_df)} rows cleanly! Reloading...")
                        st.rerun()
                    except Exception as e:
                        st.error(f"Could not append CSV: {e}")

            # Compact scrollbar-free price history table synced with currency toggle
            show_all_hist = st.checkbox("Show full history (2023–present)", value=False, key="p_hist_all")
            pdf_show = pdf.copy() if show_all_hist else pdf.tail(6).copy()
            st.caption("Tip: Use the **INR (₹) / USD ($) / Both** toggle at the top of Tab 3 to switch charts & this table together.")
            if curr_mode == "INR (₹)":
                tbl_df = pd.DataFrame({
                    "Month": pdf_show["month"],
                    "Polysilicon (₹/kg)": pdf_show["poly_inr_kg"].round(0),
                    "TOPCon Cell (₹/W)": pdf_show["cell_inr_w"].round(2),
                    "Global Module (₹/W)": pdf_show["global_mod_inr_w"].round(2),
                    "India DCR Module (₹/W)": pdf_show["india_dcr_module_inr_w"].round(2),
                    "USD/INR": pdf_show["usd_inr"].round(1),
                })
            elif curr_mode == "USD ($)":
                tbl_df = pd.DataFrame({
                    "Month": pdf_show["month"],
                    "Polysilicon ($/kg)": pdf_show["polysilicon_usd_kg"].round(2),
                    "TOPCon Cell ($/W)": pdf_show["topcon_cell_usd_w"].round(3),
                    "Global Module ($/W)": pdf_show["module_global_usd_w"].round(3),
                    "India DCR Module ($/W)": pdf_show["dcr_mod_usd_w"].round(3),
                    "USD/INR": pdf_show["usd_inr"].round(1),
                })
            else:
                tbl_df = pd.DataFrame({
                    "Month": pdf_show["month"],
                    "Poly $": pdf_show["polysilicon_usd_kg"].round(1),
                    "Poly ₹": pdf_show["poly_inr_kg"].round(0),
                    "Cell $": pdf_show["topcon_cell_usd_w"].round(3),
                    "Cell ₹": pdf_show["cell_inr_w"].round(2),
                    "DCR ₹": pdf_show["india_dcr_module_inr_w"].round(1),
                    "FX": pdf_show["usd_inr"].round(1),
                })
            if show_all_hist:
                st.dataframe(tbl_df, use_container_width=True, hide_index=True, height=360)
            else:
                _ths = "".join(f"<th style='padding:6px 8px; text-align:right; border-bottom:1px solid #cbd5e1; background:#f8fafc; font-weight:600; color:#334155;'>{c}</th>" for c in tbl_df.columns)
                _trs = []
                for _, _r in tbl_df.iterrows():
                    _tds = "".join(
                        f"<td style='padding:5px 8px; text-align:{'left' if idx==0 else 'right'}; border-bottom:1px solid #f1f5f9; color:#0f172a;'>{_r[c]}</td>"
                        for idx, c in enumerate(tbl_df.columns)
                    )
                    _trs.append(f"<tr>{_tds}</tr>")
                st.markdown(
                    f"<table style='width:100%; border-collapse:collapse; font-size:11.5px; background:#fff; border:1px solid #e2e8f0; border-radius:6px; overflow:hidden;'>"
                    f"<thead><tr>{_ths}</tr></thead><tbody>{''.join(_trs)}</tbody></table>",
                    unsafe_allow_html=True,
                )

    with right_p:
        st.markdown("### Company-Preset FY28E Projected EBITDA Simulator")
        src_caption("**Deterministic Model:** Auto-fills GW capacity & FY26 util % from `capacity_gw.json` · *Ceteris Paribus* scenario")
        st.warning("⚠ Starter placeholder data — input prices & FX seed values are illustrative placeholders until live feed is wired.")
        sim_cos = [r for r in capacity_db.get("manufacturing", []) if isinstance(r.get("module_gw_live"), (int, float)) and r["module_gw_live"] > 0]
        preset_id = st.selectbox(
            "Select Manufacturer Preset",
            options=[r["id"] for r in sim_cos],
            format_func=lambda x: f"{x} — {next((r['company_name'] for r in sim_cos if r['id']==x), x)}",
        )
        preset = next((r for r in sim_cos if r["id"] == preset_id), sim_cos[0])
        cap_gw = float(preset.get("module_gw_live", 5.0))
        def_util = float(preset["fy26_module_util_pct"]) if isinstance(preset.get("fy26_module_util_pct"), (int, float)) else 70.0
        def_captive = float(preset.get("default_captive_cell_pct", 25.0))
        def_asp = float(preset.get("default_asp_inr_w", 20.0))

        qtr_info = LATEST_QTR_UTIL_NOTES.get(preset_id)
        if qtr_info:
            st.markdown(
                f"<div class='panel-card' style='padding:8px 12px; font-size:11.5px; border-left:3px solid #f59e0b;'>"
                f"<b>Installed Capacity:</b> {cap_gw:.2f} GW &nbsp;|&nbsp; "
                f"<b>FY26 Full-Year Util:</b> {def_util:.1f}% &nbsp;|&nbsp; "
                f"<b>Latest Qtr Util ({qtr_info['qtr']}):</b> ~{qtr_info['util_pct']:.0f}%<br>"
                f"<span style='color:#64748b;'>{qtr_info['note']} Source: {preset.get('source_doc', '')}</span></div>",
                unsafe_allow_html=True,
            )
        else:
            st.caption(f"Installed Module Capacity: **{cap_gw:.2f} GW** · FY26 Actual Util: **{def_util:.1f}%** · Latest Qtr Util: *Unverified (update via Tab 5 concall)* · Source: {preset.get('source_doc', '')}")

        eff_util = st.slider(
            "Effective FY28E Utilization (%)", 20.0, 100.0, min(95.0, def_util), 1.0,
            help="Annual % of installed module capacity actually sold. Find in Concall / Investor Presentation (Volume Sold ÷ Nameplate GW).",
        )
        module_asp = st.slider(
            "Blended Module ASP (₹/W)", 12.0, 32.0, def_asp, 0.25,
            help="Average selling price per Watt across DCR domestic, non-DCR & export orders. Check Revenue ÷ MW Sold in Concall.",
        )
        captive_pct = st.slider(
            "Captive Cell Share (%)", 0.0, 100.0, def_captive, 5.0,
            help="% of modules made using your own in-house solar cells instead of imported cells. Higher share protects ALMM List-II margins.",
        )
        bought_cell_usd = st.slider(
            "Bought Cell Cost ($/W)", 0.020, 0.090, 0.032, 0.002, format="%.3f",
            help="FOB import price of third-party solar cells in $/W before 27.5% BCD+AIDC duty. Track via Bernreuter/IMARC/InfoLink or Concalls.",
        )
        cell_duty_pct = st.slider(
            "Cell Import Duty % (BCD + SWS)", 0.0, 45.0, 27.5, 0.5,
            help="Effective customs duty applied on imported solar cells (default 27.5% = 25% BCD + 2.5% SWS).",
        )
        usd_inr = st.slider(
            "USD / INR", 78.0, 92.0, 84.8, 0.2,
            help="Exchange rate used to convert imported cell $/W cost into ₹/W.",
        )
        other_bom_move = st.slider(
            "Other BOM / Wafer Cost Move (₹/W)", -3.0, 3.0, 0.0, 0.1,
            help="Change in glass, EVA, backsheet, aluminum frame & wafer costs vs base (₹6.20/W). Find in Annual Report Note: 'Cost of Materials Consumed'.",
        )
        opex_inr_w = st.slider(
            "Fixed Opex & Conversion (₹/W)", 1.5, 6.0, 3.0, 0.1,
            help="Employee + power + manufacturing + SG&A cost per Watt. Compute from Annual Report: (Employee + Other Expenses) ÷ Watts Sold.",
        )
        scenario_note = st.text_input("Scenario Note (editable)", value="Base FY28E Ceteris Paribus — assumes ALMM List-II spread holds")

        sales_gw = cap_gw * (eff_util / 100.0)
        rev_cr = sales_gw * module_asp * 100.0
        captive_cell_inr_w = 5.5 + other_bom_move * 0.4
        bought_cell_inr_w = bought_cell_usd * usd_inr * (1.0 + cell_duty_pct / 100.0)
        blended_cell_inr_w = (captive_pct / 100.0) * captive_cell_inr_w + (1.0 - captive_pct / 100.0) * bought_cell_inr_w
        non_cell_bom_inr_w = 6.2 + other_bom_move
        total_cost_inr_w = blended_cell_inr_w + non_cell_bom_inr_w + opex_inr_w
        ebitda_inr_w = module_asp - total_cost_inr_w
        ebitda_cr = sales_gw * ebitda_inr_w * 100.0
        ebitda_margin = (ebitda_cr / rev_cr * 100.0) if rev_cr else 0.0
        ebitda_per_mw = (ebitda_cr / (sales_gw * 1000.0)) if sales_gw > 0 else 0.0

        o1, o2 = st.columns(2)
        kpi_card(o1, "Projected Revenue (FY28E)", f"₹{rev_cr:,.0f} Cr", f"Sales Vol: {sales_gw:.2f} GW", "mut")
        kpi_card(o2, "Projected EBITDA (FY28E)", f"₹{ebitda_cr:,.0f} Cr", f"Margin: {ebitda_margin:.1f}% · ₹{ebitda_per_mw:.2f} Cr/MW", "pos" if ebitda_cr > 0 else "neg")
        st.markdown(
            f"<div class='panel-card' style='font-size:11.5px;'>"
            f"<b>Cost Stack (₹/W):</b> Blended Cell ₹{blended_cell_inr_w:.2f} + Non-Cell BOM ₹{non_cell_bom_inr_w:.2f} + Opex ₹{opex_inr_w:.2f} = <b>₹{total_cost_inr_w:.2f}/W</b> "
            f"&rarr; EBITDA Spread <b>₹{ebitda_inr_w:+.2f}/W</b><br>"
            f"<i>Note: {scenario_note}</i></div>",
            unsafe_allow_html=True,
        )


    render_conversion_spread_panel()
    render_ev_gw_and_sensitivity_panel(companies)

# ==============================================================================
# TAB 4: POLICY & SCHEMES INTELLIGENCE DESK
# ==============================================================================
    render_price_benchmarks_panel()

with tabs[3]:
    st.markdown("### Policy, Schemes & Regulatory Intelligence Desk")
    src_caption("**Official Sources:** MNRE, PIB, CBIC (Union Budget 2025-26), Rajya Sabha replies & Energy Solutions Intelligence (Dec 2026)")

    # BLOCK 1: Live Policy News Strip with Date Filter & Newest-First Sort
    with st.expander("📡 Live Policy News Radar (Google News RSS — Auto-Refresh 30 min · Send to Tab 9 Inbox)", expanded=True):
        rc1, rc2 = st.columns([2.2, 1])
        rss_topic = rc1.selectbox(
            "Track Policy Keyword",
            options=[
                "PM-KUSUM solar scheme India",
                "ALMM solar list India MNRE",
                "PM-Surya Ghar rooftop solar India",
                "solar BCD tariff India budget",
                "BESS viability gap funding India",
                "PLI solar PV India MNRE",
            ],
            index=0,
        )
        rss_window = rc2.selectbox(
            "Date Window",
            options=["1d", "3d", "7d", "30d", "90d"],
            format_func=lambda w: {"1d": "Last 24 Hours", "3d": "Last 3 Days", "7d": "Last 7 Days", "30d": "Last 30 Days", "90d": "Last 90 Days"}[w],
            index=3,
        )
        rss_items = fetch_policy_rss(rss_topic, window=rss_window, max_items=20)
        if rss_items:
            status_by_title: dict[str, str] = {}
            for x in pending_db.get("proposed_updates", []):
                fld = x.get("field", "")
                st_val = x.get("status", "")
                if st_val == "PENDING" or fld not in status_by_title:
                    status_by_title[fld] = st_val
            for idx_n, it in enumerate(rss_items):
                nc1, nc2 = st.columns([4.1, 1.2])
                nc1.markdown(
                    f"<div class='panel-card' style='padding:7px 11px; margin-bottom:5px; font-size:12px;'>"
                    f"<a href='{it['link']}' target='_blank'>{it['title']}</a><br>"
                    f"<span style='font-size:10.5px; color:#64748b;'>{it['source']} · {it['pub_date']}</span></div>",
                    unsafe_allow_html=True,
                )
                prev_st = status_by_title.get(it["title"][:80])
                is_pending = prev_st == "PENDING"
                btn_lbl = "✓ In Inbox" if is_pending else ("↺ Re-send to Inbox" if prev_st == "DISMISSED" else "+ Send to Inbox")
                if nc2.button(btn_lbl, key=f"rss_{rss_window}_{idx_n}_{abs(hash(it['title'])) % 99999}", disabled=is_pending, use_container_width=True):
                    p_live = load_json("pending_updates.json", {"schema_version": "1.4", "proposed_updates": [], "contradictions": [], "suggested_charts": []})
                    p_live.setdefault("proposed_updates", []).append({
                        "id": f"pol_{int(datetime.now().timestamp())}_{idx_n}",
                        "created_at_ist": datetime.now(IST).strftime("%Y-%m-%d %H:%M IST"),
                        "origin_tab": "Tab 4",
                        "item_type": "POLICY_SIGNAL",
                        "priority": "HIGH" if any(k in it["title"].lower() for k in ("stop", "pause", "extend", "restart", "ban", "tariff", "almm")) else "MEDIUM",
                        "status": "PENDING",
                        "target_file": "policy_events.json",
                        "entity_id": "POLICY",
                        "field": it["title"][:80],
                        "current_value": "Live News",
                        "proposed_value": f"{it['source']} ({it['pub_date']})",
                        "citation": it["link"],
                        "note": f"Keyword: {rss_topic}",
                    })
                    save_json("pending_updates.json", p_live)
                    append_changelog("STAGE_POLICY_NEWS", "pending_updates.json", "POLICY", f"Staged news item: {it['title'][:60]}")
                    st.toast("Sent to Tab 9: Data Inbox!")
                    st.rerun()
        else:
            st.caption("No live RSS items returned for this window. Try expanding to Last 30 Days or Last 90 Days.")

    # BLOCK 2: Sort & Filter + Matrix + 2-Column Compact Cards with Full-Detail Modal
    pf1, pf2 = st.columns([2.2, 1.2])
    status_filter = pf1.multiselect(
        "Filter by Status",
        options=["ACTIVE", "PAUSED", "RESTARTING", "UPCOMING", "WATCH"],
        default=["ACTIVE", "PAUSED", "RESTARTING", "UPCOMING", "WATCH"],
    )
    sort_mode = pf2.selectbox(
        "Sort Schemes By",
        options=["Most Watched / Impact", "Largest Outlay (₹ Cr)", "Next Cutoff Soonest", "Newest Start Date"],
        index=0,
    )
    filtered_pol = [e for e in policy_events if e.get("status", "ACTIVE") in status_filter]
    if sort_mode == "Most Watched / Impact":
        filtered_pol.sort(key=lambda e: e.get("impact_rank", 99))
    elif sort_mode == "Largest Outlay (₹ Cr)":
        filtered_pol.sort(key=lambda e: -float(e.get("outlay_cr_sort", 0)))
    elif sort_mode == "Next Cutoff Soonest":
        def _cut_key(e):
            ed = str(e.get("end_date", ""))
            return ed if _re.match(r"^\d{4}-\d{2}-\d{2}$", ed) else "9999-12-31"
        filtered_pol.sort(key=_cut_key)
    else:
        filtered_pol.sort(key=lambda e: str(e.get("date", "")), reverse=True)

    if filtered_pol:
        st.dataframe(
            pd.DataFrame([
                {
                    "Scheme / Rule": e.get("title"),
                    "Highlight": e.get("outlay_badge") or e.get("budget_outlay"),
                    "Status": e.get("status"),
                    "Start Date": fmt_human_date(e.get("date")),
                    "End / Next Cutoff": fmt_human_date(e.get("end_date", "Ongoing")),
                    "Actual Delivered So Far": e.get("actual_delivered", "—"),
                    "Winners": ", ".join(e.get("winners_tickers", [])),
                    "Official Link": e.get("source_url", ""),
                }
                for e in filtered_pol
            ]),
            use_container_width=True,
            hide_index=True,
            height=300,
            column_config={"Official Link": st.column_config.LinkColumn("Source", display_text="Open ↗")},
        )

        # 2-Column Compact Card Grid + Click-to-Open Full Details Modal
        for i in range(0, len(filtered_pol), 2):
            cols_row = st.columns(2)
            for j in range(2):
                if i + j >= len(filtered_pol):
                    continue
                e = filtered_pol[i + j]
                with cols_row[j]:
                    stt = e.get("status", "ACTIVE")
                    pcls = {"ACTIVE": "pill-green", "RESTARTING": "pill-blue", "UPCOMING": "pill-amber", "PAUSED": "pill-red", "WATCH": "pill-red"}.get(stt, "pill-slate")
                    badge = e.get("outlay_badge") or e.get("budget_outlay", "")
                    winners_html = " ".join(f"<span class='pill pill-green'>{t}</span>" for t in e.get("winners_tickers", [])[:5])
                    pressured_html = " ".join(f"<span class='pill pill-red'>{t}</span>" for t in e.get("pressured_tickers", [])[:5])
                    src_url = e.get("source_url", "")
                    src_html = f"<a href='{src_url}' target='_blank'>{e.get('source', 'Source')} ↗</a>" if src_url else e.get("source", "")
                    st.markdown(
                        f"<div class='panel-card' style='margin-bottom:4px; min-height:178px;'>"
                        f"<div style='margin-bottom:5px;'>"
                        f"<span class='pill {pcls}'>{stt}</span>"
                        f"<span class='pill pill-slate'>{fmt_human_date(e.get('date'))} &rarr; {fmt_human_date(e.get('end_date','Ongoing'))}</span>"
                        f"</div>"
                        f"<div style='font-size:14.5px; font-weight:700; color:#0f172a; margin-bottom:4px;'>"
                        f"{e.get('title', '')} &nbsp;<span class='pill pill-outlay'>{badge}</span></div>"
                        f"<div style='font-size:12px; color:#334155; margin-bottom:6px; line-height:1.4;'>{e.get('summary', '')}</div>"
                        f"<div style='font-size:11px; margin-bottom:4px;'><b>Actual:</b> {e.get('actual_delivered', '—')}</div>"
                        f"<div style='font-size:10.5px;'><b>Winners:</b> {winners_html or '—'} "
                        f"{'&nbsp;<b>Pressured:</b> ' + pressured_html if pressured_html else ''} &nbsp;|&nbsp; {src_html}</div>"
                        f"</div>",
                        unsafe_allow_html=True,
                    )
                    if st.button("Open Full Details →", key=f"pol_det_{i+j}_{e.get('title','')[:15]}", use_container_width=True):
                        show_scheme_modal(e)

    # BLOCK 3: Policy Event-Study (Milestone Dropdown + 1D % + Exact Returns Passed to Gemini!)
    st.markdown("### Policy Event-Study (0% AI — Pure Python) & Cross-Tab AI Analyst")

    # All-Schemes Auto-Summary Table (0% AI)
    if stock_hist_path.exists():
        shdf_all = pd.read_csv(stock_hist_path, parse_dates=["date"]).set_index("date").sort_index()
        with st.expander("📊 All Schemes × All Milestones Auto-Summary (0% AI — Click to Expand)", expanded=True):
            st.caption("Automatically recomputes every scheme & milestone whenever dates change. Large **`Pre -5D %`** indicates the market moved *before* that milestone date.")
            sum_rows = []
            for _ev in policy_events:
                _tks = [t for t in dict.fromkeys(_ev.get("winners_tickers", []) + _ev.get("pressured_tickers", [])) if t in shdf_all.columns]
                if not _tks:
                    continue
                for _ms in _ev.get("timeline", []):
                    _mdt = _ms.get("date", "")
                    try:
                        _tdt = pd.to_datetime(_mdt)
                        _aft = shdf_all.loc[shdf_all.index >= _tdt]
                        if _aft.empty:
                            continue
                        _t0i = shdf_all.index.get_loc(_aft.index[0])
                        if (_aft.index[0] - _tdt).days > 10:
                            continue
                        _bi = max(0, _t0i - 1)
                        def _avg_ret(_off_idx: int) -> float | None:
                            if _off_idx < 0 or _off_idx >= len(shdf_all):
                                return None
                            vals = []
                            for _tk in _tks:
                                _pb = shdf_all[_tk].iloc[_bi]
                                _pe = shdf_all[_tk].iloc[_off_idx]
                                if pd.notna(_pb) and _pb > 0 and pd.notna(_pe):
                                    vals.append((_pe / _pb - 1.0) * 100.0)
                            return (sum(vals) / len(vals)) if vals else None
                        def _pre5_ret(_base_i: int, _look_i: int) -> float | None:
                            if _look_i < 0 or _base_i < 0 or _look_i >= len(shdf_all):
                                return None
                            vals = []
                            for _tk in _tks:
                                _p_early = shdf_all[_tk].iloc[_look_i]
                                _p_base = shdf_all[_tk].iloc[_base_i]
                                if pd.notna(_p_early) and _p_early > 0 and pd.notna(_p_base):
                                    vals.append((_p_base / _p_early - 1.0) * 100.0)
                            return (sum(vals) / len(vals)) if vals else None
                        _pre5 = _pre5_ret(_bi, _bi - 5)
                        _d0 = _avg_ret(_t0i)
                        _w1 = _avg_ret(_t0i + 5)
                        _m1 = _avg_ret(_t0i + 21)
                        _lat = _avg_ret(len(shdf_all) - 1)
                        # Best / worst on Day 0
                        _d0_map = {}
                        for _tk in _tks:
                            _pb = shdf_all[_tk].iloc[_bi]
                            _pe = shdf_all[_tk].iloc[_t0i]
                            if pd.notna(_pb) and _pb > 0 and pd.notna(_pe):
                                _d0_map[_tk] = (_pe / _pb - 1.0) * 100.0
                        _best = max(_d0_map.items(), key=lambda x: x[1]) if _d0_map else None
                        _worst = min(_d0_map.items(), key=lambda x: x[1]) if _d0_map else None
                        sum_rows.append({
                            "Scheme": _ev["title"][:30],
                            "Milestone": f"{_ms.get('event','')[:26]} ({_ms.get('date_type','Event')})",
                            "Date": fmt_human_date(_mdt),
                            "Pre -5D %": f"{_pre5:+.1f}%" if _pre5 is not None else "—",
                            "Event Day %": f"{_d0:+.1f}%" if _d0 is not None else "—",
                            "Anomaly": "⚠ Pre-Move" if (_pre5 is not None and abs(_pre5) >= 5.0 and (_d0 is None or abs(_d0) < 2.5)) else "—",
                            "1W %": f"{_w1:+.1f}%" if _w1 is not None else "—",
                            "1M %": f"{_m1:+.1f}%" if _m1 is not None else "—",
                            "To Latest %": f"{_lat:+.1f}%" if _lat is not None else "—",
                            "Best / Worst (Event Day)": f"{_best[0]} {_best[1]:+.1f}% / {_worst[0]} {_worst[1]:+.1f}%" if (_best and _worst) else "—",
                        })
                    except Exception:
                        continue
            if sum_rows:
                st.dataframe(pd.DataFrame(sum_rows), use_container_width=True, hide_index=True, height=min(420, 42 + 35 * len(sum_rows)))
            else:
                st.info("No milestones overlap with current price history.")

    ev_c1 = st.container()
    computed_ev_summary = ""
    with ev_c1:
        ev_titles = [e["title"] for e in (filtered_pol or policy_events)]
        ev_choice = st.selectbox("Zoom Into Single Scheme", options=ev_titles, key="ev_sel_v14")
        ev_obj = next((e for e in policy_events if e["title"] == ev_choice), policy_events[0])

        tl_options: dict[str, str] = {}
        for t in ev_obj.get("timeline", []):
            dtype = t.get("date_type", "Event")
            lbl = f"{fmt_human_date(t.get('date'))} — {t.get('event', '')} [{dtype}]"
            tl_options[lbl] = t.get("date", "")
        if not tl_options:
            tl_options[f"{fmt_human_date(ev_obj.get('date'))} — Launch / Effective Date"] = ev_obj.get("date", "")
        tl_options["Custom Date…"] = "CUSTOM"

        ms_choice = st.selectbox("Select Milestone / Event Date", options=list(tl_options.keys()), key=f"ms_{ev_choice}")
        if tl_options[ms_choice] == "CUSTOM":
            ev_date_str = st.text_input("Enter Custom Date (YYYY-MM-DD)", value=ev_obj.get("date", "2024-02-13"), key=f"cust_dt_{ev_choice}")
        else:
            ev_date_str = tl_options[ms_choice]

        show_bench = st.checkbox("Compare vs. NIFTY500 / NIFTY50", value=False, key="ev_show_bench")

        if stock_hist_path.exists():
            shdf = shdf_all
            try:
                target_dt = pd.to_datetime(ev_date_str)
                after = shdf.loc[shdf.index >= target_dt]
                if after.empty:
                    st.info("Selected milestone date is after the latest trading close.")
                else:
                    t0_idx = shdf.index.get_loc(after.index[0])
                    t0_date = after.index[0]
                    gap_days = (t0_date - target_dt).days
                    if gap_days > 10:
                        st.warning(
                            f"⚠️ History for this dataset starts on **{fmt_human_date(t0_date.strftime('%Y-%m-%d'))}** "
                            f"({gap_days} days after **{fmt_human_date(ev_date_str)}**). "
                            f"Blocked silent base-date jump so unrelated market crashes aren't misattributed."
                        )
                    else:
                        base_idx = max(0, t0_idx - 1)
                        base_dt_str = fmt_human_date(shdf.index[base_idx].strftime("%Y-%m-%d"))
                        tickers_ev = [t for t in (ev_obj.get("winners_tickers", []) + ev_obj.get("pressured_tickers", [])) if t in shdf.columns]
                        tickers_ev = list(dict.fromkeys(tickers_ev))
                        if show_bench:
                            tickers_ev += [b for b in ("NIFTY500", "NIFTY50") if b in shdf.columns]
                        ev_rows = []
                        last_i = len(shdf) - 1
                        for tk in tickers_ev:
                            p_base = shdf[tk].iloc[base_idx]
                            if pd.isna(p_base) or p_base <= 0:
                                continue
                            rrow = {"Ticker": tk, "Base (t-1)": base_dt_str}
                            if base_idx - 5 >= 0 and pd.notna(shdf[tk].iloc[base_idx - 5]):
                                rrow["Pre -5D %"] = f"{((p_base / shdf[tk].iloc[base_idx - 5]) - 1.0) * 100.0:+.1f}%"
                            else:
                                rrow["Pre -5D %"] = "—"
                            for lbl, offset in [("Day 0 %", 0), ("+1D %", 1), ("1W %", 5), ("1M %", 21), ("3M %", 63)]:
                                idx_check = t0_idx + offset
                                if idx_check < len(shdf) and pd.notna(shdf[tk].iloc[idx_check]):
                                    rrow[lbl] = f"{((shdf[tk].iloc[idx_check] / p_base) - 1.0) * 100.0:+.1f}%"
                                else:
                                    rrow[lbl] = "—"
                            if pd.notna(shdf[tk].iloc[last_i]):
                                rrow["To Latest %"] = f"{((shdf[tk].iloc[last_i] / p_base) - 1.0) * 100.0:+.1f}%"
                            else:
                                rrow["To Latest %"] = "—"
                            ev_rows.append(rrow)
                        if ev_rows:
                            ev_df = pd.DataFrame(ev_rows)
                            st.dataframe(ev_df, use_container_width=True, hide_index=True)
                            computed_ev_summary = ev_df.to_string(index=False)
                        else:
                            st.info("Selected tickers did not have trading history on that milestone date (pre-IPO).")
            except Exception as ex:
                st.warning(f"Could not compute event study: {ex}")
        else:
            st.info("Run **Daily Solar Market Update** GitHub Action once to generate `data/prices_history_stocks.csv`.")

    if 'sum_rows' in locals() and sum_rows:
        render_major_moves_strip(sum_rows)
    st.markdown("#### Cross-Tab Policy AI Analyst (Full-Width Brief)")
    with st.container(border=True):
        st.caption("Grounded in Live Terminal Context — spot prices, capacities, concalls & policy rules")
        _pol_starters = [
            f"Who captures the margin spread under {ev_obj['title'][:28]}?",
            "Which listed tickers have real cell/factory surplus vs. deficit here?",
            "What is the single biggest execution or expiry risk next quarter?",
        ]
        st.caption("Quick starter questions:")
        _st_cols = st.columns(3)
        for _idx_s, _sq in enumerate(_pol_starters):
            if _st_cols[_idx_s].button(_sq[:36] + ("…" if len(_sq) > 36 else ""), key=f"pol_st_{ev_choice[:8]}_{_idx_s}", help=_sq):
                st.session_state["_pol_pending_fq"] = _sq
                st.session_state["pol_autorun"] = True
                st.rerun()

        if st.session_state.get("_pol_pending_fq"):
            st.session_state["pol_followup_q"] = st.session_state.pop("_pol_pending_fq")
        pol_followup = st.text_input("Optional follow-up question", placeholder="e.g. How does this impact DCR module spreads vs exports?", key="pol_followup_q")
        _pol_voice = transcribe_voice_if_provided(get_api_key(), gemini_model, "pol_voice_in", "🎙️ Speak policy question")
        if _pol_voice and not locals().get("pol_q"):
            pol_q = _pol_voice
        run_pol_ai = st.button("🧠 Analyze Scheme Impact", key="pol_ai_btn", type="primary") or st.session_state.pop("pol_autorun", False)
        if run_pol_ai:
            api_key = get_api_key()
            if not api_key:
                st.error("Add a Gemini API Key in the sidebar or Secrets first.")
            else:
                with st.spinner(f"Analyzing {ev_choice} with live terminal context ({gemini_model})..."):
                    try:
                        client = genai.Client(api_key=api_key)
                        term_ctx = build_terminal_context(company_id=None)
                        ret_ctx = f"\nEVENT-STUDY RETURNS (base = t-1 close):\n{computed_ev_summary}\n" if computed_ev_summary else ""
                        q_extra = f"\nUSER FOLLOW-UP QUESTION: {pol_followup.strip()}\nAnswer this directly first." if pol_followup.strip() else ""
                        p_prompt = (
                            f"You are a senior Indian solar policy & equity research analyst. "
                            f"DO NOT parrot raw return tables back verbatim—explain the ECONOMIC MECHANISM, supply-demand impact, and who actually captures the margin.\n"
                            f"CRITICAL GROUNDING: Always check each ticker's live cell_gw_live vs module_gw_live in the terminal context below before labeling a company cell-short vs cell-long (for example, WEBELSOLAR has MORE cell capacity than module capacity — it is a net cell maker, NOT a module-only assembler!).\n"
                            f"Use clean markdown bullets ('- '). NEVER use LaTeX like $\\text{{...}}$.\n"
                            f"Scheme: {ev_obj['title']} ({ev_obj['status']})\n"
                            f"Milestone: {ms_choice} ({fmt_human_date(ev_date_str)})\n"
                            f"Summary: {ev_obj.get('why_it_matters', ev_obj['summary'])}\n"
                            f"Outlay: {ev_obj['budget_outlay']} | Target: {ev_obj['target_capacity']} | Actual: {ev_obj.get('actual_delivered','')}\n"
                            f"Winners: {ev_obj.get('winners_tickers', [])} | Pressured: {ev_obj.get('pressured_tickers', [])}\n"
                            f"{ret_ctx}\nLIVE TERMINAL CONTEXT (Spot prices, capacities, concall memory):\n{term_ctx[:5500]}\n{q_extra}\n"
                            f"Write 4 crisp bullet points: Mechanism & Rule Change | Margin/Volume Winners vs Losers | Execution Bottleneck / Capex Risk | Next Catalyst / Expiry Date.\n"
                            f"At the very end, add a line `FOLLOW_UP_QUESTIONS:` followed by 3 short, specific follow-up questions (one per line) tailored to what you just wrote."
                        )
                        ai_resp = client.models.generate_content(model=gemini_model, contents=p_prompt)
                        body_md, fups = split_body_and_followups(ai_resp.text or "")
                        st.session_state["pol_last_md"] = body_md
                        st.session_state["pol_last_fups"] = fups
                    except Exception as ex:
                        st.error(f"Policy AI failed: {ex}")

        try:
            from v197_engine import get_policy_exposure_tags as _gpet
            _pben, _prisk = _gpet(ev_obj, companies)
            if _pben or _prisk:
                st.caption(f"**Tag-Based Exposure:** 🟢 Beneficiaries: {', '.join(_pben) or 'Unverified'} &nbsp;|&nbsp; 🔴 At-Risk: {', '.join(_prisk) or 'Unverified'}")
        except Exception:
            pass
        if st.session_state.get("pol_last_md"):
            with st.container(border=True):
                st.markdown(st.session_state["pol_last_md"])
            _fups = st.session_state.get("pol_last_fups", [])
            if _fups:
                st.caption("Suggested follow-up questions:")
                for _fi, _fq in enumerate(_fups):
                    if st.button(f"↳ {_fq}", key=f"pol_fup_{_fi}"):
                        st.session_state["_pol_pending_fq"] = _fq
                        st.session_state["pol_autorun"] = True
                        st.rerun()

    # BLOCK 4: India Overcapacity vs. Demand Bridge
    st.markdown("### India Overcapacity vs. Demand Bridge (GW/yr)")
    st.warning("⚠ Starter placeholder data — planning template baseline (not live audited industry actuals). Last verified: Dec 2026.")
    render_overcapacity_clock_upgrade()
    src_caption("**Source:** Editable planning template (`data/demand_supply_bridge.json`) — automatically cross-checked when you upload a research report in **Tab 8 (CIO Lab)**!")
    years = bridge_db.get("years", [])
    if years:
        bdf = pd.DataFrame(years)
        bdf["total_demand_gw"] = bdf["domestic_demand_gw"] + bdf["export_demand_gw"]
        fig = go.Figure()
        fig.add_trace(go.Bar(name="Total Demand (Dom+Exp)", x=bdf["fy"], y=bdf["total_demand_gw"], marker_color="#16a34a"))
        fig.add_trace(go.Bar(name="Effective Module Supply", x=bdf["fy"], y=bdf["effective_module_supply_gw"], marker_color="#0284c7"))
        fig.add_trace(go.Bar(name="Effective Cell Supply", x=bdf["fy"], y=bdf["effective_cell_supply_gw"], marker_color="#f59e0b"))
        fig.update_layout(
            barmode="group",
            template="plotly_white",
            paper_bgcolor="#ffffff",
            plot_bgcolor="#ffffff",
            height=300,
            margin=dict(l=35, r=15, t=46, b=28),
            legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0, font=dict(size=11)),
            yaxis_title="GW / yr",
        )
        st.plotly_chart(fig, use_container_width=True)


# ==============================================================================
# TAB 5: EARNINGS & CROSS-SECTOR CONCALL BRAIN (2-MODE: CONCALLS | FINANCIALS)
# ==============================================================================
with tabs[4]:
    st.caption('📋 **Full 34-company coverage matrix, Wave Scheduler & bulk uploads moved to Tab 10 (`Data`).**')
    t5_mode = "Concalls & Guidance"
    st.caption("ℹ️ **Tab 5 = Qualitative only** (Concalls · IR PPT · Guidance · Promises). Use **Tab 6 (`AR & Reg 33`)** for financials & **Tab 10 (`Data`)** for uploads, Wave Runner & coverage.")
    if t5_mode == "Concalls & Guidance":
        allowed_dt = ["concall_transcript", "investor_presentation"]
    else:
        allowed_dt = ["reg33_result", "annual_report"]

    DOC_TYPE_LABELS = {
        "concall_transcript": "Concall Transcript",
        "investor_presentation": "Investor Presentation",
        "reg33_result": "Reg 33 Financial Result",
        "annual_report": "Annual Report",
    }

    tc1, tc2, tc3, tc4 = st.columns([1.6, 0.9, 0.8, 1.3])
    sel_co_id = tc1.selectbox("Company", options=[c["id"] for c in companies], format_func=lambda x: f"{x} — {comp_by_id[x]['name']}", key="ing_co")
    sel_doc_type = tc4.selectbox("Document Type", options=allowed_dt, format_func=lambda x: DOC_TYPE_LABELS[x], key=f"ing_dt_{t5_mode}")
    sel_fy = tc3.selectbox("FY", options=["FY27", "FY26", "FY25", "FY24", "FY23"], index=1, key="ing_fy")
    if sel_doc_type == "annual_report":
        sel_q = "FY"
        tc2.caption("Period")
        tc2.markdown(f"**{sel_fy} (Full Year)**")
        period_str = sel_fy
    else:
        sel_q = tc2.selectbox("Quarter", options=["Q1", "Q2", "Q3", "Q4"], index=1, key="ing_q")
        period_str = f"{sel_q} {sel_fy}"
    co_mem = thesis_db.get("companies", {}).get(sel_co_id, {})

    def _pre_ipo_reason(cid: str, fy_lbl: str, q_lbl: str) -> str | None:
        ld = comp_by_id.get(cid, {}).get("listing_date")
        if not ld:
            return None
        try:
            q_end = {"Q1": (int(fy_lbl[2:]) - 1 + 2000, 6, 30), "Q2": (int(fy_lbl[2:]) - 1 + 2000, 9, 30),
                     "Q3": (int(fy_lbl[2:]) - 1 + 2000, 12, 31), "Q4": (int(fy_lbl[2:]) + 2000, 3, 31)}[q_lbl]
            q_dt = datetime(*q_end).date()
            l_dt = datetime.strptime(ld, "%Y-%m-%d").date()
            if q_dt < l_dt:
                return f"Pre-IPO — listed {l_dt.strftime('%b %Y')}"
        except Exception:
            return None
        return None

    # --- ASK THE CONCALL ANALYST (MOVED TO TOP FOR FAST WORKFLOW!) ---
    # v1.9.6: Post-IPO Filing Matrix (0% AI) + Qualitative vs Quantitative tab split note
    try:
        from ui_v19_panels import render_post_ipo_filing_matrix
        render_post_ipo_filing_matrix(sel_co_id, prices_db)
        from v197_engine import render_wave_runner_panel as _rwrp
        _rwrp(companies, prices_db, get_api_key(), gemini_model, key_prefix="t5_wr")
    except Exception:
        pass
    st.caption("**Tab 5 = Qualitative** (Concalls · IR PPT · Guidance · 15-Topic Matrix) — use **Tab 6 (`AR & Reg 33`)** for Quantitative Reg 33 & 4-Pass AR.")
    # --- COLLAPSED INGEST WORKBENCH (SINGLE PDF + MULTI-COMPANY BATCH) ---
    with st.expander(f"⚡ Ingest {DOC_TYPE_LABELS[sel_doc_type]} (Single PDF, NSE Auto-Fetch, or Multi-Company × Multi-FY Batch)", expanded=False):
        st.caption(f"Deep AI Pipeline · Smart AR Page Filter · Auto-reconciles FY guidance & promises after Q4 ingests.")

        if st.button("🔎 Search NSE Filing for Selected Quarter", key="nse_fetch_btn"):
            if comp_by_id[sel_co_id]["ticker_yf"].endswith(".BO"):
                st.warning("BSE-only stock (INA.BO) requires manual PDF upload below.")
            else:
                with st.spinner(f"Fetching {DOC_TYPE_LABELS[sel_doc_type]} for {sel_co_id} {period_str}..."):
                    fls, ferr = fetch_nse_announcements(comp_by_id[sel_co_id]["ticker_yf"], sel_doc_type, quarter=sel_q, fy=sel_fy)
                if ferr:
                    st.warning(ferr)
                else:
                    st.session_state["nse_found_filings"] = fls

        found_fls = st.session_state.get("nse_found_filings", [])
        if found_fls:
            for idx_f, fl in enumerate(found_fls[:8]):
                fc1, fc2 = st.columns([4, 1])
                tag = "✅ " if fl.get("exact_match") else ""
                fc1.markdown(f"{tag}**{fl['date']}** — {fl['desc']} ({fl['subject'][:95]})")
                if fc2.button("Use PDF", key=f"use_nse_ex_{idx_f}"):
                    with st.spinner("Downloading PDF from NSE..."):
                        b, derr = download_nse_pdf(fl["pdf_url"])
                    if derr:
                        st.error(derr)
                    else:
                        st.session_state["fetched_pdf_bytes"] = b
                        st.session_state["fetched_pdf_name"] = f"{sel_co_id}_{period_str.replace(' ', '_')}_{sel_doc_type}.pdf"
                        st.success(f"Loaded PDF ({len(b)//1024} KB). Click **Ingest & Run Belief Revision** below!")

        st.markdown("##### Multi-Company × Multi-FY Batch Ingest (Resume-Safe)")
        st.caption("Processes **1 PDF at a time** (zero quality drop) with 4s pacing & incremental save after every PDF. Keep ≤ 20 PDFs per run.")
        mb1, mb2, mb3, mb4 = st.columns([1.8, 1, 0.9, 1.1])
        batch_cos = mb1.multiselect("Companies", options=[c["id"] for c in companies if not str(c.get("ticker_yf","")).endswith(".BO")], default=[sel_co_id], key="mb_cos")
        batch_fys = mb2.multiselect("Financial Years", options=["FY27", "FY26", "FY25", "FY24"], default=[sel_fy], key="mb_fys")
        rerun_existing = mb3.checkbox("Re-run existing", value=False, key="mb_rerun")
        batch_deep_15 = mb4.checkbox("Run 15-Topic Deep", value=True, key="mb_deep15", help="ON by default for full extraction depth (~3x API calls/PDF). Keep batches ≤ 8–10 PDFs.")
        if st.button("⚡ Run Multi-Company Batch Ingest", key="mb_run_btn"):
            api_key = get_api_key()
            if not api_key:
                st.error("Enter a Gemini API Key in the sidebar or Secrets first.")
            elif not batch_cos or not batch_fys:
                st.warning("Pick at least 1 company and 1 FY.")
            else:
                if sel_doc_type == "annual_report":
                    tasks = [(cid, fy, "FY") for cid in batch_cos for fy in sorted(batch_fys)]
                else:
                    tasks = [(cid, fy, q) for cid in batch_cos for fy in sorted(batch_fys) for q in ["Q1", "Q2", "Q3", "Q4"]]
                if len(tasks) > 28:
                    st.warning(f"Large batch ({len(tasks)} quarters selected). Unreleased/pre-IPO quarters will skip automatically.")
                from nse_fetcher import get_shared_nse_session, clear_nse_cache
                clear_nse_cache()
                _batch_sess = get_shared_nse_session()
                prog = st.progress(0, text="Starting batch ingest (1 shared NSE session)...")
                logs = []
                for idx_t, (cid, fy, q) in enumerate(tasks):
                    p_lbl = fy if q == "FY" else f"{q} {fy}"
                    existing_p = get_ingested_periods(cid, doc_type=sel_doc_type)
                    if p_lbl in existing_p and not rerun_existing:
                        logs.append(f"⏭ **{cid} {p_lbl}**: Already ingested — skipped.")
                        prog.progress((idx_t + 1) / len(tasks), text=f"Skipped {cid} {p_lbl}")
                        continue
                    pre_r = _pre_ipo_reason(cid, fy, q)
                    if pre_r:
                        logs.append(f"⏭ **{cid} {p_lbl}**: {pre_r} — skipped.")
                        prog.progress((idx_t + 1) / len(tasks), text=f"Pre-IPO {cid} {p_lbl}")
                        continue
                    prog.progress(idx_t / len(tasks), text=f"Fetching NSE filing: {cid} {p_lbl}...")
                    fls, ferr = fetch_nse_announcements(comp_by_id[cid]["ticker_yf"], sel_doc_type, quarter=q, fy=fy, session=_batch_sess, use_cache=True)
                    chosen = next((x for x in (fls or []) if x.get("exact_match")), None)
                    if ferr:
                        logs.append(f"⛔ **{cid} {p_lbl}**: NSE error ({ferr}).")
                        prog.progress((idx_t + 1) / len(tasks), text=f"NSE error {cid} {p_lbl}")
                        continue
                    if not chosen:
                        logs.append(f"⏭ **{cid} {p_lbl}**: Not filed yet / no exact NSE match — skipped.")
                        prog.progress((idx_t + 1) / len(tasks), text=f"Skipped {cid} {p_lbl}")
                        continue
                    b, derr = download_nse_pdf(chosen["pdf_url"], session=_batch_sess)
                    if derr or not b:
                        logs.append(f"⚠️ **{cid} {p_lbl}**: Download failed ({derr}).")
                        continue
                    if not rerun_existing:
                        import hashlib as _hl
                        from memory_store import check_doc_duplicate as _cdd
                        _dh = _hl.sha256(b).hexdigest()
                        _dup = _cdd(cid, p_lbl, sel_doc_type, doc_hash=_dh)
                        if _dup:
                            logs.append(f"⏭ **{cid} {p_lbl}**: Already in DB ({_dup['reason']}: {_dup.get('period','')}) — skipped.")
                            prog.progress((idx_t + 1) / len(tasks), text=f"Duplicate {cid} {p_lbl}")
                            continue
                    _vg = validate_pdf_document(b, doc_type=sel_doc_type, title=chosen.get("subject", ""), expected_fy=fy)
                    if not _vg["ok"]:
                        logs.append(f"⛔ **{cid} {p_lbl}**: {_vg['error']}")
                        continue
                    prog.progress((idx_t + 0.4) / len(tasks), text=f"Analyzing {cid} {p_lbl} ({_vg['page_count']}p) with {gemini_model}...")
                    ok = False
                    for attempt in range(2):
                        try:
                            res = ingest_company_document(
                                api_key=api_key, company_id=cid, company_name=comp_by_id[cid]["name"],
                                period=p_lbl, doc_type=sel_doc_type,
                                title=f"{cid}_{p_lbl.replace(' ', '_')}_{sel_doc_type}.pdf",
                                pdf_bytes=b, model_name=gemini_model,
                            )
                            logs.append(f"✅ **{cid} {p_lbl}**: {res['pages']}p · {res['topics_logged']} topics · {res['staged_proposals']} staged.")
                            if batch_deep_15 and sel_doc_type == "concall_transcript":
                                try:
                                    from concall_deep_extractor import run_concall_deep_extraction as _rcde
                                    _rcde(api_key=api_key, company_id=cid, period=p_lbl, pdf_bytes=b, doc_id=res.get("doc_id", ""), model_name=gemini_model)
                                    logs.append(f"🧠 **{cid} {p_lbl}**: 15-Topic Deep complete.")
                                except Exception as _d_ex:
                                    logs.append(f"ℹ️ **{cid} {p_lbl}**: 15-Topic Deep note ({_d_ex}).")
                            if q == "Q4":
                                try:
                                    reconcile_guidance_vs_actuals(api_key, cid, model_name=gemini_model)
                                    reconcile_promises_with_evidence(api_key, cid, model_name=gemini_model)
                                    logs.append(f"🔄 **{cid} {p_lbl}**: Auto-reconciled FY guidance & promises.")
                                except Exception as _rec_ex:
                                    logs.append(f"ℹ️ **{cid} {p_lbl}**: Auto-reconcile note ({_rec_ex}).")
                            ok = True
                            break
                        except Exception as ex:
                            if "429" in str(ex) and attempt == 0:
                                time.sleep(10)
                            else:
                                logs.append(f"⚠️ **{cid} {p_lbl}**: Error ({ex}).")
                                break
                    prog.progress((idx_t + 1) / len(tasks), text=f"Done {cid} {p_lbl}")
                    if ok and idx_t < len(tasks) - 1:
                        time.sleep(4.0)
                prog.progress(1.0, text="Batch ingest complete!")
                _sum_map: dict[str, dict[str, int]] = {}
                for _ln in logs:
                    _tk = _ln.split("**")[1].split()[0] if "**" in _ln else "OTHER"
                    _s = _sum_map.setdefault(_tk, {"Ingested": 0, "Skipped (No Match)": 0, "Skipped (Pre-IPO)": 0, "Skipped (Dup)": 0, "Blocked/Err": 0})
                    if _ln.startswith("✅"):
                        _s["Ingested"] += 1
                    elif "Pre-IPO" in _ln:
                        _s["Skipped (Pre-IPO)"] += 1
                    elif "Already ingested" in _ln:
                        _s["Skipped (Dup)"] += 1
                    elif _ln.startswith("⏭"):
                        _s["Skipped (No Match)"] += 1
                    elif _ln.startswith("⛔") or _ln.startswith("⚠️"):
                        _s["Blocked/Err"] += 1
                _tot_ing = sum(v["Ingested"] for v in _sum_map.values())
                if _tot_ing > 0:
                    st.session_state["unsynced_changes"] = st.session_state.get("unsynced_changes", 0) + _tot_ing
                st.dataframe(pd.DataFrame([{"Company": k, **v} for k, v in sorted(_sum_map.items())]), use_container_width=True, hide_index=True)
                with st.expander(f"View full quarter-by-quarter log ({len(logs)} lines)", expanded=False):
                    for _ln in logs:
                        st.markdown(_ln)

        uploaded_pdf = st.file_uploader("Upload PDF manually (max 200MB)", type=["pdf"], key="ing_pdf")
        if st.button("🚀 Ingest & Run Belief Revision", type="primary"):
            api_key = get_api_key()
            pdf_bytes = uploaded_pdf.getvalue() if uploaded_pdf is not None else st.session_state.get("fetched_pdf_bytes")
            pdf_name = uploaded_pdf.name if uploaded_pdf is not None else st.session_state.get("fetched_pdf_name", f"{sel_co_id}_{period_str}.pdf")
            if not api_key:
                st.error("Enter a Gemini API Key in the sidebar or Streamlit Secrets first.")
            elif not pdf_bytes:
                st.warning("Please upload a PDF or auto-fetch one from NSE first.")
            else:
                _sg = validate_pdf_document(pdf_bytes, doc_type=sel_doc_type, title=pdf_name, expected_fy=sel_fy)
                if not _sg["ok"]:
                    st.error(_sg["error"])
                    st.stop()
                if _sg["warnings"]:
                    st.warning(" · ".join(_sg["warnings"]))
                with st.spinner(f"Reading PDF ({_sg['page_count']}p) with `{gemini_model}`, tagging 12 rubric categories & checking contradictions..."):
                    try:
                        res = ingest_company_document(
                            api_key=api_key, company_id=sel_co_id, company_name=comp_by_id[sel_co_id]["name"],
                            period=normalize_period_label(period_str), doc_type=sel_doc_type, title=pdf_name, pdf_bytes=pdf_bytes, model_name=gemini_model,
                        )
                        if sel_q == "Q4":
                            try:
                                reconcile_guidance_vs_actuals(api_key, sel_co_id, model_name=gemini_model)
                                reconcile_promises_with_evidence(api_key, sel_co_id, model_name=gemini_model)
                            except Exception:
                                pass
                        ar_note = f" (Smart AR Filter: {res['ar_pages_filtered']} key pages)" if res.get("ar_pages_filtered") else ""
                        st.session_state["last_ingest_banner"] = (
                            f"Done! {res['pages']} pages{ar_note} · **{res['topics_logged']}** rubric topics saved · "
                            f"Staged **{res['staged_proposals']}** updates & **{res['staged_contradictions']}** contradictions in **Tab 9: Data Inbox**."
                        )
                        st.session_state["unsynced_changes"] = st.session_state.get("unsynced_changes", 0) + 1
                        st.session_state["last_ingest_summary"] = clean_ai_markdown(res["analysis"].get("executive_summary", ""))
                        st.rerun()
                    except Exception as exc:
                        st.error(f"Ingestion failed: {exc}")

    if st.session_state.get("last_ingest_banner"):
        st.success(st.session_state["last_ingest_banner"])
        if st.session_state.get("last_ingest_summary"):
            with st.container(border=True):
                st.markdown(st.session_state["last_ingest_summary"])

    _dp_docs = [d for d in list_documents() if d.get("company_id") == sel_co_id and d.get("period") == period_str and d.get("doc_type") == sel_doc_type]
    if _dp_docs:
        _dp_col1, _dp_col2 = st.columns([3, 1.3])
        _dp_col1.caption(f"Already ingested: **{sel_co_id} {period_str} ({DOC_TYPE_LABELS[sel_doc_type]})** — {_dp_docs[0].get('page_count', 0)}p cached in `solar_memory.db`.")
        if _dp_col2.button("🔍 Scan for Missed Details (Delta)", key="t5_delta_btn", use_container_width=True):
            api_key = get_api_key()
            if not api_key:
                st.error("Add a Gemini API Key in the sidebar or Secrets first.")
            else:
                with st.spinner("Scanning cached pages for any missed material facts (returns empty if complete)..."):
                    _dr = run_delta_pass(api_key, _dp_docs[0]["doc_id"], sel_co_id, period_str, model_name=gemini_model)
                    if _dr.get("new_topics") or _dr.get("new_promises"):
                        st.session_state["unsynced_changes"] = st.session_state.get("unsynced_changes", 0) + 1
                    st.info(_dr["message"])


    _ask_label = "Financials Analyst" if t5_mode == "Financials (Reg 33 & Annual Report)" else "Concall Analyst"
    st.markdown(f"### Ask the {_ask_label} — {sel_co_id} (Grounded AI Bot)")
    src_caption("**Uses your saved SQLite FTS5 page-by-page transcripts + deep notes + promises.** Filter to one quarter or search ALL. Every answer cites `[Company | Quarter | Doc | Page X]`.")
    qac1, qac2 = st.columns([1.2, 1])
    qa_scope = qac1.radio("Search Scope", [sel_co_id, "ALL"], horizontal=True, key="qa_scope_t5")
    avail_qtrs = get_available_quarters(None if qa_scope == "ALL" else qa_scope)
    qa_qtr = qac2.selectbox("Quarter Filter", options=["ALL"] + avail_qtrs, index=0, key="qa_qtr_t5")
    if "_qa_pending_t5" in st.session_state:
        st.session_state["qa_input_t5"] = st.session_state.pop("_qa_pending_t5")
    qa_q = st.text_input("Ask any question across P&L, balance sheet, margins, tariffs, capex, or management promises", placeholder="e.g. Why did prices or margin fall in this quarter?", key="qa_input_t5")
    try:
        from v197_engine import render_quick_question_chips as _rqqc
        _rqqc(
            "t5_chip",
            [
                "Why did EBITDA margin move this quarter?",
                "What capex or commissioning delays were guided?",
                "Any DCR mix or US tariff commentary?",
            ],
            "_qa_pending_t5",
        )
    except Exception:
        pass
    run_qa = st.button("Ask Analyst Bot", key="qa_btn_t5", type="primary") or st.session_state.pop("qa_autorun_t5", False)
    if run_qa:
        api_key = get_api_key()
        if not api_key:
            st.error("Add a Gemini API Key in the sidebar or Secrets first.")
        elif not qa_q.strip():
            st.warning("Type a question first.")
        else:
            with st.spinner(f"Searching saved transcripts ({qa_scope} · {qa_qtr}) and drafting cited answer..."):
                try:
                    raw_ans = answer_concall_question_v16(
                        api_key, qa_scope, qa_q.strip(),
                        quarter_filter=(None if qa_qtr == "ALL" else qa_qtr),
                        model_name=gemini_model,
                    )
                    ans_md, ans_fups = split_body_and_followups(raw_ans)
                    st.session_state["qa_last_md_t5"] = ans_md
                    st.session_state["qa_last_fups_t5"] = ans_fups
                except Exception as ex:
                    st.error(f"Could not answer question: {ex}")
    if st.session_state.get("qa_last_md_t5"):
        with st.container(border=True):
            st.markdown(st.session_state["qa_last_md_t5"])
        for _qi, _qf in enumerate(st.session_state.get("qa_last_fups_t5", [])):
            if st.button(f"↳ {_qf}", key=f"qa_fup_t5_{_qi}"):
                st.session_state["_qa_pending_t5"] = _qf
                st.session_state["qa_autorun_t5"] = True
                st.rerun()


    if t5_mode == "Financials (Reg 33 & Annual Report)":
        st.markdown(f"### Structured Financials Engine (₹ Cr) — {sel_co_id}")
        src_caption("Consolidated-first · Auto-normalized from Lakhs/Millions → **₹ Cr** · Automated **±2% Accounting Identity Gate** · BRSR/AGM rejected at fetch.")
        fin_view = st.radio(
            "Financials View",
            ["Single-Company Statements (₹ Cr)", "Cross-Company Peer Comparison", "Forensic Notes & Identity Checks"],
            horizontal=True,
            key="fin_view_v18",
        )
        if fin_view == "Single-Company Statements (₹ Cr)":
            f_rows = get_financials_extracted(company_id=sel_co_id)
            if f_rows:
                f_df = pd.DataFrame(f_rows)[[
                    "period", "doc_type", "basis", "revenue_cr", "rm_pct_sales",
                    "op_ebitda_cr", "ebitda_margin_pct", "other_income_cr",
                    "da_cr", "finance_cost_cr", "pat_cr", "net_debt_cr",
                    "cfo_cr", "capex_cr", "fcf_cr", "dso_days", "dio_days",
                    "cfo_ebitda_pct", "identity_status",
                ]]
                st.dataframe(f_df, use_container_width=True, hide_index=True)
            else:
                st.info(f"No structured financials extracted yet for {sel_co_id}. Upload a Consolidated Annual Report or Reg 33 PDF above (or run `bulk_seed.py`).")
        elif fin_view == "Cross-Company Peer Comparison":
            all_f = get_financials_extracted(company_id="ALL")
            if all_f:
                peer_df = pd.DataFrame(all_f)[[
                    "company_id", "period", "basis", "revenue_cr", "ebitda_margin_pct",
                    "rm_pct_sales", "pat_cr", "net_debt_ebitda", "cfo_ebitda_pct",
                    "dso_days", "dio_days", "export_pct", "identity_status",
                ]]
                st.dataframe(peer_df, use_container_width=True, hide_index=True)
            else:
                st.info("Ingest Annual Reports / Reg 33 filings for 2+ companies to compare audited `₹ Cr` peers side by side.")
        else:
            f_rows = get_financials_extracted(company_id=sel_co_id)
            fin_deep = [r for r in sort_rows_by_period_desc(get_filing_deep_notes(company_id=sel_co_id), key="quarter_w1") if r.get("doc_type") in ("reg33_result", "annual_report")]
            if f_rows:
                for fr in f_rows:
                    badge = "✅ PASS" if fr.get("identity_status") == "PASS" else "⚠️ CHECK"
                    with st.expander(f"{badge} · {fr.get('period')} · {fr.get('doc_type')} ({fr.get('basis')})", expanded=False):
                        st.markdown(f"**Identity Check:** {fr.get('identity_note') or '—'}")
                        st.markdown(f"**Segments:** {fr.get('segment_summary') or '—'}")
                        st.markdown(f"**MD&A / KPIs:** {fr.get('mda_kpi_summary') or '—'}")
                        st.markdown(f"**Related-Party Transactions:** {fr.get('rpt_summary') or '—'}")
                        st.markdown(f"**Auditor Remarks:** {fr.get('auditor_remarks') or '—'}")
            elif fin_deep:
                for idx_d, dr in enumerate(fin_deep):
                    with st.expander(f"{dr.get('quarter','')} · {dr.get('doc_type','')} · {dr.get('direction_tag','FLAT')}", expanded=(idx_d == 0)):
                        st.markdown(f"**P&L / EBITDA / PAT Drivers:** {dr.get('pnl_ebitda_pat_drivers') or '—'}")
                        st.markdown(f"**Balance Sheet / WC / Cash Flow:** {dr.get('bs_wc_cf_notes') or '—'}")
                        st.markdown(f"**One-Offs & Accounting:** {dr.get('one_offs_accounting') or '—'}")
            else:
                st.info(f"No Reg 33 / Annual Report filings ingested yet for {sel_co_id}.")
    else:
        _t5_cid = sel_co_id if 'sel_co_id' in locals() and sel_co_id else (st.session_state.get('t5_selected_co') or (companies[0]['id'] if companies else 'WAAREEENER'))
        st.session_state['t5_selected_co'] = _t5_cid
        _t5_sub1, _t5_sub2, _t5_sub3, _t5_sub4 = st.tabs([
            "1. 12-Category Matrix",
            "2. Deep Notes (FY-Sorted)",
            "3. 15-Topic Forensics",
            "4. Guidance & Stance",
        ])

        with _t5_sub1:
            st.markdown(f"#### Quarter-by-Quarter 12-Category Topic Matrix — {sel_co_id}")
            src_caption("**Normalized Database (`solar_memory.db` + `thesis_memory.json`):** Tabular view with `NUMERIC` / `EVENT` / `QUAL` badges, duplicate suppression & **Peer Matrix** mode.")
            render_topic_matrix(company_id=sel_co_id, key_prefix="t5")
            with st.expander("🔍 Cross-Company Raw Topic Table (All Ingested Companies)", expanded=False):
                cmp_cat = st.selectbox("Filter Topic", options=["ALL"] + RUBRIC_CATEGORIES, key="cmp_cat")
                cmp_rows = query_topic_entries(company_id="ALL", category=cmp_cat)
                if cmp_rows:
                    st.dataframe(
                        pd.DataFrame(cmp_rows)[["company_id", "quarter", "category", "metric_basis", "key_numbers", "summary", "citation"]],
                        use_container_width=True, hide_index=True,
                    )
                else:
                    st.info("Ingest 2+ companies' concalls to compare management commentary side-by-side here.")

        with _t5_sub2:
            st.markdown(f"#### Deep Extraction Notes — {sel_co_id} (P&L · Balance Sheet · One-Offs)")
            src_caption("**True Indian FY chronological order** (`Q2 FY27 → Q1 FY27 → Q4 FY26…`) · Short tone & source badges (`CC` / `IP` / `R33` / `AR`).")
            def _short_dir(raw_d: str) -> str:
                u = str(raw_d or "").upper()
                if u.startswith("UP"):
                    return "▲ UP"
                if u.startswith("DOWN"):
                    return "▼ DOWN"
                return "→ FLAT"
            def _short_src(raw_s: str) -> str:
                u = str(raw_s or "").lower()
                if "concall" in u:
                    return "CC"
                if "investor" in u or "ir_pres" in u:
                    return "IP"
                if "reg33" in u:
                    return "R33"
                if "annual" in u or u == "ar":
                    return "AR"
                return str(raw_s or "—").upper()[:6]
            deep_raw = get_filing_deep_notes(company_id=sel_co_id) or []
            # Sort strictly using actual 'quarter' key (fixes alphabetical Q4->Q3->Q2 bug!)
            deep_rows = sort_rows_by_period_desc(deep_raw, key="quarter")
            if deep_rows:
                df_c1, df_c2 = st.columns(2)
                dn_src_flt = df_c1.selectbox("Source Filter", ["All", "CC", "IP", "R33", "AR"], key=f"dn_src_{sel_co_id}")
                dn_tone_flt = df_c2.selectbox("Tone Filter", ["All", "▲ UP", "→ FLAT", "▼ DOWN"], key=f"dn_tone_{sel_co_id}")
                dn_filtered = []
                for dr in deep_rows:
                    sd = _short_dir(dr.get("direction_tag"))
                    ss = _short_src(dr.get("doc_type"))
                    if dn_src_flt != "All" and ss != dn_src_flt:
                        continue
                    if dn_tone_flt != "All" and sd != dn_tone_flt:
                        continue
                    dn_filtered.append({**dr, "_dir": sd, "_src": ss})
                if not dn_filtered:
                    st.info("No deep notes match the selected Source / Tone filter.")
                else:
                    # Clean overview table first
                    tbl_dn = [{
                        "Quarter": r.get("quarter", "—"),
                        "Src": r["_src"],
                        "Tone": r["_dir"],
                        "Driver Tags": str(r.get("driver_tags") or "—")[:65],
                        "P&L Snapshot": str(r.get("pnl_ebitda_pat_drivers") or "—")[:95] + ("…" if len(str(r.get("pnl_ebitda_pat_drivers") or "")) > 95 else ""),
                    } for r in dn_filtered]
                    st.dataframe(pd.DataFrame(tbl_dn), use_container_width=True, hide_index=True)

                    # Side-by-side detail selector (no 20-accordion scroll!)
                    opt_labels = [f"{i+1}. {r.get('quarter','')} · {r['_src']} · {r['_dir']}" for i, r in enumerate(dn_filtered)]
                    pick_i = st.selectbox("Inspect Full Structured Note", range(len(opt_labels)), format_func=lambda i: opt_labels[i], key=f"dn_pick_{sel_co_id}")
                    sel_dr = dn_filtered[pick_i]
                    dc1, dc2 = st.columns(2)
                    with dc1:
                        st.markdown(f"**{sel_dr.get('quarter','')} · `{sel_dr['_src']}` · {sel_dr['_dir']}**")
                        st.markdown(f"**Driver Tags:** {sel_dr.get('driver_tags') or '—'}")
                        st.markdown(f"**P&L / EBITDA / PAT Drivers:**\n\n{sel_dr.get('pnl_ebitda_pat_drivers') or '—'}")
                    with dc2:
                        st.markdown(f"**Balance Sheet / WC / Cash Flow:**\n\n{sel_dr.get('bs_wc_cf_notes') or '—'}")
                        st.markdown(f"**One-Offs & Accounting:**\n\n{sel_dr.get('one_offs_accounting') or '—'}")
            else:
                st.info(f"No deep extraction notes yet for {sel_co_id}. Ingest a filing to populate variance drivers & tags.")

        with _t5_sub3:
            st.markdown(f"#### 15-Topic Concall Forensics — {sel_co_id}")
            render_deep_extractor_upload_box(_t5_cid, get_api_key(), gemini_model, allowed_types=['concall_transcript', 'investor_presentation'], key_prefix='t5_deep')
            render_pre_earnings_tearsheet(_t5_cid)
            render_concall_3mode_panel(_t5_cid)

        with _t5_sub4:
            st.markdown("#### Guidance vs. Actuals Ledger")
            gl_c1, gl_c2, gl_c3 = st.columns([2.2, 1.1, 1.2])
            gl_c1.caption("Auto-reconciles after **Q4** ingests — or click **Reconcile** anytime to match open targets against actuals.")
            dedup_gl = gl_c2.checkbox("Latest per target only", value=True, key="gl_dedup_v17")
            if gl_c3.button("🔄 Reconcile Guidance vs. Actuals", key="rec_guid_btn"):
                api_key = get_api_key()
                if not api_key:
                    st.error("Add a Gemini API Key in the sidebar or Secrets first.")
                else:
                    with st.spinner(f"Reconciling open guidance against actuals for {sel_co_id}..."):
                        try:
                            rec_res = reconcile_guidance_vs_actuals(api_key, sel_co_id, model_name=gemini_model)
                            st.success(f"Reconciled {rec_res if isinstance(rec_res, int) else rec_res.get('updated', 0)} item(s)!")
                            st.rerun()
                        except Exception as ex:
                            st.error(f"Reconciliation failed: {ex}")
            gl = [
                g for g in sort_rows_by_period_desc(co_mem.get("guidance_ledger", []), key="period")
                if not is_uninformative_guidance(g.get("guided_value") or g.get("target") or g.get("guidance") or g.get("value") or g.get("commentary"))
            ]
            if gl:
                if dedup_gl:
                    seen_k = set()
                    gl_show = []
                    for g in gl:
                        k = (str(g.get("period_target", "")).strip().lower(), str(g.get("metric", "")).strip().lower())
                        if k not in seen_k:
                            seen_k.add(k)
                            gl_show.append(g)
                else:
                    gl_show = gl
                st.dataframe(pd.DataFrame(gl_show), use_container_width=True, hide_index=True)
            else:
                st.info("Guidance commitments will accumulate here quarter by quarter.")

            st.markdown("#### Stance Change Log (Append-Only Audit Trail)")
            shifts_only = st.toggle("Show stance shifts only (hide unchanged)", value=True, key=f"scl_shift_{sel_co_id}")
            scl = sort_rows_by_period_desc(co_mem.get("stance_change_log", []), key="period")
            scl = [r for r in scl if not is_non_earnings_boilerplate(str(r.get('summary') or r.get('note') or ''))]
            if shifts_only:
                scl_show = [r for r in scl if str(r.get("old_stance", "")).strip() and str(r.get("new_stance", "")).strip() and str(r.get("old_stance", "")).strip() != str(r.get("new_stance", "")).strip()]
            else:
                scl_show = scl
            if scl_show:
                st.dataframe(pd.DataFrame([{
                    "Period": r.get("period", "—"),
                    "Source": r.get("doc_type", "—"),
                    "Shift": f"{r.get('old_stance','')} → {r.get('new_stance','')}" if r.get("old_stance") != r.get("new_stance") else f"{r.get('new_stance') or r.get('old_stance')} (unchanged)",
                    "Reason": r.get("reason") or "—",
                    "Catalyst / Risk": r.get("catalyst_or_risk") or "—",
                } for r in scl_show]), use_container_width=True, hide_index=True)
            else:
                st.info(f"No {'stance shifts' if shifts_only else 'stance updates'} logged yet for {sel_co_id}. Toggle off **Show stance shifts only** to view unchanged entries.")


# ==============================================================================
# TAB 7: SECTOR PULSE & COMPANY DEEP-DIVE
# ==============================================================================
with tabs[5]:
    st.markdown("### Financials & Institutional 4-Pass Annual Report Engine")
    st.caption("Dedicated tab for **Reg 33 Quarterly Results (PDF Vision)** and **4-Pass Annual Reports** (`data/ar_extraction_rules.md` — verbatim rules, 0% AI math, 3 Tie-Outs, 6 Traps).")
    _f_cos = [f"{c['id']} — {c['name']}" for c in companies]
    _fc1, _fc2, _fc3 = st.columns([2.2, 1.0, 1.2])
    _f_sel_lbl = _fc1.selectbox("Company", _f_cos, key="t6f_co")
    _f_co_id = _f_sel_lbl.split(" — ")[0]
    _f_fy = _fc2.selectbox("FY", ["FY27", "FY26", "FY25", "FY24", "FY23"], index=1, key="t6f_fy")
    _f_dtype = _fc3.selectbox("Filing Type", ["annual_report", "reg33_result"], format_func=lambda x: "Annual Report" if x == "annual_report" else "Reg 33 Result", key="t6f_dtype")

    # Quick Upload with automatic cover-page type/FY detector!
    with st.expander("📤 Upload Reg 33 or Annual Report PDF (Auto-Detects Type & FY)", expanded=False):
        _f_up = st.file_uploader("Upload PDF", type=["pdf"], key="t6f_up")
        if _f_up is not None:
            _fb = _f_up.getvalue()
            _det = detect_doc_type_and_fy(_fb, _f_up.name)
            if _det.get("detected_type") and _det["detected_type"] != _f_dtype:
                st.warning(f"⚠️ Cover page looks like **`{_det['detected_type']}`** ({_det.get('page_count',0)}p, FY: `{_det.get('detected_fy') or '?'}`), not `{_f_dtype}`. Double-check the Filing Type dropdown above before running!")
            _f_q = "FY" if _f_dtype == "annual_report" else st.selectbox("Quarter", ["Q1", "Q2", "Q3", "Q4"], key="t6f_q")
            if st.button("⚡ Save & Extract Filing", type="primary", key="t6f_save_btn"):
                _ak = get_api_key()
                if not _ak:
                    st.error("Add Gemini API Key in sidebar or Secrets first.")
                else:
                    with st.spinner(f"Extracting {_f_co_id} {_f_q} {_f_fy} ({_f_dtype})..."):
                        try:
                            _f_co_name = next((c.get("name", _f_co_id) for c in companies if c.get("id") == _f_co_id), _f_co_id)
                            _f_period = _f_fy if _f_q == "FY" else f"{_f_q} {_f_fy}"
                            _res = ingest_company_document(
                                api_key=_ak,
                                company_id=_f_co_id,
                                company_name=_f_co_name,
                                period=_f_period,
                                doc_type=_f_dtype,
                                title=_f_up.name,
                                pdf_bytes=_fb,
                                model_name=gemini_model,
                            )
                            st.session_state["unsynced_changes"] = st.session_state.get("unsynced_changes", 0) + 1
                            st.success(f"Saved {_res.get('pages', 0)} pages · {_res.get('topics_logged', 0)} rubric topics!")
                            st.rerun()
                        except Exception as _fex:
                            st.error(f"Extraction error: {_fex}")

    st.markdown(f"#### Structured Quarterly / Annual Trends — {_f_co_id}")
    _fins_t6 = get_financials_extracted(company_id=_f_co_id)
    render_qoq_financial_charts(_fins_t6, _f_co_id)

    st.markdown("")
    render_ar_deep_tab_section(_f_co_id, get_api_key(), gemini_model)

    _f_sym_v192 = next((c.get('symbol', _f_co_id) for c in companies if c.get('id') == _f_co_id), _f_co_id)
    render_direct_filing_links_bar(_f_sym_v192)
    render_deep_extractor_upload_box(_f_co_id, get_api_key(), gemini_model, allowed_types=['reg33_result', 'investor_presentation'], key_prefix='t6_deep')
    render_reg33_ir_deep_section(_f_co_id)

with tabs[6]:
    try:
        from v197_engine import render_peer_lens_bar as _rplb
        _rplb(companies, get_api_key(), gemini_model)
        from v198_engine import get_earnings_sequence_summary as _gess7
        _rt7 = _gess7("Q2 FY27", companies).get("read_through", [])
        if _rt7:
            with st.expander(f"⏱ Read-Through Watchlist — {len(_rt7)} Exposed Peer(s) Yet to Report (Q2 FY27)", expanded=False):
                st.dataframe(pd.DataFrame(_rt7), use_container_width=True, hide_index=True)
    except Exception:
        pass
    t6_mode = st.radio("Mode", ["Sector Earnings Pulse", "Company Deep-Dive"], horizontal=True, key="t6_mode")

    if t6_mode == "Sector Earnings Pulse":
        st.markdown("### Sector Earnings Pulse (Institutional Compilation Across Ingested Stocks)")
        render_peer_comps_strip(companies)
        src_caption("**0% AI Compilation + Live Stock Returns + Optional Gemini Sector Memo:** Updates automatically as you ingest more companies & quarters in Tab 5.")

        all_qtrs_sec = get_available_quarters(None)
        # Merge quarters from thesis_memory.json too so nothing is ever missed
        _tm_qtrs = []
        for _cid, _cm in thesis_db.get("companies", {}).items():
            for _d in _cm.get("ingested_docs", []):
                if _d.get("period"):
                    _tm_qtrs.append(str(_d["period"]))
        all_qtrs_sec = sort_periods_desc(list(set(all_qtrs_sec + _tm_qtrs)))
        sec_opts = ["ALL"] + all_qtrs_sec
        sel_sec_p = st.selectbox("Select Quarter / Period", options=sec_opts, index=0, key="t6_sec_period")
        sec_sum = get_sector_period_summary(period_filter=(None if sel_sec_p == "ALL" else sel_sec_p))
        dir_c = sec_sum.get("direction_counts", {})
        sc1, sc2, sc3, sc4 = st.columns(4)
        kpi_card(sc1, "Companies Covered", str(sec_sum.get("companies_count", 0)), f"Docs: {sec_sum.get('total_docs', 0)}", "mut")
        _norm_dc = {"UP": 0, "FLAT": 0, "DOWN": 0}
        for _dk, _dv in dir_c.items():
            _dks = str(_dk or "").upper()
            if "UP" in _dks and "DOWN" not in _dks:
                _norm_dc["UP"] += int(_dv or 0)
            elif "DOWN" in _dks and "UP" not in _dks:
                _norm_dc["DOWN"] += int(_dv or 0)
            else:
                _norm_dc[normalize_direction(_dk)] = _norm_dc.get(normalize_direction(_dk), 0) + int(_dv or 0)
        kpi_card(sc2, "UP Quarters", str(_norm_dc.get("UP", 0)), "Positive momentum", "pos")
        kpi_card(sc3, "FLAT Quarters", str(_norm_dc.get("FLAT", 0)), "Mixed / steady", "amb")
        kpi_card(sc4, "DOWN Quarters", str(_norm_dc.get("DOWN", 0)), "Margin / rev pressure", "neg")

        # Sub-Sector Live Stock Return Strip (0% AI)
        st.markdown("#### Sub-Sector Stock Performance (0% AI — Live Prices)")
        _layer_rets: dict[str, list[float]] = {}
        for _s in prices_db.get("stocks", []):
            _cid = _s.get("id", "")
            _ly = (comp_by_id.get(_cid, {}).get("bucket") or comp_by_id.get(_cid, {}).get("layer") or "Other")
            if "diversified" in _ly.lower():
                continue
            _r1m = _s.get("ret_1m")
            if isinstance(_r1m, (int, float)):
                _layer_rets.setdefault(_ly, []).append(_r1m)
        if _layer_rets:
            _lr_cols = st.columns(min(6, len(_layer_rets)))
            for _ci, (_ly, _vals) in enumerate(sorted(_layer_rets.items())):
                _avg = sum(_vals) / len(_vals)
                _short_ly = _ly.replace("Integrated Cell & Module", "Integrated").replace("Module & Ancillary", "Mod & Anc").replace("Grid & Transformers", "Grid/T&D").replace("Solar EPC & O&M", "EPC/O&M")
                kpi_card(_lr_cols[_ci % len(_lr_cols)], _short_ly[:14], f"{_avg:+.1f}%", f"1M avg ({len(_vals)} cos)", "pos" if _avg >= 0 else "neg")

        # Sector Momentum Heatmap (Companies x Quarters)
        _all_deep_sec = sort_rows_by_period_desc(get_filing_deep_notes(company_id="ALL"), key="quarter_w3")
        if _all_deep_sec:
            st.markdown("#### Sector Momentum Heatmap (Earnings & Concall Direction — NOT Stock Price)")
            st.caption("🟢 **UP:** Rev & EBITDA grew with stable/higher margins · 🟡 **FLAT:** Mixed/steady quarter · 🔴 **DOWN:** Margin/rev pressure or guidance cut")
            _d_map_num = {"UP": 1, "FLAT": 0, "DOWN": -1}
            _hm_cos = sorted({r["company_id"] for r in _all_deep_sec if r.get("company_id")})
            _hm_qtrs = sort_periods_desc(list({r["quarter"] for r in _all_deep_sec if r.get("quarter")}))[::-1]
            _z = []
            _txt = []
            for _c in _hm_cos:
                _row_z, _row_t = [], []
                for _q in _hm_qtrs:
                    _hit = next((r for r in _all_deep_sec if r.get("company_id") == _c and r.get("quarter") == _q), None)
                    if _hit:
                        _dt = normalize_direction(_hit.get("direction_tag", "FLAT"))
                        _row_z.append(_d_map_num.get(_dt, 0))
                        _row_t.append(_dt)
                    else:
                        _row_z.append(None)
                        _row_t.append("")
                _z.append(_row_z)
                _txt.append(_row_t)
            fig_hm = go.Figure(data=go.Heatmap(
                z=_z, x=_hm_qtrs, y=_hm_cos, text=_txt, texttemplate="%{text}",
                colorscale=[[0.0, "#ef4444"], [0.5, "#fbbf24"], [1.0, "#22c55e"]],
                zmin=-1, zmax=1, showscale=False, hoverongaps=False,
            ))
            fig_hm.update_layout(height=max(200, 38 * len(_hm_cos) + 60), margin=dict(l=90, r=20, t=20, b=30), template="plotly_white")
            st.plotly_chart(fig_hm, use_container_width=True)

        # Driver Frequency Chart
        if sec_sum.get("top_drivers"):
            st.markdown("#### Top Sector Drivers Mentioned")
            _drv_df = pd.DataFrame(sec_sum["top_drivers"][:10], columns=["Driver", "Mentions"])
            fig_drv = go.Figure(go.Bar(x=_drv_df["Driver"], y=_drv_df["Mentions"], marker_color="#0284c7"))
            fig_drv.update_layout(height=230, margin=dict(l=30, r=15, t=15, b=50), template="plotly_white", yaxis_title="Companies")
            st.plotly_chart(fig_drv, use_container_width=True)

        # Consolidated 1-row-per-(Company, Quarter) Earnings Scorecard (zero duplicates!)
        sc_rows = get_scorecard_consolidated(period_filter=(None if sel_sec_p == "ALL" else sel_sec_p))
        if sc_rows:
            st.markdown(f"#### Earnings Scorecard Table (1 Row / Company × Quarter) — {sel_sec_p}")
            sc_df = pd.DataFrame([{
                "Company": r["company_id"],
                "Quarter": r["quarter"],
                "Direction": ("⚠️ " if r["conflict"] else ("🟢 " if r["direction_tag"] == "UP" else ("🔴 " if r["direction_tag"] == "DOWN" else "🟡 "))) + (r["all_directions"] if r["conflict"] else r["direction_tag"]),
                "Conflict": "⚠ YES" if r["conflict"] else "—",
                "Sources": r["sources"],
                "Driver Tags": r["driver_tags"],
            } for r in sc_rows])
            st.dataframe(sc_df, use_container_width=True, hide_index=True)
            with st.expander("Expand Notes for Selected Quarter"):
                for r in sc_rows[:12]:
                    st.markdown(f"**{r['company_id']} · {r['quarter']} ({r['sources']}):** {r['pnl_drivers'] or '—'}")
        else:
            st.info("Ingest concalls in Tab 10 (Data) to populate the live Sector Earnings Pulse.")

        if st.button("🧠 Synthesize Sector Theme & Outliers", key="t6_sec_ai_btn", type="primary"):
            api_key = get_api_key()
            if not api_key:
                st.error("Add a Gemini API Key in the sidebar or Secrets first.")
            else:
                with st.spinner(f"Synthesizing sector pulse for {sel_sec_p} with `{gemini_model}`..."):
                    try:
                        raw_memo = generate_sector_pulse_memo(api_key, period_filter=(None if sel_sec_p == "ALL" else sel_sec_p), model_name=gemini_model)
                        st.session_state["t6_sec_memo_md"] = clean_ai_markdown(raw_memo)
                    except Exception as ex:
                        st.error(f"Sector synthesis failed: {ex}")
        if st.session_state.get("t6_sec_memo_md"):
            with st.container(border=True):
                st.markdown(st.session_state["t6_sec_memo_md"])
            st.download_button("⬇ Download Sector Memo (.md)", st.session_state["t6_sec_memo_md"].encode("utf-8"), file_name=f"solar_sector_pulse_{sel_sec_p.replace(' ', '_')}.md", mime="text/markdown")
    else:
        dd_id = st.selectbox("Select Company for Deep-Dive", options=[c["id"] for c in companies], format_func=lambda x: f"{x} — {comp_by_id[x]['name']}", key="dd_co")
        dd_co = comp_by_id[dd_id]
        try:
            from v198_engine import get_variant_view as _gvv, get_revision_log_with_returns as _grl
            _vv = _gvv(dd_id)
            if _vv and (_vv.get("consensus_view") or _vv.get("variant_view")):
                _ks_s = f"{_vv.get('kill_switch_metric')} {_vv.get('kill_switch_op')} {_vv.get('kill_switch_threshold')} ({_vv.get('kill_switch_period')}) — Live: {_vv.get('last_live_value') if _vv.get('last_live_value') is not None else 'N/A'} [{_vv.get('status')}]"
                _st_col = "error" if _vv.get("status") == "TRIGGERED" else "info"
                getattr(st, _st_col)(
                    f"**{_vv.get('stance', 'Neutral')}** · **Market Expects:** {_vv.get('consensus_view') or '—'}  \n"
                    f"**My Variant View:** {_vv.get('variant_view') or '—'}  \n"
                    f"**Kill-Switch:** `{_ks_s}` *(edit in Tab 10 → Data)*"
                )
        except Exception:
            pass
        dd_cap = next((r for r in capacity_db.get("manufacturing", []) if r["id"] == dd_id), None) or next((r for r in capacity_db.get("ipp", []) if r["id"] == dd_id), {})
        dd_mem = thesis_db.get("companies", {}).get(dd_id, {})
        dd_for = forensics_db.get("companies", {}).get(dd_id, {})
        dd_proms_all = sort_rows_by_period_desc(get_management_promises(company_id=dd_id), key="quarter_w4")
        for _pr in dd_proms_all:
            _pr["category"] = canonical_promise_category(_pr.get("category"))
            if _pr.get("actual_value") is not None:
                _pr["status"] = reconcile_promise_status_deterministic(_pr.get("promise") or _pr.get("target") or "", _pr.get("actual_value"), str(_pr.get("status") or "OPEN"))
            _pr["status"] = flag_overdue_promise(_pr.get("status"), _pr.get("deadline") or _pr.get("target_date") or _pr.get("timeline"))
        _p_tot = len(dd_proms_all)
        _p_del = sum(1 for x in dd_proms_all if str(x.get("status","")).upper() == "DELIVERED")
        _p_ot = sum(1 for x in dd_proms_all if str(x.get("status","")).upper() == "ON_TRACK")
        _p_dly = sum(1 for x in dd_proms_all if str(x.get("status","")).upper() == "DELAYED")
        _p_opn = sum(1 for x in dd_proms_all if str(x.get("status","")).upper() == "OPEN")

        st.markdown(f"### {dd_co['name']} (`{dd_co['ticker_yf']}`) — {(dd_co.get('bucket') or dd_co.get('layer') or 'Other')}")
        src_caption("**Sources:** `companies.json`, `capacity_gw.json`, `forensics.json`, `thesis_memory.json`, `solar_memory.db`")
        dc1, dc2, dc3, dc4 = st.columns(4)
        dd_doc_cnt = get_company_doc_count(dd_id, len(dd_mem.get("ingested_docs", [])))
        kpi_card(dc1, "Living Stance", dd_mem.get("stance", "Neutral"), f"Docs: {dd_doc_cnt} · Track: {_p_del + _p_ot}/{_p_tot}", "mut")
        kpi_card(dc2, "Module Live (GW)", fmt_cell(dd_cap.get("module_gw_live", dd_cap.get("operational_mw"))), f"Last verified: {dd_cap.get('last_verified_date', 'N/A')}")
        kpi_card(dc3, "Cell Live (GW)", fmt_cell(dd_cap.get("cell_gw_live", dd_cap.get("solar_mw"))), f"UC/Planned: {fmt_cell(dd_cap.get('cell_gw_uc_planned', dd_cap.get('uc_mw')))}")
        kpi_card(dc4, "BESS", fmt_cell(dd_cap.get("bess_gwh_live", dd_cap.get("deployed_bess_mwh"))), "Mfg GWh / IPP MWh", "amb")

        # v1.8 Cross-Tab Auto-Diagnosis Card (Financials + Concall + Sector Peers)
        _dd_qtrs = get_available_quarters(company_id=dd_id)
        if _dd_qtrs:
            with st.container(border=True):
                st.markdown("##### 🔗 Cross-Tab Auto-Diagnosis (Financials + Concall + Peers)")
                _diag_q = st.selectbox("Period", options=_dd_qtrs, key=f"diag_q_{dd_id}")
                _diag = build_cross_tab_diagnosis(dd_id, _diag_q)
                _dc1, _dc2, _dc3 = st.columns(3)
                _dc1.metric("Signal", _diag["signal_label"])
                _dc2.metric("Company Tag", _diag["company_direction"])
                _dc3.metric("Peer Median EBITDA %", f"{_diag['peer_median_ebitda_pct']}%" if _diag["peer_median_ebitda_pct"] is not None else "—")
                if st.button("🧠 Run Cross-Tab Synthesis", key=f"diag_ai_{dd_id}"):
                    api_key = get_api_key()
                    if not api_key:
                        st.error("Add a Gemini API Key in the sidebar or Secrets first.")
                    else:
                        with st.spinner(f"Linking Financials + Concall + Peers for {dd_id} ({_diag_q})..."):
                            st.session_state[f"diag_md_{dd_id}"] = generate_cross_tab_diagnosis_note(api_key, dd_id, _diag_q, model_name=gemini_model)
                if st.session_state.get(f"diag_md_{dd_id}"):
                    st.markdown(st.session_state[f"diag_md_{dd_id}"])

        if st.button("🧠 Generate Living Investment Memo", key="t6_memo_btn", type="primary"):
            api_key = get_api_key()
            if not api_key:
                st.error("Add a Gemini API Key in the sidebar or Secrets first.")
            else:
                with st.spinner(f"Drafting living investment memo for {dd_id} with `{gemini_model}`..."):
                    try:
                        raw_memo = generate_company_living_memo(api_key, dd_id, dd_co["name"], model_name=gemini_model)
                        st.session_state[f"t6_memo_md_{dd_id}"] = clean_ai_markdown(raw_memo)
                    except Exception as ex:
                        st.error(f"Living memo failed: {ex}")
        if st.session_state.get(f"t6_memo_md_{dd_id}"):
            with st.container(border=True):
                st.markdown(st.session_state[f"t6_memo_md_{dd_id}"])
            st.download_button("⬇ Download Memo (.md)", st.session_state[f"t6_memo_md_{dd_id}"].encode("utf-8"), file_name=f"{dd_id}_living_memo.md", mime="text/markdown")

        _dd_co_name = next((c.get('name', dd_id) for c in companies if c.get('id') == dd_id), dd_id)
        render_company_tearsheet_download(dd_id, _dd_co_name)
        # v1.9.5: Data Completeness Pill + Lightweight #3 Variant Perception & Kill-Switch + #5 Verified Lock
        _comp_b = get_data_completeness_badges(dd_id)
        _comp_str = " · ".join(f"{k} {'✓' if v else '✗'}" for k, v in _comp_b.items())
        st.caption(f"**Data Completeness:** {_comp_str}")
        with st.expander("Variant Perception, Kill-Switch & Analyst Verification Lock", expanded=False):
            _tm_all = load_json("thesis_memory.json", {})
            _tm_co = _tm_all.get(dd_id, {}) if isinstance(_tm_all, dict) else {}
            _vp = _tm_co.get("variant_perception", {}) if isinstance(_tm_co, dict) else {}
            vc1, vc2 = st.columns(2)
            _vp_cons = vc1.text_input("Consensus Assumption", value=str(_vp.get("consensus", "")), key=f"vp_cons_{dd_id}")
            _vp_ours = vc2.text_input("Our Terminal View", value=str(_vp.get("our_view", "")), key=f"vp_ours_{dd_id}")
            vc3, vc4 = st.columns(2)
            _vp_cat = vc3.text_input("Next Catalyst Date", value=str(_vp.get("next_catalyst", "")), key=f"vp_cat_{dd_id}")
            _vp_kill = vc4.text_input("Thesis Kill-Switch", value=str(_vp.get("kill_switch", "")), key=f"vp_kill_{dd_id}")
            _vp_ver = st.checkbox("Human-Verified Lock (mark current thesis/numbers as Verified ✓)", value=bool(_vp.get("verified", False)), key=f"vp_ver_{dd_id}")
            _vp_cite = st.text_input("Verification Citation [Doc · Page · Date]", value=str(_vp.get("citation", "")), key=f"vp_cite_{dd_id}")
            if st.button("Save Variant & Verification Lock", key=f"vp_save_{dd_id}"):
                if not isinstance(_tm_all, dict):
                    _tm_all = {}
                _tm_all.setdefault(dd_id, {})
                if isinstance(_tm_all[dd_id], dict):
                    _tm_all[dd_id]["variant_perception"] = {
                        "consensus": _vp_cons.strip(),
                        "our_view": _vp_ours.strip(),
                        "next_catalyst": _vp_cat.strip(),
                        "kill_switch": _vp_kill.strip(),
                        "verified": bool(_vp_ver),
                        "citation": _vp_cite.strip(),
                    }
                    save_json("thesis_memory.json", _tm_all)
                    st.session_state["v195_dirty_sync"] = True
                    st.success("Saved Variant Perception & Verification Lock. Click Sync in sidebar to persist.")
        st.markdown("#### Forensic Red-Flag Strip")
        src_caption("**Thresholds:** CFO/EBITDA >0.70x · WC Days rising >+25d flagged · CWIP/Gross Block >40% · RPT >10% · Pledge >10% · Auto-staged from Annual Reports / Reg 33 to Tab 9 (Inbox)")
        defs = forensics_db.get("metrics_definition", {})
        f_cols = st.columns(6)
        f_keys = ["cfo_to_ebitda", "wc_days", "cwip_to_gross_block_pct", "rpt_pct_revenue", "promoter_pledge_pct", "auditor_kmp_flag"]
        f_labels = ["CFO / EBITDA", "WC Days", "CWIP / GB %", "RPT % Rev", "Pledge %", "Auditor / KMP"]
        for col, fk, fl in zip(f_cols, f_keys, f_labels):
            val = dd_for.get(fk)
            cls = "mut"
            if isinstance(val, (int, float)):
                if fk == "cfo_to_ebitda": cls = "neg" if val < 0.70 else "pos"
                elif fk == "cwip_to_gross_block_pct": cls = "neg" if val > 40 else "pos"
                elif fk == "rpt_pct_revenue": cls = "neg" if val > 10 else "pos"
                elif fk == "promoter_pledge_pct": cls = "neg" if val > 10 else "pos"
            elif fk == "auditor_kmp_flag" and val not in (None, "", "Unverified", "None", "Clean"):
                cls = "neg"
            kpi_card(col, fl, f"{val}" if val is not None else "Unverified", defs.get(fk, "")[:26], cls)

        st.markdown(f"#### 12-Category Concall Topic Evolution — {dd_id}")
        render_topic_matrix(company_id=dd_id, key_prefix="t6")

        st.markdown(f"#### Management Promises & Deadlines Ledger — {dd_id}")
        pc_a, pc_b, pc_c, pc_d, pc_btn = st.columns([0.9, 0.9, 0.9, 0.9, 1.4])
        kpi_card(pc_a, "Delivered", str(_p_del), "", "pos")
        kpi_card(pc_b, "On Track", str(_p_ot), "", "mut")
        kpi_card(pc_c, "Delayed", str(_p_dly), "", "neg")
        kpi_card(pc_d, "Open", str(_p_opn), "", "amb")
        if pc_btn.button("🔄 Reconcile Promises", key="t6_rec_prom_btn", help="Checks OPEN & ON_TRACK promises against newer filings and updates statuses with [Quarter | Page X] proof."):
            api_key = get_api_key()
            if not api_key:
                st.error("Add a Gemini API Key in the sidebar or Secrets first.")
            else:
                with st.spinner(f"Reconciling promises for {dd_id}..."):
                    try:
                        rp_res = reconcile_promises_with_evidence(api_key, dd_id, model_name=gemini_model)
                        st.success(f"Updated {rp_res.get('updated', 0)} promise(s)!")
                        st.rerun()
                    except Exception as ex:
                        st.error(f"Promise reconciliation failed: {ex}")

        if dd_proms_all:
            hide_deliv = st.checkbox("Hide DELIVERED promises", value=False, key="t6_hide_deliv")
            show_proms = [x for x in dd_proms_all if not (hide_deliv and str(x.get("status","")).upper() == "DELIVERED")]
            grouped: dict[str, list[dict]] = {}
            for pr in show_proms:
                grouped.setdefault(str(pr.get("category") or "Other"), []).append(pr)
            for _cat, _items in grouped.items():
                with st.expander(f"{_cat} ({len(_items)})", expanded=True):
                    for pr in _items:
                        pst = str(pr.get("status", "OPEN")).upper()
                        ppill = "pill-green" if pst == "DELIVERED" else ("pill-red" if pst == "DELAYED" else ("pill-blue" if pst == "ON_TRACK" else "pill-amber"))
                        st.markdown(
                            f"<div class='panel-card' style='padding:7px 11px; margin-bottom:4px; font-size:12px;'>"
                            f"<span class='pill pill-slate'>{pr.get('quarter','')}</span> "
                            f"<span class='pill {ppill}'>{pst}</span> "
                            f"{pr.get('promise','')} "
                            f"<span style='color:#64748b;'>(Target: {pr.get('target_date','—')} · {pr.get('citation','')})</span></div>",
                            unsafe_allow_html=True,
                        )
        else:
            st.info(f"No management promises logged yet for {dd_id}. Ingest concalls in Tab 10 (Data) to populate deadlines & track delivery.")


# ==============================================================================
# TAB 8: RESEARCH LAB & MULTI-AGENT CIO
# ==============================================================================
with tabs[7]:
    r_left, r_right = st.columns([1.15, 1])
    with r_left:
        st.markdown("### Permanent Solar Research Paper Memory")
        src_caption("**Source:** User-Uploaded PDFs &bull; Auto-checks forecasts against **Tab 4 Overcapacity vs. Demand Bridge** &bull; Flags exact contradictions in **Tab 9 (Inbox)**")
        with st.expander("➕ Ingest New Solar Research Paper"):
            p_title = st.text_input("Paper Title", key="rp_title", placeholder="e.g. India Solar Overcapacity Outlook FY27-FY30")
            pc1, pc2 = st.columns(2)
            p_pub = pc1.text_input("Publisher", key="rp_pub", placeholder="e.g. ICRA / CRISIL / BNEF / MOFSL")
            p_date = pc2.text_input("Publish Date (YYYY-MM-DD)", value=datetime.now(IST).strftime("%Y-%m-%d"))
            p_pdf = st.file_uploader("Upload Research Paper PDF", type=["pdf"], key="rp_pdf")
            if st.button("Index Research Paper", type="primary"):
                api_key = get_api_key()
                if not api_key or not p_pdf or not p_title:
                    st.warning("Provide API key, Paper Title, and PDF file.")
                else:
                    with st.spinner(f"Cross-checking report vs live Overcapacity Bridge with `{gemini_model}`..."):
                        try:
                            out = ingest_research_paper(api_key, p_title, p_pub or "Unknown", p_date, p_pdf.getvalue(), model_name=gemini_model)
                            st.success(f"Added **{out['claims_added']}** claims, **{out.get('contradictions_flagged', 0)}** bridge contradictions & **{out['charts_suggested']}** chart suggestions (check Tab 8 Inbox)!")
                            st.markdown(out["summary"])
                        except Exception as e:
                            st.error(f"Error: {e}")

        q_mem = st.text_input("Search Permanent Memory (FTS5)", placeholder="e.g. ALMM List-III wafer margin BESS Section 232")
        if q_mem.strip():
            hits = search_memory(q_mem.strip(), limit=6)
            for h in hits:
                st.markdown(
                    f"<div class='panel-card' style='padding:9px 12px; font-size:12px;'>"
                    f"<b>{h['title']}</b> · <span class='pill pill-blue'>{h['company_id']} | {h['period']} | p.{h['page_num']}</span><br>"
                    f"{h['content'][:280]}...</div>",
                    unsafe_allow_html=True,
                )

        claims = claims_db.get("claims", [])
        if claims:
            for c in claims:
                stt = c.get("status", "Open")
                pcls = {"Confirmed": "pill-green", "Contradicted": "pill-red", "Outdated": "pill-slate"}.get(stt, "pill-amber")
                st.markdown(
                    f"<div class='panel-card' style='padding:10px 12px;'>"
                    f"<span class='pill {pcls}'>{stt}</span> <b>{c.get('claim', '')}</b><br>"
                    f"<span style='font-size:11px; color:#475569;'>{c.get('publisher','')} ({c.get('publish_date','')}) · {c.get('citation','')}</span></div>",
                    unsafe_allow_html=True,
                )
                vnotes = c.get("verification_notes", [])
                if vnotes:
                    with st.expander(f"Verification History ({len(vnotes)}) — {c.get('id')}"):
                        st.dataframe(pd.DataFrame(vnotes), use_container_width=True, hide_index=True)
        else:
            st.info("No solar research paper claims ingested yet.")

    with r_right:
        st.markdown("### Multi-Agent IC Debate (Bull / Bear / CIO)")
        src_caption(f"**AI Engine:** `{gemini_model}` grounded in SQLite FTS5 + `thesis_memory.json` + `prices_daily.json`")
        ic_co = st.selectbox("Debate Target Company", options=[c["id"] for c in companies], key="ic_co")
        ic_q = st.text_area("Investment Committee Question", value="Should we stay Constructive, Neutral, or Cautious over the next 4–6 quarters given ALMM List-II, cell ramp, and overcapacity risk?")
        if st.button("⚖️ Run Bull / Bear / CIO Debate", type="primary"):
            api_key = get_api_key()
            if not api_key:
                st.error("Enter a Gemini API Key in the sidebar or Secrets first.")
            else:
                with st.spinner("Running 3-agent Investment Committee debate..."):
                    try:
                        _peer_ctx = ""
                        try:
                            from v197_engine import build_cio_peer_context as _bcpc
                            _peer_ctx = _bcpc(ic_co, "Q2 FY27", companies)
                        except Exception:
                            _peer_ctx = ""
                        _var_ctx = ""
                        try:
                            from v198_engine import format_variant_context_for_cio as _fvcc
                            _var_ctx = _fvcc(ic_co)
                        except Exception:
                            _var_ctx = ""
                        debate = run_ic_debate(
                            topic=f"{comp_by_id[ic_co]['name']} ({ic_co}): {ic_q}",
                            company_id=ic_co,
                            api_key=api_key,
                            model=gemini_model,
                            peer_context=_peer_ctx,
                            variant_context=_var_ctx,
                        )
                        for role, colr, body in [
                            ("🟢 BULL ANALYST", "#16a34a", debate.get("bull", "")),
                            ("🔴 BEAR ANALYST", "#dc2626", debate.get("bear", "")),
                            ("⚖️ CIO VERDICT", "#0284c7", debate.get("cio", "")),
                        ]:
                            st.markdown(
                                f"<div class='panel-card' style='border-left:4px solid {colr};'>"
                                f"<h4 style='margin:0 0 6px 0;'>{role}</h4>"
                                f"<div style='font-size:12.5px; line-height:1.5;'>{body}</div></div>",
                                unsafe_allow_html=True,
                            )
                    except Exception as e:
                        st.error(f"IC Debate failed: {e}")


# ==============================================================================
# TAB 9: UNIFIED DATA INBOX & GATEKEEPER
# ==============================================================================
with tabs[8]:
    st.markdown("### Data Inbox & Signals (Unified Human-in-the-Loop Gatekeeper)")
    src_caption("**Zero-Deletion Governance:** All signals from Tabs 3, 4, 5, 6 & 7 land here first. Approve to commit live to `capacity_gw.json`, `policy_events.json`, `demand_supply_bridge.json`, `forensics.json`, or `solar_memory.db`!")

    props = pending_db.get("proposed_updates", [])
    contras = pending_db.get("contradictions", [])
    charts_sug = pending_db.get("suggested_charts", [])

    fc1, fc2, fc3 = st.columns([1.2, 1.4, 1.1])
    f_origin = fc1.multiselect("Origin Tab", options=["Tab 3", "Tab 4", "Tab 5", "Tab 7"], default=["Tab 3", "Tab 4", "Tab 5", "Tab 7"], key="inb_orig")
    f_type = fc2.multiselect("Signal Type", options=["CAPACITY_UPDATE", "PRICE_DISCLOSURE", "FORENSICS_UPDATE", "POLICY_SIGNAL", "CONTRADICTION", "CHART_IDEA"], default=["CAPACITY_UPDATE", "PRICE_DISCLOSURE", "FORENSICS_UPDATE", "POLICY_SIGNAL", "CONTRADICTION", "CHART_IDEA"], key="inb_type")
    f_prio = fc3.multiselect("Priority", options=["HIGH", "MEDIUM", "LOW"], default=["HIGH", "MEDIUM", "LOW"], key="inb_prio")

    def matches_filter(item: dict, default_type: str, default_origin: str = "Tab 5", default_prio: str = "MEDIUM") -> bool:
        return (
            item.get("origin_tab", default_origin) in f_origin
            and item.get("item_type", default_type) in f_type
            and item.get("priority", default_prio) in f_prio
        )

    # Smart Triage Bar (v1.6) — Auto-apply safe fill-ins & archive provably older-quarter duplicates
    st.markdown("#### ⚡ Smart Triage (Safe Rule-Based Automation)")
    st.caption("Never lets an older Indian FY quarter overwrite a newer one. Unparseable period labels are never auto-archived.")
    tr1, tr2, tr3 = st.columns([1.3, 1.4, 1.5])
    if st.button("✅ Bulk-Approve Low-Risk Cited Notes (skips Capacity/Price/Contradictions)", key="t9_bulk_lowrisk"):
        _blk_n = 0
        for _p in pending_db.get("proposed_updates", []):
            if _p.get("status") == "PENDING" and _p.get("item_type") not in ("CAPACITY_UPDATE", "PRICE_DISCLOSURE", "CONTRADICTION") and str(_p.get("citation") or "").strip():
                _p["status"] = "APPROVED"
                _blk_n += 1
        if _blk_n:
            save_json("pending_updates.json", pending_db)
            append_changelog("BULK_APPROVE_LOW_RISK", "pending_updates.json", "BATCH", f"Bulk-approved {_blk_n} low-risk cited notes (skipped Capacity/Price/Contradictions).")
            st.success(f"Bulk-approved **{_blk_n}** low-risk cited notes. Click **Sync** to save permanently.")
            st.rerun()
        else:
            st.info("No pending low-risk cited notes to bulk-approve.")
    if tr3.button("🔄 Reconcile DB → Inbox (0% AI)", key="triage_reconcile_db", help="Scans everything already saved in solar_memory.db and retroactively stages newer/mismatched metrics into the Data Inbox."):
        try:
            from memory_store import reconcile_db_to_inbox
            _rec_res = reconcile_db_to_inbox()
            if _rec_res["staged_count"] > 0:
                st.success(f"Scanned {_rec_res['scanned_companies']} companies — staged **{_rec_res['staged_count']}** new Inbox items! (Total pending: {_rec_res['total_pending']})")
                st.rerun()
            else:
                st.info(f"Scanned {_rec_res['scanned_companies']} companies — Inbox is already up to date with `solar_memory.db` (0 new items).")
        except Exception as _rx:
            st.error(f"Reconcile error: {_rx}")
    try:
        from memory_store import get_partial_or_empty_reg33_docs
        _rerun_rows = get_partial_or_empty_reg33_docs()
        if _rerun_rows:
            with st.expander(f"⚠️ Needs Re-Run Queue ({len(_rerun_rows)} partial / empty / duration-mismatched rows)", expanded=False):
                st.caption("These saved rows failed strict v1.9.6 Reg 33 guards (empty figures, revenue-only, or non-3M duration inside quarterly slot).")
                st.dataframe(pd.DataFrame(_rerun_rows)[["company_id", "period", "period_type", "basis", "revenue_cr", "op_ebitda_cr", "pat_cr", "identity_status", "identity_note"]], use_container_width=True, hide_index=True)
    except Exception:
        pass
    if tr1.button("⚡ Auto-Apply Safe Fill-Ins", key="triage_fill_btn", help="Fills only Unverified / None fields with cited [Page X] values from pending updates."):
        applied_n = 0
        cap_live = load_json("capacity_gw.json", {"manufacturing": [], "ipp": []})
        for_live = load_json("forensics.json", {"companies": {}, "metrics_definition": {}})
        for p in props:
            if p.get("status") != "PENDING":
                continue
            cur_v = str(p.get("current_value") or "").strip().lower()
            cit_v = str(p.get("citation") or "").strip()
            if cur_v in ("", "none", "unverified", "n/a") and ("page" in cit_v.lower() or "p." in cit_v.lower()):
                tgt = p.get("target_file")
                if tgt == "capacity_gw.json":
                    for grp in ("manufacturing", "ipp"):
                        for row in cap_live.get(grp, []):
                            if row.get("id") == p.get("entity_id"):
                                row[p["field"]] = p["proposed_value"]
                                row["last_verified_date"] = datetime.now(IST).strftime("%Y-%m-%d")
                                append_capacity_history(p["entity_id"], p["field"], p.get("current_value"), p["proposed_value"], cit_v, quarter=p.get("quarter", "Q3 FY27"))
                                p["status"] = "APPROVED"
                                applied_n += 1
                elif tgt == "forensics.json":
                    co_f = for_live.setdefault("companies", {}).setdefault(p.get("entity_id", ""), {})
                    co_f[p["field"]] = p["proposed_value"]
                    co_f["last_verified_date"] = datetime.now(IST).strftime("%Y-%m-%d")
                    p["status"] = "APPROVED"
                    applied_n += 1
        if applied_n:
            save_json("capacity_gw.json", cap_live)
            save_json("forensics.json", for_live)
            save_json("pending_updates.json", pending_db)
            append_changelog("SMART_TRIAGE_FILL", "multiple", "BATCH", f"Auto-applied {applied_n} safe Unverified->Verified fill-ins.")
            st.success(f"Auto-applied {applied_n} safe fill-ins!")
            st.rerun()
        else:
            st.info("No safe Unverified → Verified fill-ins with [Page X] citations found.")

    if tr2.button("🧹 Archive Stale Older-Quarter Duplicates", key="triage_stale_btn", help="Archives pending updates whose Indian FY quarter is strictly older than another pending/approved update for the same company+field."):
        best_qtr: dict[tuple[str, str], str] = {}
        for p in props:
            if p.get("status") in ("PENDING", "APPROVED") and p.get("entity_id") and p.get("field"):
                key_ef = (str(p.get("entity_id")), str(p.get("field")))
                qp = str(p.get("quarter") or "")
                if parse_period_rank(qp) is not None:
                    if key_ef not in best_qtr or is_older_period(best_qtr[key_ef], qp):
                        best_qtr[key_ef] = qp
        archived_n = 0
        for p in props:
            if p.get("status") != "PENDING":
                continue
            key_ef = (str(p.get("entity_id")), str(p.get("field")))
            qp = str(p.get("quarter") or "")
            if key_ef in best_qtr and is_older_period(qp, best_qtr[key_ef]):
                p["status"] = "ARCHIVED_STALE"
                archived_n += 1
        if archived_n:
            save_json("pending_updates.json", pending_db)
            append_changelog("SMART_TRIAGE_ARCHIVE", "pending_updates.json", "BATCH", f"Archived {archived_n} stale older-quarter duplicates.")
            st.success(f"Archived {archived_n} stale older-quarter updates! Remaining items are latest-quarter / real conflicts.")
            st.rerun()
        else:
            st.info("No provably older-quarter duplicates found.")

    pending_props = [p for p in props if p.get("status") == "PENDING" and matches_filter(p, "CAPACITY_UPDATE")]
    st.markdown(f"#### 1. Proposed Updates & Signals ({len(pending_props)} Shown / {sum(1 for p in props if p.get('status')=='PENDING')} Total Pending)")
    _pending_pds = [p for p in pending_props if p.get("item_type") == "PRICE_DISCLOSURE"]
    if _pending_pds:
        if st.button(f"➕ Bulk Add All {len(_pending_pds)} Price Benchmarks to Tab 3 (Keep Existing Values)", key="bulk_add_bm_btn"):
            for _bp in _pending_pds:
                append_price_benchmark(_bp)
                _bp["status"] = "APPROVED"
            save_json("pending_updates.json", pending_db)
            st.session_state["unsynced_changes"] = st.session_state.get("unsynced_changes", 0) + len(_pending_pds)
            st.success(f"Added {len(_pending_pds)} benchmarks to Tab 3! Click Sync in sidebar.")
            st.rerun()

    if pending_props:
        for _p_idx, p in enumerate(pending_props):
            pc1, pc2, pc3 = st.columns([3.5, 0.9, 0.7])
            prio = p.get("priority", "MEDIUM")
            prio_cls = "pill-red" if prio == "HIGH" else ("pill-amber" if prio == "MEDIUM" else "pill-slate")
            pc1.markdown(
                f"<div class='panel-card' style='padding:9px 12px; margin-bottom:4px;'>"
                f"<span class='pill pill-slate'>{p.get('origin_tab','Tab 5')}</span>"
                f"<span class='pill pill-blue'>{p.get('item_type','CAPACITY_UPDATE')}</span>"
                f"<span class='pill {prio_cls}'>{prio}</span> "
                f"<b>{p.get('entity_id')} · {p.get('field')}</b>: "
                f"<span class='amb'>{lookup_live_current_value(p)}</span> &rarr; <span class='pos'>{p.get('proposed_value')}</span><br>"
                f"<span style='font-size:11px; color:#475569;'>{p.get('citation','')} {p.get('note','')}</span></div>",
                unsafe_allow_html=True,
            )
            if pc2.button("Approve & Apply", key=f"app_{_p_idx}_{p['id']}"):
                tgt = p.get("target_file")
                if tgt == "capacity_gw.json":
                    cap_live = load_json("capacity_gw.json", {"manufacturing": [], "ipp": []})
                    for grp in ("manufacturing", "ipp"):
                        for row in cap_live.get(grp, []):
                            if row.get("id") == p.get("entity_id"):
                                old_v = row.get(p["field"])
                                row[p["field"]] = p["proposed_value"]
                                row["last_verified_date"] = datetime.now(IST).strftime("%Y-%m-%d")
                                append_capacity_history(
                                    p["entity_id"], p["field"], old_v, p["proposed_value"],
                                    p.get("citation", "Inbox Approval"),
                                    quarter=p.get("quarter", "Q3 FY27"),
                                )
                    save_json("capacity_gw.json", cap_live)
                elif tgt == "demand_supply_bridge.json":
                    br_live = load_json("demand_supply_bridge.json", {"years": []})
                    for yrow in br_live.get("years", []):
                        if str(yrow.get("fy")) == str(p.get("entity_id")):
                            try:
                                yrow[p["field"]] = float(p["proposed_value"])
                            except Exception:
                                yrow[p["field"]] = p["proposed_value"]
                    save_json("demand_supply_bridge.json", br_live)
                elif tgt == "forensics.json":
                    for_live = load_json("forensics.json", {"companies": {}, "metrics_definition": {}})
                    co_f = for_live.setdefault("companies", {}).setdefault(p.get("entity_id", ""), {})
                    co_f[p["field"]] = p["proposed_value"]
                    co_f["last_verified_date"] = datetime.now(IST).strftime("%Y-%m-%d")
                    save_json("forensics.json", for_live)
                elif tgt == "policy_events.json":
                    pol_live = load_json("policy_events.json", [])
                    pol_live.insert(0, {
                        "date": datetime.now(IST).strftime("%Y-%m-%d"),
                        "end_date": "Ongoing Watch",
                        "end_note": "Approved from Live News",
                        "region": "India",
                        "category": "Live Signal",
                        "title": p.get("field", "Policy Signal"),
                        "outlay_badge": "Live News Signal",
                        "outlay_cr_sort": 0,
                        "impact_rank": 12,
                        "status": "WATCH",
                        "budget_outlay": "Check Source",
                        "target_capacity": "—",
                        "actual_delivered": p.get("proposed_value", ""),
                        "impact_direction": "WATCH",
                        "affected_layers": ["Solar Module"],
                        "winners_tickers": [],
                        "pressured_tickers": [],
                        "summary": p.get("note", "Approved from Tab 4 Live Policy News."),
                        "why_it_matters": p.get("note", "Approved from Tab 4 Live Policy News."),
                        "tiers_or_mechanics": [],
                        "risks_watch": "Verify against official MNRE / PIB circular.",
                        "source": p.get("proposed_value", "Google News RSS"),
                        "source_url": p.get("citation", ""),
                        "timeline": [{"date": datetime.now(IST).strftime("%Y-%m-%d"), "event": "Flagged", "note": "Approved from Tab 9 (Inbox)."}],
                    })
                    save_json("policy_events.json", pol_live)
                p["status"] = "APPROVED"
                save_json("pending_updates.json", pending_db)
                append_changelog("APPROVE_UPDATE", tgt or "", p.get("entity_id", ""), f"{p.get('field')}: {p.get('current_value')} -> {p.get('proposed_value')}")
                st.success("Applied & logged permanently!")
                st.rerun()
            if p.get("item_type") == "PRICE_DISCLOSURE":
                if pc3.button("➕ Add Benchmark", key=f"bm_{_p_idx}_{p['id']}"):
                    append_price_benchmark(p)
                    p["status"] = "APPROVED"
                    save_json("pending_updates.json", pending_db)
                    st.session_state["unsynced_changes"] = st.session_state.get("unsynced_changes", 0) + 1
                    st.toast("Added to Tab 3 Price Benchmarks!")
                    st.rerun()
            if pc3.button("Dismiss", key=f"dis_{_p_idx}_{p['id']}"):
                p["status"] = "DISMISSED"
                save_json("pending_updates.json", pending_db)
                st.rerun()
    else:
        st.info("No pending updates match your current filters.")

    filt_contras = [c for c in contras if matches_filter(c, "CONTRADICTION", default_prio="HIGH")]
    _live_qa_conflicts = []
    try:
        from memory_store import get_conn as _gc_t9
        _c9 = _gc_t9()
        _live_qa_conflicts = _c9.execute(
            "SELECT company_id, period, qa_status, qa_note FROM financials_quarterly WHERE qa_status IN ('NEEDS_CHECK','NEEDS_RERUN','WARN') ORDER BY company_id, period DESC"
        ).fetchall()
        _c9.close()
    except Exception:
        pass
    _json_pend_cnt = sum(1 for c in filt_contras if c.get('status') == 'PENDING')
    st.markdown(f"#### 2. Contradictions Flagged ({_json_pend_cnt} JSON Pending · {len(_live_qa_conflicts)} DB Scorecard Conflicts)")
    if _live_qa_conflicts:
        with st.expander(f"⚠️ Live DB Scorecard Conflicts ({len(_live_qa_conflicts)}) — Review in Tab 10 QA Gate", expanded=True):
            st.dataframe(
                pd.DataFrame(_live_qa_conflicts, columns=["Company", "Period", "Status", "Conflict / Note"]),
                use_container_width=True, hide_index=True,
            )
    if filt_contras:
        st.dataframe(pd.DataFrame(filt_contras), use_container_width=True, hide_index=True)
    else:
        st.info("No contradictions flagged yet.")

    filt_charts = [c for c in charts_sug if matches_filter(c, "CHART_IDEA", default_prio="LOW")]
    st.markdown(f"#### 3. Suggested New Charts / Metrics ({len(filt_charts)})")
    if filt_charts:
        st.dataframe(pd.DataFrame(filt_charts), use_container_width=True, hide_index=True)
    else:
        st.info("When you upload a concall or research report, Gemini proposes new charts & metrics here.")

    st.markdown("#### 4. Data Health & Coverage Grid (0% AI)")
    _dh_rows = get_data_health_matrix(companies)
    if _dh_rows:
        st.dataframe(pd.DataFrame(_dh_rows), use_container_width=True, hide_index=True, height=min(360, 42 + 35 * len(_dh_rows)))

    st.markdown("#### 5. Automated PIB / MNRE Policy Discovery Scanner")
    src_caption("Scans PIB & MNRE announcements, drops hiring/tender noise, and classifies **New Scheme** vs. **Attach Milestone to Existing Scheme** with a 2-tier materiality checkbox.")
    if st.button("🔎 Scan PIB & MNRE for New Schemes / Extensions", key="t8_pol_scan"):
        with st.spinner("Scanning PIB & MNRE RSS feeds..."):
            st.session_state["t8_pol_hits"] = scan_policy_announcements(policy_events)
    _pol_hits = st.session_state.get("t8_pol_hits", [])
    if _pol_hits:
        for _pi, _ph in enumerate(_pol_hits[:10]):
            with st.container(border=True):
                _pc1, _pc2, _pc3 = st.columns([3.2, 1.3, 1.1])
                _pc1.markdown(f"**{_ph['date']}** · [{_ph['classification']}] [{_ph['title']}]({_ph['url']})")
                _target_opts = ["New Scheme"] + [e["title"] for e in policy_events]
                _def_idx = _target_opts.index(_ph["matched_scheme"]) if _ph["matched_scheme"] in _target_opts else 0
                _pc2.selectbox("Attach To", options=_target_opts, index=_def_idx, key=f"pd_tgt_{_pi}", label_visibility="collapsed")
                _pc3.checkbox("Tier-1 (Event Study)", value=bool(_ph["is_material"]), key=f"pd_mat_{_pi}")

    st.markdown("#### 6. Sync to GitHub *(JSON files only — push large `solar_memory.db` via Git)* & Undo")
    _sy1, _sy2 = st.columns(2)
    with _sy1:
        _gh_ready = is_github_sync_configured()
        st.caption("GitHub Token: **Configured ✅**" if _gh_ready else "GitHub Token: **Not set** (add `GITHUB_TOKEN` in Secrets)")
        if st.button("🟢 SYNC CHANGES TO GITHUB", key="t8_gh_sync_btn", use_container_width=True):
            _res_gh = sync_data_files_to_github()
            if _res_gh["ok"]:
                st.session_state["unsynced_changes"] = 0
                st.session_state["v195_dirty_sync"] = False
                st.success(_res_gh["message"])
                st.rerun()
            else:
                st.warning(_res_gh["message"])
        st.checkbox("Auto-sync after every approve (OFF by default)", value=False, key="t8_autosync_opt")
    with _sy2:
        _all_docs_undo = list_documents()
        if _all_docs_undo:
            _undo_map = {f"{d['company_id']} · {d['period']} · {d['doc_type']} ({d['title'][:28]})": d["doc_id"] for d in _all_docs_undo}
            _undo_lbl = st.selectbox("Select Entry to Remove (Test / Mistake)", options=list(_undo_map.keys()), key="t8_undo_sel")
            _undo_conf = st.checkbox(f"Confirm remove: {_undo_lbl[:45]}", value=False, key="t8_undo_conf")
            st.markdown("<div style='background:#dc2626;color:#fff;padding:4px 8px;border-radius:6px;font-weight:700;text-align:center;font-size:12px;'>DANGER ZONE — REVERSES SELECTED ENTRY</div>", unsafe_allow_html=True)
            if st.button("🔴 UNDO / REMOVE SELECTED ENTRY", key="t8_undo_btn", use_container_width=True, disabled=not _undo_conf):
                _del_counts = delete_document_records(_undo_map[_undo_lbl])
                st.session_state["unsynced_changes"] = st.session_state.get("unsynced_changes", 0) + 1
                st.success(f"Removed entry cleanly ({sum(_del_counts.values())} DB rows). Click **🟢 SYNC CHANGES TO GITHUB** to save removal permanently.")
                st.rerun()
        else:
            st.info("No ingested documents in `solar_memory.db` yet to undo.")

    st.markdown("#### 7. Manual Backup Download (.zip & DB)")
    _db_path_bk = os.path.join(DATA_DIR, "solar_memory.db")
    if os.path.exists(_db_path_bk):
        with open(_db_path_bk, "rb") as _dbf:
            st.download_button(
                "⬇ Download solar_memory.db Backup",
                _dbf.read(),
                file_name="solar_memory_backup.db",
                mime="application/octet-stream",
                key="t9_db_bk_btn",
            )
    src_caption("**Streamlit Cloud Note:** Containers reset after sleep. After approving updates, click below to download `data/` and upload to GitHub so nothing is lost.")
    ex_zip, ex1, ex2 = st.columns([1.6, 1, 1])
    ex_zip.download_button(
        "⬇ Export Updated Data Bundle (.zip)",
        data=build_data_bundle_zip(),
        file_name=f"solar_terminal_data_{datetime.now(IST).strftime('%Y%m%d_%H%M')}.zip",
        mime="application/zip",
        use_container_width=True,
    )
    ex_zip.caption("**Full backup of everything** (concalls, `solar_memory.db`, capacities, policies & logs). Click after ingesting or before rebooting, then upload to GitHub `data/`.")
    ex1.download_button("Export capacity_gw.json", json.dumps(capacity_db, indent=2).encode("utf-8"), "capacity_gw.json", "application/json", use_container_width=True)
    ex1.caption("**Just live GW capacities.** Use when you only approved a capacity edit and want to replace that one file in GitHub `data/`.")
    ex2.download_button("Export changelog.json", json.dumps(changelog, indent=2).encode("utf-8"), "changelog.json", "application/json", use_container_width=True)
    ex2.caption("**Permanent edit audit trail** (old → new, date & source). Use to review history or push just the log file to GitHub `data/`.")

    st.markdown("#### 8. Permanent Audit Trail — What Changed Recently (`changelog.json`)")
    if changelog:
        st.dataframe(pd.DataFrame(changelog).iloc[::-1], use_container_width=True, hide_index=True)
    render_revert_applied_control()
    render_saved_data_manager()


    st.markdown("#### 10. Price-Stamped Revision Log (Read-Only Track Record)")
    try:
        from v198_engine import get_revision_log_with_returns as _grl9
        _revs9 = _grl9(company_id=None, prices_db=prices_db, limit=100)
        if _revs9:
            st.dataframe(pd.DataFrame(_revs9)[["event_date_ist", "company_id", "event_type", "old_value", "new_value", "price_at_event", "ret_30d_pct", "ret_since_pct", "alpha_since_pct", "trigger_note"]], use_container_width=True, hide_index=True)
        else:
            st.caption("No stance flips, promise slips, or kill-switch triggers logged yet.")
    except Exception:
        pass


# ==============================================================================
# TAB 10: DATA HUB (SINGLE SOURCE OF TRUTH)
# ==============================================================================
with tabs[9]:
    try:
        from v198_engine import render_data_hub_tab as _rdht
        def _t10_sync():
            _res_gh = sync_data_files_to_github()
            if _res_gh.get("ok"):
                st.session_state["unsynced_changes"] = 0
                st.session_state["v195_dirty_sync"] = False
                st.success(_res_gh.get("message", "Synced to GitHub."))
                st.rerun()
            else:
                st.warning(_res_gh.get("message", "Sync failed."))
        def _t10_reconcile():
            try:
                from memory_store import reconcile_db_to_inbox as _rdbi
                _r = _rdbi()
                st.success(f"Reconciled: {_r}")
            except Exception as _re:
                st.error(f"Reconcile failed: {_re}")
        _rdht(
            companies=companies,
            prices_db=prices_db,
            api_key=get_api_key(),
            gemini_model=gemini_model,
            sync_cb=_t10_sync,
            reconcile_cb=_t10_reconcile,
        )
    except Exception as _t10_ex:
        st.error(f"Tab 10 Data Hub error: {_t10_ex}")
