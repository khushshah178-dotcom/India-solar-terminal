"""
India Solar Intelligence Terminal v1.1
8-Tab Institutional-Grade Dark Research Terminal
Append-Only / Zero-Deletion Philosophy · Local-First JSON + SQLite FTS5
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st
import streamlit.components.v1 as components

from ic_debate import run_ic_debate
from ingest_event import (
    append_capacity_history,
    append_changelog,
    ingest_company_document,
    ingest_research_paper,
)
from memory_store import list_documents, search_memory
from nse_fetcher import download_nse_pdf, fetch_nse_announcements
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
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');
    html, body, [class*="css"] {
        font-family: 'Inter', system-ui, -apple-system, sans-serif;
        color: #0f172a;
    }
    .stApp { background-color: #f8fafc; }
    section[data-testid="stSidebar"] { background-color: #ffffff; border-right: 1px solid #e2e8f0; }
    .block-container { padding-top: 1.1rem; padding-bottom: 2rem; max-width: 1480px; }
    .tabular { font-variant-numeric: tabular-nums; }

    /* Clean subtle blue/slate sidebar multiselect chips */
    span[data-baseweb="tag"] {
        background-color: #e0f2fe !important;
        border: 1px solid #7dd3fc !important;
        color: #0c4a6e !important;
        font-weight: 600 !important;
    }
    span[data-baseweb="tag"] span { color: #0c4a6e !important; }

    /* Crisp white KPI cards */
    .kpi-card {
        background: #ffffff;
        border: 1px solid #cbd5e1;
        border-radius: 10px;
        padding: 13px 16px;
        margin-bottom: 8px;
        box-shadow: 0 1px 2px rgba(15,23,42,0.04);
    }
    .kpi-label { font-size: 11px; color: #475569; font-weight: 600; text-transform: uppercase; letter-spacing: 0.45px; margin-bottom: 4px; }
    .kpi-val { font-size: 25px; font-weight: 700; color: #0f172a; font-variant-numeric: tabular-nums; line-height: 1.15; }
    .kpi-sub { font-size: 12px; margin-top: 4px; font-variant-numeric: tabular-nums; }
    .pos { color: #15803d; font-weight: 600; }
    .neg { color: #dc2626; font-weight: 600; }
    .amb { color: #b45309; font-weight: 600; }
    .mut { color: #475569; }

    /* Clean HTML source caption above every chart/table */
    .src-cap {
        font-size: 11.5px;
        color: #475569;
        margin: 2px 0 8px 0;
        padding: 3px 0;
        border-bottom: 1px dashed #cbd5e1;
    }
    .src-cap b { color: #0f172a; }
    .src-cap code { background: #e2e8f0; color: #0f172a; padding: 1px 4px; border-radius: 4px; font-size: 10.5px; }

    /* Clean white policy / alert / memo cards */
    .dark-card {
        background: #ffffff;
        border: 1px solid #cbd5e1;
        border-radius: 10px;
        padding: 12px 15px;
        margin-bottom: 10px;
        color: #0f172a !important;
        box-shadow: 0 1px 2px rgba(15,23,42,0.04);
    }
    .dark-card h4, .dark-card strong, .dark-card b { color: #0f172a !important; }
    .dark-card p, .dark-card div { color: #334155 !important; }

    .pill {
        display: inline-block;
        padding: 2px 8px;
        border-radius: 999px;
        font-size: 10.5px;
        font-weight: 700;
        margin-right: 4px;
    }
    .pill-green { background: #dcfce7; color: #166534; border: 1px solid #86efac; }
    .pill-red { background: #fee2e2; color: #991b1b; border: 1px solid #fca5a5; }
    .pill-amber { background: #fef3c7; color: #92400e; border: 1px solid #fcd34d; }
    .pill-blue { background: #e0f2fe; color: #075985; border: 1px solid #7dd3fc; }
    .pill-slate { background: #f1f5f9; color: #334155; border: 1px solid #cbd5e1; }

    /* Hide tiny duplicate dataframe hover toolbar (replaced by clean labeled action bars) */
    [data-testid="stElementToolbar"] { display: none !important; }

    /* Crisp solid Download CSV buttons */
    div[data-testid="stDownloadButton"] > button {
        background-color: #0284c7 !important;
        color: #ffffff !important;
        border: none !important;
        font-weight: 600 !important;
        border-radius: 8px !important;
    }
    div[data-testid="stDownloadButton"] > button:hover {
        background-color: #0369a1 !important;
    }

    /* Clean tab bar */
    button[data-baseweb="tab"] { font-size: 13px !important; font-weight: 600 !important; padding: 8px 12px !important; color: #334155 !important; }
    button[data-baseweb="tab"][aria-selected="true"] { color: #0284c7 !important; }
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
    import re as _re
    html = _re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", text)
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
changelog = load_json("changelog.json", [])
history_rows = load_jsonl("capacity_history.jsonl")

input_prices_path = DATA_DIR / "input_prices.csv"
input_df = pd.read_csv(input_prices_path) if input_prices_path.exists() else pd.DataFrame()

comp_by_id = {c["id"]: c for c in companies}
all_layers = sorted({(c.get("bucket") or c.get("layer") or "Other") for c in companies})

# --- Sidebar ---
with st.sidebar:
    st.markdown("### ☀️ India Solar Terminal")
    st.caption("v1.2 · Clean Light Research Desk · Append-Only DB")

    gemini_model = st.selectbox(
        "Gemini Model",
        options=["gemini-3.5-flash-lite", "gemini-2.5-flash", "gemini-2.5-pro"],
        index=0,
        help="Use gemini-3.5-flash-lite for fast high-quota PDF ingestion; 2.5-pro for deep IC debates.",
    )
    st.text_input(
        "Gemini API Key (optional override)",
        type="password",
        key="gemini_api_key_input",
        placeholder="Uses Streamlit Secrets if blank",
    )
    selected_layers = st.multiselect(
        "Filter Value Chain Layers",
        options=all_layers,
        default=all_layers,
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
        f"Market data: `{prices_db.get('updated_at_ist', 'Not fetched yet')}`\n\n"
        f"DB Philosophy: **Append-Only** (no historical data is deleted; updates log to `capacity_history.jsonl` & `changelog.json`)."
    )

# --- Header ---
st.markdown("## India Solar Intelligence Terminal <span class='pill pill-blue'>v1.2 LIVE</span>", unsafe_allow_html=True)

tabs = st.tabs([
    "1. Overview & Value Chain",
    "2. Desk Brief & Pulse",
    "3. Prices & FY28E EBITDA",
    "4. Policy & Schemes",
    "5. Earnings & Concall Brain",
    "6. Company Deep-Dive",
    "7. Research Lab & CIO",
    "8. Data Inbox & Signals",
])

# ==============================================================================
# TAB 1: OVERVIEW & ANIMATED SUN-TO-GRID VALUE CHAIN
# ==============================================================================
with tabs[0]:
    st.markdown("### Animated Sun-to-Grid Value Chain")
    src_caption("**Interactive Diagram:** Plain-English solar economics &bull; Click **Solar Panel** to expand Quartz &rarr; Polysilicon &rarr; Ingot &rarr; Wafer &rarr; Cell &rarr; Module")
    components.html(SUN_TO_GRID_HTML, height=455, scrolling=False)

    st.markdown("### Symmetric 10-Vertical Manufacturing Capacity Matrix")
    src_caption(
        f"**Source:** Seeded from Screener.in, press releases & company disclosures (as of `{capacity_db.get('as_of_date', 'N/A')}`) · "
        "3-state fields: `Number` / `N/A` / `Unverified` · Flags rows >90 days old as `DATA_STALE`"
    )
    mfg_rows = capacity_db.get("manufacturing", [])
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
                "FY26 Utilization %": (f"{r.get('fy26_module_util_pct'):g}%" if isinstance(r.get("fy26_module_util_pct"), (int, float)) else fmt_cell(r.get("fy26_module_util_pct"))),
                "Order Book (GW)": fmt_cell(r.get("order_book_gw")),
                "Order Book (₹ Cr)": (f"₹{r.get('order_book_cr'):,.0f} Cr" if isinstance(r.get("order_book_cr"), (int, float)) else fmt_cell(r.get("order_book_cr"))),
                "Freshness": stale,
                "Verified": r.get("last_verified_date", ""),
                "Source": r.get("source_doc", ""),
            })
        mfg_df = pd.DataFrame(display_rows)
        c1, c2, c3 = st.columns([1.8, 1.8, 0.85])
        q_mfg = c1.text_input("Search manufacturer / vertical", key="mfg_search", placeholder="e.g. Waaree, BESS, Unverified")
        all_mfg_cols = list(mfg_df.columns)
        sel_mfg_cols = c2.multiselect("Show Columns", options=all_mfg_cols, default=all_mfg_cols, key="mfg_cols_pick")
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

        st.dataframe(
            mfg_df.style.map(style_capacity),
            use_container_width=True,
            hide_index=True,
            height=390,
        )

    col_ipp, col_bridge = st.columns([1.05, 1.35])
    with col_ipp:
        st.markdown("### IPP Developers — Deployed BESS (MWh)")
        src_caption("**Source:** Screener.in (Dec 2026) · Note: IPP storage is **Deployed MWh** (distinct from Mfg **GWh**)")
        ipp_rows = capacity_db.get("ipp", [])
        if ipp_rows:
            st.dataframe(
                pd.DataFrame([
                    {
                        "Ticker": r.get("id"),
                        "Company": r.get("company_name"),
                        "Op (MW)": fmt_cell(r.get("operational_mw")),
                        "Solar (MW)": fmt_cell(r.get("solar_mw")),
                        "UC (MW)": fmt_cell(r.get("uc_mw")),
                        "Deployed BESS (MWh)": fmt_cell(r.get("deployed_bess_mwh")),
                        "Verified": r.get("last_verified_date"),
                    }
                    for r in ipp_rows
                ]),
                use_container_width=True,
                hide_index=True,
            )

    with col_bridge:
        st.markdown("### India Overcapacity vs. Demand Bridge (GW/yr)")
        src_caption("**Source:** Editable planning template (`data/demand_supply_bridge.json`) — update via Data Inbox from research papers")
        years = bridge_db.get("years", [])
        if years:
            bdf = pd.DataFrame(years)
            bdf["total_demand_gw"] = bdf["domestic_demand_gw"] + bdf["export_demand_gw"]
            fig = go.Figure()
            fig.add_trace(go.Bar(name="Total Demand (Dom+Exp)", x=bdf["fy"], y=bdf["total_demand_gw"], marker_color="#22c55e"))
            fig.add_trace(go.Bar(name="Effective Module Supply", x=bdf["fy"], y=bdf["effective_module_supply_gw"], marker_color="#38bdf8"))
            fig.add_trace(go.Bar(name="Effective Cell Supply", x=bdf["fy"], y=bdf["effective_cell_supply_gw"], marker_color="#f59e0b"))
            fig.update_layout(
                barmode="group",
                template="plotly_white",
                paper_bgcolor="#ffffff",
                plot_bgcolor="#ffffff",
                height=310,
                margin=dict(l=35, r=15, t=48, b=30),
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0, font=dict(size=11)),
                yaxis_title="GW / yr",
            )
            st.plotly_chart(fig, use_container_width=True)

    with st.expander("📜 Append-Only Capacity History Timeline (`capacity_history.jsonl`)"):
        src_caption("**Zero-Deletion Log:** Every approved capacity change is appended here permanently with old → new values.")
        if history_rows:
            st.dataframe(pd.DataFrame(history_rows).iloc[::-1], use_container_width=True, hide_index=True)
        else:
            st.info("No history entries yet.")


# ==============================================================================
# TAB 2: DESK BRIEF & MARKET PULSE
# ==============================================================================
with tabs[1]:
    sub_indices = prices_db.get("sub_indices", {})
    stocks_raw = prices_db.get("stocks", [])
    idx_series = prices_db.get("index_series", [])

    # Sub-index toggle + return mode toggle
    t_col1, t_col2 = st.columns([2.2, 1])
    sub_choice = t_col1.radio(
        "Solar Sub-Index View",
        options=["all_22", "mfg_10", "epc_ipp_9"],
        format_func=lambda k: {
            "all_22": "All Value Chain (22)",
            "mfg_10": "Pure-Play Manufacturing (10)",
            "epc_ipp_9": "EPC + IPP (9)",
        }[k],
        horizontal=True,
    )
    ret_mode = t_col2.radio(
        "3Y / 5Y Display Mode",
        options=["Absolute %", "CAGR %"],
        horizontal=True,
    )

    stats = sub_indices.get(sub_choice, prices_db.get("solar_index_stats", {}))
    all_stats = prices_db.get("solar_index_stats", {})

    # Compact Top Ticker Strip
    if stocks_raw:
        top_strip = sorted([s for s in stocks_raw if s.get("status") in ("OK", "IPO_LT_50D") and s.get("ret_1d") is not None], key=lambda x: abs(x["ret_1d"]), reverse=True)[:8]
        if top_strip:
            strip_html = " &nbsp;|&nbsp; ".join(
                f"<b>{s['id']}</b> ₹{s['last_close']} <span class='{'pos' if s['ret_1d'] >= 0 else 'neg'}'>{s['ret_1d']:+.2f}%</span>"
                for s in top_strip
            )
            st.markdown(f"<div class='dark-card' style='padding:8px 14px; font-size:12px;'>{strip_html}</div>", unsafe_allow_html=True)

    # 4 Crisp KPI Cards
    k1, k2, k3, k4 = st.columns(4)
    def kpi_card(col, label, val, sub, sub_cls="mut"):
        col.markdown(
            f"<div class='kpi-card'><div class='kpi-label'>{label}</div>"
            f"<div class='kpi-val'>{val}</div>"
            f"<div class='kpi-sub {sub_cls}'>{sub}</div></div>",
            unsafe_allow_html=True,
        )

    r1m = stats.get("ret_1m")
    b1m = stats.get("nifty500_ret_1m")
    kpi_card(
        k1,
        "Sub-Index (1M)",
        fmt_pct(r1m),
        f"vs Nifty 500: {fmt_pct(b1m)}",
        "pos" if (r1m or 0) >= (b1m or 0) else "neg",
    )
    r1y = stats.get("ret_1y")
    b1y = stats.get("nifty500_ret_1y")
    kpi_card(
        k2,
        "Sub-Index (1Y)",
        fmt_pct(r1y),
        f"Nifty 500: {fmt_pct(b1y)}",
        "pos" if (r1y or 0) >= (b1y or 0) else "neg",
    )
    dd = stats.get("drawdown_52w_pct")
    kpi_card(
        k3,
        "Drawdown vs 52W High",
        fmt_pct(dd),
        f"3M: {fmt_pct(stats.get('ret_3m'))} · 6M: {fmt_pct(stats.get('ret_6m'))}",
        "neg" if (dd or 0) <= -15 else "amb",
    )
    b50 = all_stats.get("pct_above_50dma")
    cnt50 = all_stats.get("above_50dma_count", 0)
    tot50 = all_stats.get("dma50_total", 0)
    univ_tot = all_stats.get("universe_count", len(companies))
    note_dma = f"{cnt50}/{tot50} stocks" + (f" ({univ_tot - tot50} IPO<50d/no data)" if tot50 < univ_tot else "")
    kpi_card(
        k4,
        "Breadth (>50-DMA)",
        f"{b50:.0f}%" if b50 is not None else "—",
        f"{note_dma} · >200-DMA: {all_stats.get('pct_above_200dma', '—')}%",
        "pos" if (b50 or 0) >= 50 else "neg",
    )

    # 2-column split: Chart left, Desk Alerts + Winners/Losers right
    left, right = st.columns([1.6, 1])
    with left:
        st.markdown("#### Equal-Weight Solar Index vs. Nifty 500")
        src_caption(f"**Live:** Yahoo Finance (`yfinance`) · Daily 4:25 PM IST · Rebased to 100 · Updated `{prices_db.get('updated_at_ist', 'Pending first v1.1 Action run')}`")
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
            # Support both v1 (solar_ew) and v1.1 (solar_all/mfg/epc_ipp) seamlessly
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
                    fig_idx.add_trace(go.Scatter(x=sub_df["date"], y=sub_df["n500_rb"], name="Nifty 500 (^CRSLDX)", line=dict(color="#475569", width=1.8, dash="dot")))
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
        st.markdown("#### Desk Alerts")
        src_caption("**Deterministic Rules:** ≥5% move, ≥2.5x vol, breadth <30%, drawdown ≤-15%")
        alerts = alerts_db.get("alerts", [])
        if alerts:
            for a in alerts[:6]:
                sev = a.get("severity", "MEDIUM")
                cls = "pill-red" if sev == "HIGH" else "pill-amber"
                st.markdown(
                    f"<div class='dark-card' style='padding:9px 12px; margin-bottom:6px;'>"
                    f"<span class='pill {cls}'>{sev}</span> <b>{a.get('entity', '')}</b> — {a.get('message', '')}</div>",
                    unsafe_allow_html=True,
                )
        else:
            st.info("No threshold alerts triggered today.")

        valid_today = [s for s in stocks_raw if s.get("ret_1d") is not None]
        if valid_today:
            best = sorted(valid_today, key=lambda x: x["ret_1d"], reverse=True)[:3]
            worst = sorted(valid_today, key=lambda x: x["ret_1d"])[:3]
            wc1, wc2 = st.columns(2)
            with wc1:
                st.caption("Top Gainers (1D)")
                for s in best:
                    st.markdown(f"**{s['id']}** <span class='pos'>{s['ret_1d']:+.2f}%</span>", unsafe_allow_html=True)
            with wc2:
                st.caption("Top Losers (1D)")
                for s in worst:
                    st.markdown(f"**{s['id']}** <span class='neg'>{s['ret_1d']:+.2f}%</span>", unsafe_allow_html=True)

    # Full Leaderboard Table with Search + CSV Download + YES/NO badges
    st.markdown("#### Universe Leaderboard")
    src_caption("**Live:** Yahoo Finance (`yfinance`) · `—` shown honestly for recent IPOs with <3Y / <5Y trading history · Filtered by sidebar layers")
    if stocks_raw:
        k3y = "cagr_3y" if ret_mode == "CAGR %" else "ret_3y"
        k5y = "cagr_5y" if ret_mode == "CAGR %" else "ret_5y"
        lb_rows = []
        for s in stocks_raw:
            if (s.get("bucket") or s.get("layer") or "Other") not in selected_layers:
                continue
            a50 = s.get("above_50dma")
            badge_50 = "YES" if a50 is True else ("NO" if a50 is False else "IPO<50d")
            lb_rows.append({
                "Ticker": s.get("id"),
                "Company": s.get("name"),
                "Layer": (s.get("bucket") or s.get("layer") or "Other"),
                "Close (₹)": s.get("last_close"),
                "1D %": s.get("ret_1d"),
                "1M %": s.get("ret_1m"),
                "3M %": s.get("ret_3m"),
                "6M %": s.get("ret_6m"),
                "1Y %": s.get("ret_1y"),
                f"3Y {'CAGR' if ret_mode=='CAGR %' else 'Abs'} %": s.get(k3y),
                f"5Y {'CAGR' if ret_mode=='CAGR %' else 'Abs'} %": s.get(k5y),
                "DD 52W %": s.get("drawdown_52w_pct"),
                ">50 DMA": badge_50,
                "Vol/20D": s.get("vol_vs_20d"),
            })
        lb_df = pd.DataFrame(lb_rows)
        sc1, sc2, sc3 = st.columns([1.8, 1.8, 0.85])
        q_lb = sc1.text_input("Search ticker or company", key="lb_search", placeholder="e.g. WAAREE, EPC, KPI")
        if not lb_df.empty:
            all_lb_cols = list(lb_df.columns)
            sel_lb_cols = sc2.multiselect("Show Columns", options=all_lb_cols, default=all_lb_cols, key="lb_cols_pick")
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
            if v == "YES":
                return "background-color: #dcfce7; color: #166534; font-weight: 700;"
            if v == "NO":
                return "background-color: #fee2e2; color: #991b1b; font-weight: 700;"
            return "background-color: #f1f5f9; color: #475569;"

        if lb_df.empty:
            st.info("No stocks match your current layer filter or search query.")
        else:
            ret_cols = [c for c in lb_df.columns if c.endswith("%")]
            styler = lb_df.style
            if ret_cols:
                styler = styler.map(style_ret, subset=ret_cols)
            if ">50 DMA" in lb_df.columns:
                styler = styler.map(style_dma, subset=[">50 DMA"])
            fmt_dict = {c: (lambda x: "—" if pd.isna(x) else f"{x:+.2f}%") for c in ret_cols}
            if "Close (₹)" in lb_df.columns:
                fmt_dict["Close (₹)"] = lambda x: "—" if pd.isna(x) else f"₹{x:,.2f}"
            st.dataframe(
                styler.format(fmt_dict, na_rep="—"),
                use_container_width=True,
                hide_index=True,
                height=480,
            )


# ==============================================================================
# TAB 3: GLOBAL INPUT PRICES (5Y) & FY28E PROJECTED EBITDA SIMULATOR
# ==============================================================================
with tabs[2]:
    left_p, right_p = st.columns([1.25, 1])
    with left_p:
        st.markdown("### 5Y Input Prices (2022–2026) & India DCR Premium")
        src_caption("**Source:** Verified Bernreuter / IMARC benchmarks + editable monthly template (`data/input_prices.csv`) · **Append-Only** (never deletes past rows)")
        unit_mode = st.radio("Display Currency for Module / Cell", options=["₹/W", "$/W"], horizontal=True)
        if not input_df.empty:
            pdf = input_df.copy()
            pdf["global_mod_inr_w"] = pdf["module_global_usd_w"] * pdf["usd_inr"]
            pdf["cell_inr_w"] = pdf["topcon_cell_usd_w"] * pdf["usd_inr"]
            pdf["dcr_mod_usd_w"] = pdf["india_dcr_module_inr_w"] / pdf["usd_inr"]
            pdf["dcr_prem_inr_w"] = pdf["india_dcr_module_inr_w"] - pdf["global_mod_inr_w"]
            pdf["dcr_prem_pct"] = (pdf["dcr_prem_inr_w"] / pdf["global_mod_inr_w"]) * 100.0

            latest = pdf.iloc[-1]
            m1, m2, m3 = st.columns(3)
            m1.metric("Polysilicon Spot", f"${latest['polysilicon_usd_kg']:.2f}/kg", "Bernreuter Dec '26")
            m2.metric("DCR Premium (₹/W)", f"₹{latest['dcr_prem_inr_w']:.2f}/W", f"+{latest['dcr_prem_pct']:.1f}% vs Global")
            m3.metric("TOPCon Cell", f"${latest['topcon_cell_usd_w']:.3f}/W", f"₹{latest['cell_inr_w']:.2f}/W")

            fig_p = go.Figure()
            if unit_mode == "₹/W":
                fig_p.add_trace(go.Scatter(x=pdf["month"], y=pdf["india_dcr_module_inr_w"], name="India DCR Module (₹/W)", line=dict(color="#fbbf24", width=2.5), mode="lines+markers"))
                fig_p.add_trace(go.Scatter(x=pdf["month"], y=pdf["global_mod_inr_w"], name="Global Module (₹/W)", line=dict(color="#38bdf8", width=2.2), mode="lines+markers"))
                fig_p.add_trace(go.Scatter(x=pdf["month"], y=pdf["cell_inr_w"], name="TOPCon Cell (₹/W)", line=dict(color="#22c55e", width=2), mode="lines+markers"))
                ytitle = "₹ / W"
            else:
                fig_p.add_trace(go.Scatter(x=pdf["month"], y=pdf["dcr_mod_usd_w"], name="India DCR Module ($/W)", line=dict(color="#fbbf24", width=2.5), mode="lines+markers"))
                fig_p.add_trace(go.Scatter(x=pdf["month"], y=pdf["module_global_usd_w"], name="Global Module ($/W)", line=dict(color="#38bdf8", width=2.2), mode="lines+markers"))
                fig_p.add_trace(go.Scatter(x=pdf["month"], y=pdf["topcon_cell_usd_w"], name="TOPCon Cell ($/W)", line=dict(color="#22c55e", width=2), mode="lines+markers"))
                ytitle = "$ / W"
            fig_p.update_layout(
                template="plotly_white",
                paper_bgcolor="#ffffff",
                plot_bgcolor="#ffffff",
                height=310,
                margin=dict(l=35, r=15, t=44, b=30),
                legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="left", x=0, font=dict(size=10.5)),
                yaxis_title=ytitle,
            )
            st.plotly_chart(fig_p, use_container_width=True)

            with st.expander("➕ Append New Price Rows (CSV Upload — Zero Deletion)"):
                up_csv = st.file_uploader("Upload CSV with matching columns (`month,polysilicon_usd_kg,...`)", type=["csv"], key="price_csv_up")
                if up_csv is not None and st.button("Append Rows to input_prices.csv"):
                    try:
                        new_df = pd.read_csv(up_csv)
                        combined = pd.concat([input_df, new_df], ignore_index=True)
                        combined = combined.drop_duplicates(subset=["month"], keep="last").sort_values("month")
                        combined.to_csv(input_prices_path, index=False)
                        append_changelog("APPEND_PRICES_CSV", "input_prices.csv", "SECTOR", f"Appended/updated {len(new_df)} price rows.")
                        st.success(f"Appended {len(new_df)} rows cleanly without deleting historical records! Refresh to see updates.")
                    except Exception as e:
                        st.error(f"Could not append CSV: {e}")

            st.dataframe(pdf[["month", "polysilicon_usd_kg", "topcon_cell_usd_w", "module_global_usd_w", "india_dcr_module_inr_w", "usd_inr", "source_note"]], use_container_width=True, hide_index=True, height=220)

    with right_p:
        st.markdown("### Company-Preset FY28E Projected EBITDA Simulator")
        src_caption("**Deterministic Model:** Auto-fills real GW capacity & FY26 util % from `capacity_gw.json` · *Ceteris Paribus* scenario")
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

        st.caption(f"Installed Module Capacity: **{cap_gw:.2f} GW** · FY26 Actual Util: **{def_util:.1f}%** · Source: {preset.get('source_doc', '')}")
        eff_util = st.slider("Effective FY28E Utilization (%)", 20.0, 100.0, min(95.0, def_util), 1.0)
        module_asp = st.slider("Blended Module ASP (₹/W)", 12.0, 32.0, def_asp, 0.25)
        captive_pct = st.slider("Captive Cell Share (%)", 0.0, 100.0, def_captive, 5.0)
        bought_cell_usd = st.slider("Bought Cell Cost ($/W)", 0.020, 0.090, 0.032, 0.002)
        usd_inr = st.slider("USD / INR", 78.0, 92.0, 84.8, 0.2)
        other_bom_move = st.slider("Other BOM / Wafer Cost Move (₹/W)", -3.0, 3.0, 0.0, 0.1)
        opex_inr_w = st.slider("Fixed Opex & Conversion (₹/W)", 1.5, 6.0, 3.0, 0.1)
        scenario_note = st.text_input("Scenario Note (editable)", value="Base FY28E Ceteris Paribus — assumes ALMM List-II spread holds")

        # Deterministic unit economics math (1 GW = 1,000 MW = 1,000,000,000 W -> ₹1/W = ₹100 Cr/GW)
        sales_gw = cap_gw * (eff_util / 100.0)
        rev_cr = sales_gw * module_asp * 100.0
        captive_cell_inr_w = 5.5 + other_bom_move * 0.4  # illustrative domestic wafer+cell cash cost
        bought_cell_inr_w = bought_cell_usd * usd_inr * 1.275  # 27.5% BCD+AIDC landed proxy
        blended_cell_inr_w = (captive_pct / 100.0) * captive_cell_inr_w + (1.0 - captive_pct / 100.0) * bought_cell_inr_w
        non_cell_bom_inr_w = 6.2 + other_bom_move  # glass + EVA + backsheet + frame + junction box
        total_cost_inr_w = blended_cell_inr_w + non_cell_bom_inr_w + opex_inr_w
        ebitda_inr_w = module_asp - total_cost_inr_w
        ebitda_cr = sales_gw * ebitda_inr_w * 100.0
        ebitda_margin = (ebitda_cr / rev_cr * 100.0) if rev_cr else 0.0
        ebitda_per_mw = (ebitda_cr / (sales_gw * 1000.0)) if sales_gw > 0 else 0.0

        o1, o2 = st.columns(2)
        kpi_card(o1, "Projected Revenue (FY28E)", f"₹{rev_cr:,.0f} Cr", f"Sales Vol: {sales_gw:.2f} GW", "mut")
        kpi_card(o2, "Projected EBITDA (FY28E)", f"₹{ebitda_cr:,.0f} Cr", f"Margin: {ebitda_margin:.1f}% · ₹{ebitda_per_mw:.2f} Cr/MW", "pos" if ebitda_cr > 0 else "neg")
        st.markdown(
            f"<div class='dark-card' style='font-size:11.5px;'>"
            f"<b>Cost Stack (₹/W):</b> Blended Cell ₹{blended_cell_inr_w:.2f} + Non-Cell BOM ₹{non_cell_bom_inr_w:.2f} + Opex ₹{opex_inr_w:.2f} = <b>₹{total_cost_inr_w:.2f}/W</b> "
            f"&rarr; EBITDA Spread <b>₹{ebitda_inr_w:+.2f}/W</b><br>"
            f"<i>Note: {scenario_note}</i></div>",
            unsafe_allow_html=True,
        )


# ==============================================================================
# TAB 4: POLICY, SCHEMES & REGULATORY RADAR
# ==============================================================================
with tabs[3]:
    st.markdown("### Policy, Schemes & Regulatory Radar")
    src_caption("**Sources:** MNRE, PIB, CBIC (Union Budget 2025-26), Rajya Sabha replies (Dec 2026) · All dark cards styled with explicit `#f8fafc` contrast")
    status_filter = st.multiselect(
        "Filter by Status",
        options=["ACTIVE", "UPCOMING", "WATCH"],
        default=["ACTIVE", "UPCOMING", "WATCH"],
    )
    filtered_pol = [e for e in policy_events if e.get("status", "ACTIVE") in status_filter]
    if filtered_pol:
        st.dataframe(
            pd.DataFrame([
                {
                    "Scheme / Rule": e.get("title"),
                    "Category": e.get("category"),
                    "Status": e.get("status"),
                    "Budget / Outlay": e.get("budget_outlay"),
                    "Target GW / GWh": e.get("target_capacity"),
                    "Effective Date": e.get("date"),
                    "Affected Layers": ", ".join(e.get("affected_layers", [])),
                    "Official Source": e.get("source"),
                }
                for e in filtered_pol
            ]),
            use_container_width=True,
            hide_index=True,
            height=300,
        )
        for e in filtered_pol:
            stt = e.get("status", "ACTIVE")
            pcls = "pill-green" if stt == "ACTIVE" else ("pill-amber" if stt == "UPCOMING" else "pill-red")
            st.markdown(
                f"<div class='dark-card'>"
                f"<span class='pill {pcls}'>{stt}</span> "
                f"<span class='pill pill-slate'>{e.get('category', '')}</span> "
                f"<span class='pill pill-blue'>{e.get('date', '')}</span>"
                f"<h4 style='margin:6px 0 4px 0; color:#0f172a;'>{e.get('title', '')}</h4>"
                f"<div style='font-size:12.5px; color:#334155; margin-bottom:5px;'>{e.get('summary', '')}</div>"
                f"<div style='font-size:11px; color:#475569;'><b>Outlay:</b> {e.get('budget_outlay', '')} &nbsp;|&nbsp; "
                f"<b>Target:</b> {e.get('target_capacity', '')} &nbsp;|&nbsp; <b>Source:</b> {e.get('source', '')}</div>"
                f"</div>",
                unsafe_allow_html=True,
            )


# ==============================================================================
# TAB 5: EARNINGS & CROSS-SECTOR CONCALL BRAIN
# ==============================================================================
with tabs[4]:
    st.markdown("### Ingest Concall / Reg 33 / Investor Presentation / Annual Report")
    src_caption("**AI Pipeline:** Gemini reads full PDF (auto-detects scanned PDFs) &rarr; 10-vertical subsidiary gap scan &rarr; contradiction check vs `capacity_gw.json` &rarr; stages updates in **Data Inbox (Tab 8)**")

    DOC_TYPE_LABELS = {
        "concall_transcript": "Concall Transcript",
        "reg33_result": "Reg 33 Financial Result",
        "investor_presentation": "Investor Presentation",
        "annual_report": "Annual Report",
    }

    ic1, ic2, ic3, ic4 = st.columns([1.4, 0.8, 0.8, 1.2])
    sel_co_id = ic1.selectbox("Company", options=[c["id"] for c in companies], format_func=lambda x: f"{x} — {comp_by_id[x]['name']}")
    sel_qtr = ic2.selectbox("Quarter", options=["Q1", "Q2", "Q3", "Q4", "Full Year"])
    sel_fy = ic3.selectbox("FY", options=["FY28", "FY27", "FY26", "FY25", "FY24", "FY23", "FY22"], index=1)
    sel_doc_type = ic4.selectbox("Document Type", options=list(DOC_TYPE_LABELS.keys()), format_func=lambda k: DOC_TYPE_LABELS[k])
    period_str = f"{sel_qtr}_{sel_fy}" if sel_qtr != "Full Year" else sel_fy

    # NSE Auto-Fetch Panel
    with st.expander("⚡ Auto-Fetch Latest Filing PDF from NSE (beta — fallback to manual upload for BSE-only INA.BO)"):
        if st.button(f"Fetch Recent {DOC_TYPE_LABELS[sel_doc_type]} Links for {sel_co_id}"):
            with st.spinner("Querying NSE India corporate announcements..."):
                filings, err = fetch_nse_announcements(comp_by_id[sel_co_id]["ticker_yf"], sel_doc_type)
            if err:
                st.warning(err)
            else:
                st.session_state["nse_filings_list"] = filings
        for idx_f, fl in enumerate(st.session_state.get("nse_filings_list", [])):
            fc1, fc2 = st.columns([4, 1])
            fc1.markdown(f"**{fl['date']}** — {fl['desc']} ({fl['subject'][:90]})")
            if fc2.button("Use PDF", key=f"use_nse_{idx_f}"):
                with st.spinner("Downloading PDF from NSE..."):
                    b, derr = download_nse_pdf(fl["pdf_url"])
                if derr:
                    st.error(derr)
                else:
                    st.session_state["fetched_pdf_bytes"] = b
                    st.session_state["fetched_pdf_name"] = f"{sel_co_id}_{period_str}_{sel_doc_type}.pdf"
                    st.success(f"Loaded PDF ({len(b)//1024} KB). Click **Ingest & Run Belief Revision** below!")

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
            with st.spinner(f"Reading PDF with `{gemini_model}`, scanning 10 verticals & checking contradictions..."):
                try:
                    res = ingest_company_document(
                        api_key=api_key,
                        company_id=sel_co_id,
                        company_name=comp_by_id[sel_co_id]["name"],
                        period=period_str,
                        doc_type=sel_doc_type,
                        title=pdf_name,
                        pdf_bytes=pdf_bytes,
                        model_name=gemini_model,
                    )
                    st.success(
                        f"Done! {res['pages']} pages ({'Direct scanned-PDF mode' if res['scanned_pdf_direct_mode'] else str(res['chunks_indexed']) + ' FTS5 chunks'}) · "
                        f"Staged **{res['staged_proposals']}** DB updates & **{res['staged_contradictions']}** contradictions in **Tab 8: Data Inbox**."
                    )
                    st.markdown(res["analysis"].get("executive_summary", ""))
                except Exception as exc:
                    st.error(f"Ingestion failed: {exc}")

    st.markdown("### Stance Change Log (Append-Only Audit Trail)")
    src_caption("**Source:** `data/thesis_memory.json` · Built cumulatively from User-Uploaded PDFs")
    co_mem = thesis_db.get("companies", {}).get(sel_co_id, {})
    scl = co_mem.get("stance_change_log", [])
    if scl:
        st.dataframe(pd.DataFrame(scl).iloc[::-1], use_container_width=True, hide_index=True)
    else:
        st.info(f"No stance updates logged yet for {sel_co_id}. Upload or auto-fetch a PDF above.")

    st.markdown("### Guidance vs. Actuals Ledger")
    gl = co_mem.get("guidance_ledger", [])
    if gl:
        st.dataframe(pd.DataFrame(gl).iloc[::-1], use_container_width=True, hide_index=True)
    else:
        st.info("Guidance commitments will accumulate here quarter by quarter.")


# ==============================================================================
# TAB 6: COMPANY DEEP-DIVE & FORENSIC STRIP
# ==============================================================================
with tabs[5]:
    dd_id = st.selectbox("Select Company for Deep-Dive", options=[c["id"] for c in companies], format_func=lambda x: f"{x} — {comp_by_id[x]['name']}", key="dd_co")
    dd_co = comp_by_id[dd_id]
    dd_cap = next((r for r in capacity_db.get("manufacturing", []) if r["id"] == dd_id), None) or next((r for r in capacity_db.get("ipp", []) if r["id"] == dd_id), {})
    dd_mem = thesis_db.get("companies", {}).get(dd_id, {})
    dd_for = forensics_db.get("companies", {}).get(dd_id, {})

    st.markdown(f"### {dd_co['name']} (`{dd_co['ticker_yf']}`) — {(dd_co.get('bucket') or dd_co.get('layer') or 'Other')}")
    src_caption("**Sources:** `companies.json`, `capacity_gw.json`, `forensics.json`, `thesis_memory.json`")
    dc1, dc2, dc3, dc4 = st.columns(4)
    kpi_card(dc1, "Living Stance", dd_mem.get("stance", "Neutral"), f"Docs ingested: {len(dd_mem.get('ingested_docs', []))}", "blue" if False else "mut")
    kpi_card(dc2, "Module Live (GW)", fmt_cell(dd_cap.get("module_gw_live", dd_cap.get("operational_mw"))), f"Last verified: {dd_cap.get('last_verified_date', 'N/A')}")
    kpi_card(dc3, "Cell Live (GW)", fmt_cell(dd_cap.get("cell_gw_live", dd_cap.get("solar_mw"))), f"UC/Planned: {fmt_cell(dd_cap.get('cell_gw_uc_planned', dd_cap.get('uc_mw')))}")
    kpi_card(dc4, "BESS", fmt_cell(dd_cap.get("bess_gwh_live", dd_cap.get("deployed_bess_mwh"))), "Mfg GWh / IPP MWh", "amb")

    st.markdown("#### Forensic Red-Flag Strip")
    src_caption("**Thresholds:** CFO/EBITDA >0.70x · WC Days rising >+25d flagged · CWIP/Gross Block >40% · RPT >10% · Pledge >10%")
    defs = forensics_db.get("metrics_definition", {})
    f_cols = st.columns(6)
    f_keys = ["cfo_to_ebitda", "wc_days", "cwip_to_gross_block_pct", "rpt_pct_revenue", "promoter_pledge_pct", "auditor_kmp_flag"]
    f_labels = ["CFO / EBITDA", "WC Days", "CWIP / GB %", "RPT % Rev", "Pledge %", "Auditor / KMP"]
    for col, fk, fl in zip(f_cols, f_keys, f_labels):
        val = dd_for.get(fk)
        is_red = (fk == "promoter_pledge_pct" and isinstance(val, (int, float)) and val > 10)
        kpi_card(col, fl, f"{val}" if val is not None else "Unverified", defs.get(fk, "")[:26], "neg" if is_red else "mut")


# ==============================================================================
# TAB 7: RESEARCH LAB & MULTI-AGENT CIO
# ==============================================================================
with tabs[6]:
    r_left, r_right = st.columns([1.15, 1])
    with r_left:
        st.markdown("### Permanent Solar Research Paper Memory")
        src_caption("**Source:** User-Uploaded PDFs &bull; Indexed into SQLite FTS5 &bull; Claims stored permanently with append-only `verification_notes`")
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
                    with st.spinner(f"Extracting permanent claims & chart suggestions with `{gemini_model}`..."):
                        try:
                            out = ingest_research_paper(api_key, p_title, p_pub or "Unknown", p_date, p_pdf.getvalue(), model_name=gemini_model)
                            st.success(f"Added **{out['claims_added']}** claims & **{out['charts_suggested']}** chart suggestions (check Tab 8 Inbox)!")
                            st.markdown(out["summary"])
                        except Exception as e:
                            st.error(f"Error: {e}")

        q_mem = st.text_input("Search Permanent Memory (FTS5)", placeholder="e.g. ALMM List-III wafer margin BESS")
        if q_mem.strip():
            hits = search_memory(q_mem.strip(), limit=6)
            for h in hits:
                st.markdown(
                    f"<div class='dark-card' style='padding:9px 12px; font-size:12px;'>"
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
                    f"<div class='dark-card' style='padding:10px 12px;'>"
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
                        co_mem = thesis_db.get("companies", {}).get(ic_co, {})
                        debate = run_ic_debate(
                            topic=f"{comp_by_id[ic_co]['name']} ({ic_co}): {ic_q}",
                            company_id=ic_co,
                            api_key=api_key,
                            model=gemini_model,
                        )
                        for role, colr, body in [
                            ("🟢 BULL ANALYST", "#22c55e", debate.get("bull", "")),
                            ("🔴 BEAR ANALYST", "#ef4444", debate.get("bear", "")),
                            ("⚖️ CIO VERDICT", "#38bdf8", debate.get("cio", "")),
                        ]:
                            st.markdown(
                                f"<div class='dark-card' style='border-left:4px solid {colr};'>"
                                f"<h4 style='margin:0 0 6px 0;'>{role}</h4>"
                                f"<div style='font-size:12.5px; line-height:1.5;'>{body}</div></div>",
                                unsafe_allow_html=True,
                            )
                    except Exception as e:
                        st.error(f"IC Debate failed: {e}")


# ==============================================================================
# TAB 8: DATA INBOX & SIGNALS (HUMAN-IN-THE-LOOP STAGING QUEUE)
# ==============================================================================
with tabs[7]:
    st.markdown("### Data Inbox & Signals (Human-in-the-Loop Approval Queue)")
    src_caption("**Append-Only Governance:** Approve AI-extracted updates to apply live to `capacity_gw.json`, archive old value to `capacity_history.jsonl`, and log to `changelog.json`.")

    props = pending_db.get("proposed_updates", [])
    contras = pending_db.get("contradictions", [])
    charts_sug = pending_db.get("suggested_charts", [])

    st.markdown(f"#### 1. Proposed DB Updates ({sum(1 for p in props if p.get('status')=='PENDING')} Pending)")
    pending_props = [p for p in props if p.get("status") == "PENDING"]
    if pending_props:
        for p in pending_props:
            pc1, pc2, pc3 = st.columns([3.5, 0.9, 0.7])
            pc1.markdown(
                f"<div class='dark-card' style='padding:9px 12px; margin-bottom:4px;'>"
                f"<span class='pill pill-blue'>{p.get('entity_id')}</span> <b>{p.get('field')}</b>: "
                f"<span class='amb'>{p.get('current_value')}</span> &rarr; <span class='pos'>{p.get('proposed_value')}</span><br>"
                f"<span style='font-size:11px; color:#475569;'>{p.get('citation','')} {p.get('note','')}</span></div>",
                unsafe_allow_html=True,
            )
            if pc2.button("Approve & Apply", key=f"app_{p['id']}"):
                if p.get("target_file") == "capacity_gw.json":
                    cap_live = load_json("capacity_gw.json", {"manufacturing": [], "ipp": []})
                    for grp in ("manufacturing", "ipp"):
                        for row in cap_live.get(grp, []):
                            if row.get("id") == p.get("entity_id"):
                                old_v = row.get(p["field"])
                                row[p["field"]] = p["proposed_value"]
                                row["last_verified_date"] = datetime.now(IST).strftime("%Y-%m-%d")
                                append_capacity_history(p["entity_id"], p["field"], old_v, p["proposed_value"], p.get("citation", "Inbox Approval"))
                    save_json("capacity_gw.json", cap_live)
                p["status"] = "APPROVED"
                save_json("pending_updates.json", pending_db)
                append_changelog("APPROVE_UPDATE", p.get("target_file", ""), p.get("entity_id", ""), f"{p.get('field')}: {p.get('current_value')} -> {p.get('proposed_value')}")
                st.success("Applied & logged to append-only history!")
                st.rerun()
            if pc3.button("Dismiss", key=f"dis_{p['id']}"):
                p["status"] = "DISMISSED"
                save_json("pending_updates.json", pending_db)
                st.rerun()
    else:
        st.info("No pending DB updates. Ingest a concall or research paper in Tab 5 or Tab 7 to populate the inbox.")

    st.markdown(f"#### 2. Contradictions Flagged ({sum(1 for c in contras if c.get('status')=='PENDING')} Pending)")
    if contras:
        st.dataframe(pd.DataFrame(contras), use_container_width=True, hide_index=True)
    else:
        st.info("No contradictions flagged yet.")

    st.markdown(f"#### 3. Suggested New Charts / Metrics ({len(charts_sug)})")
    if charts_sug:
        st.dataframe(pd.DataFrame(charts_sug), use_container_width=True, hide_index=True)
    else:
        st.info("When you upload a research report, Gemini proposes new charts & metrics here.")

    # Export updated JSONs
    ex1, ex2, ex3 = st.columns(3)
    ex1.download_button("Export capacity_gw.json", json.dumps(capacity_db, indent=2).encode("utf-8"), "capacity_gw.json", "application/json", use_container_width=True)
    ex2.download_button("Export pending_updates.json", json.dumps(pending_db, indent=2).encode("utf-8"), "pending_updates.json", "application/json", use_container_width=True)
    ex3.download_button("Export changelog.json", json.dumps(changelog, indent=2).encode("utf-8"), "changelog.json", "application/json", use_container_width=True)

    st.markdown("#### 4. Permanent Audit Trail — What Changed Recently (`changelog.json`)")
    if changelog:
        st.dataframe(pd.DataFrame(changelog).iloc[::-1], use_container_width=True, hide_index=True)