"""
India Solar Intelligence Terminal — Full v1 (All 6 Modules Live)
Frontend: Custom-styled Streamlit Cloud UI
Backend:  Deterministic Python math + daily 4:25 PM IST yfinance updater +
          SQLite FTS5 permanent memory + Gemini Belief-Revision & Multi-Agent IC
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
import streamlit as st

from ic_debate import ask_copilot, run_ic_debate
from ingest_event import ingest_company_filing, ingest_solar_paper
from memory_store import list_documents, search_memory

st.set_page_config(
    page_title="India Solar Intelligence Terminal",
    page_icon="☀️",
    layout="wide",
    initial_sidebar_state="expanded",
)

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"

st.markdown(
    """
    <style>
    .block-container { padding-top: 1.3rem; padding-bottom: 2.2rem; }
    .metric-card {
        background: #111827; border: 1px solid #1f2937;
        border-radius: 10px; padding: 14px 16px;
    }
    .metric-label { color: #9ca3af; font-size: 0.74rem; text-transform: uppercase; letter-spacing: 0.05em; }
    .metric-value { color: #f9fafb; font-size: 1.45rem; font-weight: 700; margin-top: 4px; }
    .metric-sub { color: #9ca3af; font-size: 0.78rem; margin-top: 2px; }
    .alert-high { background: rgba(239,68,68,0.12); border-left: 3px solid #ef4444; padding: 9px 13px; border-radius: 6px; margin-bottom: 8px; }
    .alert-medium { background: rgba(245,158,11,0.12); border-left: 3px solid #f59e0b; padding: 9px 13px; border-radius: 6px; margin-bottom: 8px; }
    .policy-card {
        background: #0f172a; border: 1px solid #1e293b; border-radius: 8px;
        padding: 12px 14px; margin-bottom: 8px;
    }
    .tag-pos { color: #34d399; font-weight: 600; font-size: 0.75rem; }
    .tag-neg { color: #f87171; font-weight: 600; font-size: 0.75rem; }
    </style>
    """,
    unsafe_allow_html=True,
)


def load_json(name: str, default):
    path = DATA_DIR / name
    if not path.exists():
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def get_api_key(sidebar_input: str) -> str:
    if sidebar_input and sidebar_input.strip():
        return sidebar_input.strip()
    try:
        secret = st.secrets.get("GEMINI_API_KEY", "")
        if secret:
            return secret
    except Exception:
        pass
    return os.getenv("GEMINI_API_KEY", "")


# Load all data stores
prices_data = load_json("prices_daily.json", None)
alerts_data = load_json("desk_alerts.json", {"alerts": [], "updated_at_ist": "Not run yet"})
companies = load_json("companies.json", [])
capacity = load_json("capacity_gw.json", {})
bridge = load_json("demand_supply_bridge.json", {"years": [], "value_chain_economics": []})
policy_events = load_json("policy_events.json", [])
forensics = load_json("forensics.json", {"companies": {}, "metrics_definition": {}})
thesis_memory = load_json("thesis_memory.json", {"companies": {}, "stance_change_log": [], "guidance_ledger": []})
research_claims = load_json("research_claims.json", {"papers": [], "claims": []})

input_prices_path = DATA_DIR / "input_prices.csv"
df_inputs = pd.read_csv(input_prices_path) if input_prices_path.exists() else pd.DataFrame()

comp_map = {c["id"]: c for c in companies}
updated = prices_data.get("updated_at_ist", "Awaiting first update_prices.py run") if prices_data else "Awaiting first update_prices.py run"

# Sidebar
with st.sidebar:
    st.subheader("⚙️ Controls & API Key")
    key_input = st.text_input(
        "Gemini API Key (optional)",
        type="password",
        help="Uses Streamlit Secrets (`GEMINI_API_KEY`) if set. Only needed for PDF ingestion, Copilot & IC Debate.",
    )
    active_key = get_api_key(key_input)
    model_choice = st.selectbox("Gemini Model", ["gemini-2.5-flash", "gemini-2.5-pro"], index=0)

    st.divider()
    st.subheader("Universe Filter")
    buckets = sorted({c["bucket"] for c in companies})
    selected_buckets = st.multiselect("Value-Chain Layer", buckets, default=buckets)

    st.divider()
    st.subheader("🧠 Living Memory Status")
    indexed_docs = list_documents()
    claims_list = research_claims.get("claims", [])
    st.write(f"**Tracked Stocks:** {len(companies)}")
    st.write(f"**Indexed Docs (SQLite):** {len(indexed_docs)}")
    st.write(f"**Solar Papers:** {len(research_claims.get('papers', []))}")
    st.write(f"**Research Claims:** {len(claims_list)}")
    st.write(f"**Companies w/ AI Thesis:** {len(thesis_memory.get('companies', {}))}")
    st.caption("Market sync: Mon–Fri 4:25 PM IST")

# Header
st.title("☀️ India Solar Intelligence Terminal")
st.caption(f"End-to-end Indian Solar Research Desk · {len(companies)} listed stocks · Last market sync: {updated}")

tabs = st.tabs([
    "1. Desk Brief & Pulse",
    "2. Value Chain & Capacity",
    "3. Prices, Policy & Sensitivity",
    "4. Earnings & Concall Brain",
    "5. Company Deep-Dive",
    "6. Research Lab & CIO",
])

# ── TAB 1: DESK BRIEF & SECTOR PULSE ────────────────────────────────────────
with tabs[0]:
    if not prices_data or not prices_data.get("stocks"):
        st.info(
            "Market snapshot not generated yet. Run `python update_prices.py` once "
            "(or trigger **Actions → Daily Solar Market Update** on GitHub) to populate live closes, "
            "the custom India Solar Index, and threshold Desk Alerts."
        )
    else:
        stats = prices_data.get("solar_index_stats", {})
        c1, c2, c3, c4 = st.columns(4)
        with c1:
            r1m, rel = stats.get("ret_1m"), stats.get("rel_vs_nifty500_1m_pct")
            st.markdown(
                f"<div class='metric-card'><div class='metric-label'>Solar Index (1M)</div>"
                f"<div class='metric-value'>{f'{r1m:+.2f}%' if r1m is not None else '—'}</div>"
                f"<div class='metric-sub'>vs Nifty 500: {f'{rel:+.2f}%' if rel is not None else '—'}</div></div>",
                unsafe_allow_html=True,
            )
        with c2:
            r1y, n1y = stats.get("ret_1y"), stats.get("nifty500_ret_1y")
            st.markdown(
                f"<div class='metric-card'><div class='metric-label'>Solar Index (1Y)</div>"
                f"<div class='metric-value'>{f'{r1y:+.2f}%' if r1y is not None else '—'}</div>"
                f"<div class='metric-sub'>Nifty 500 1Y: {f'{n1y:+.2f}%' if n1y is not None else '—'}</div></div>",
                unsafe_allow_html=True,
            )
        with c3:
            dd = stats.get("drawdown_52w_pct")
            st.markdown(
                f"<div class='metric-card'><div class='metric-label'>Drawdown vs 52W High</div>"
                f"<div class='metric-value'>{f'{dd:.2f}%' if dd is not None else '—'}</div>"
                f"<div class='metric-sub'>Equal-Weight {len(companies)}-stock index</div></div>",
                unsafe_allow_html=True,
            )
        with c4:
            b50, b200 = stats.get("pct_above_50dma"), stats.get("pct_above_200dma")
            cnt50 = f"{stats.get('above_50dma_count', 0)}/{stats.get('dma50_total', 0)}"
            st.markdown(
                f"<div class='metric-card'><div class='metric-label'>Breadth (&gt; 50-DMA)</div>"
                f"<div class='metric-value'>{f'{b50:.0f}%' if b50 is not None else '—'}</div>"
                f"<div class='metric-sub'>{cnt50} stocks · &gt;200-DMA: {f'{b200:.0f}%' if b200 is not None else '—'}</div></div>",
                unsafe_allow_html=True,
            )

        st.markdown("### Proactive Desk Alert Feed")
        alerts = alerts_data.get("alerts", [])
        if not alerts:
            st.success("No threshold alerts triggered on the latest close.")
        else:
            for a in alerts[:10]:
                css = "alert-high" if a.get("severity") == "HIGH" else "alert-medium"
                st.markdown(
                    f"<div class='{css}'><strong>[{a.get('type')}]</strong> {a.get('message')}</div>",
                    unsafe_allow_html=True,
                )

        series = prices_data.get("index_series", [])
        if series:
            df_idx = pd.DataFrame(series)
            fig = go.Figure()
            fig.add_trace(go.Scatter(x=df_idx["date"], y=df_idx["solar_ew"], name="India Solar Index (EW)", line=dict(color="#f59e0b", width=2.5)))
            if "nifty500" in df_idx.columns and df_idx["nifty500"].notna().any():
                fig.add_trace(go.Scatter(x=df_idx["date"], y=df_idx["nifty500"], name="Nifty 500", line=dict(color="#60a5fa", width=2, dash="dot")))
            fig.update_layout(
                title="Custom India Solar Index vs Nifty 500 (Rebased to 100)",
                height=370, template="plotly_dark",
                margin=dict(l=20, r=20, t=44, b=20),
                legend=dict(orientation="h", yanchor="bottom", y=1.02, x=0),
            )
            st.plotly_chart(fig, use_container_width=True)

        st.markdown("### Sector Stock Leaderboard")
        df_stocks = pd.DataFrame(prices_data["stocks"])
        df_stocks = df_stocks[df_stocks["bucket"].isin(selected_buckets)].copy()
        cols = ["symbol", "name", "bucket", "last_close", "ret_1d", "ret_1m", "ret_3m", "ret_1y", "drawdown_52w_pct", "above_50dma", "vol_vs_20d"]
        cols = [c for c in cols if c in df_stocks.columns]
        st.dataframe(
            df_stocks[cols].rename(columns={
                "symbol": "Ticker", "name": "Company", "bucket": "Value Chain",
                "last_close": "Close (₹)", "ret_1d": "1D %", "ret_1m": "1M %",
                "ret_3m": "3M %", "ret_1y": "1Y %", "drawdown_52w_pct": "DD 52W %",
                "above_50dma": ">50 DMA", "vol_vs_20d": "Vol/20D",
            }),
            use_container_width=True, hide_index=True,
        )

# ── TAB 2: VALUE CHAIN & GW CAPACITY MAP ────────────────────────────────────
with tabs[1]:
    st.markdown("### Sand-to-Grid: Value Chain Physics & Economics")
    econ = bridge.get("value_chain_economics", [])
    if econ:
        st.dataframe(pd.DataFrame(econ), use_container_width=True, hide_index=True)

    st.markdown("### India Overcapacity vs. Demand Bridge (GW / yr)")
    yrs = bridge.get("years", [])
    if yrs:
        df_b = pd.DataFrame(yrs)
        df_b["total_demand_gw"] = df_b["domestic_demand_gw"] + df_b["export_demand_gw"]
        df_b["module_surplus_gw"] = df_b["effective_module_supply_gw"] - df_b["total_demand_gw"]
        df_b["cell_surplus_gw"] = df_b["effective_cell_supply_gw"] - df_b["total_demand_gw"]

        fig_b = go.Figure()
        fig_b.add_trace(go.Bar(x=df_b["fy"], y=df_b["total_demand_gw"], name="Total Demand (Dom + Exp)", marker_color="#38bdf8"))
        fig_b.add_trace(go.Bar(x=df_b["fy"], y=df_b["effective_module_supply_gw"], name="Effective Module Supply", marker_color="#f59e0b"))
        fig_b.add_trace(go.Bar(x=df_b["fy"], y=df_b["effective_cell_supply_gw"], name="Effective Cell Supply", marker_color="#34d399"))
        fig_b.update_layout(barmode="group", template="plotly_dark", height=360, title="Annual GW Demand vs. Module & Cell Supply")
        st.plotly_chart(fig_b, use_container_width=True)

        fy28 = df_b[df_b["fy"] == "FY28E"]
        if not fy28.empty:
            r = fy28.iloc[0]
            st.caption(
                f"Editable planning seed — FY28E Module surplus: **{r['module_surplus_gw']:+.0f} GW** | "
                f"FY28E Cell surplus/deficit: **{r['cell_surplus_gw']:+.0f} GW**. "
                "Update `data/demand_supply_bridge.json` as research papers refine forecasts."
            )

    st.markdown("### GW / MW Capacity & Order Book Matrix")
    cap_tab1, cap_tab2, cap_tab3 = st.tabs(["Cell & Module Makers", "Solar EPC", "Renewable IPPs"])
    with cap_tab1:
        mfg = capacity.get("manufacturing", [])
        if mfg:
            df_m = pd.DataFrame(mfg)
            st.dataframe(df_m, use_container_width=True, hide_index=True)
            fig_m = px.bar(
                df_m.sort_values("module_gw_live", ascending=False),
                x="id", y=["module_gw_live", "cell_gw_live"],
                barmode="group", template="plotly_dark", height=320,
                title="Live Module vs. Live Cell Capacity (GW)",
            )
            st.plotly_chart(fig_m, use_container_width=True)
    with cap_tab2:
        epc = capacity.get("epc", [])
        if epc:
            st.dataframe(pd.DataFrame(epc), use_container_width=True, hide_index=True)
    with cap_tab3:
        ipp = capacity.get("ipp", [])
        if ipp:
            st.dataframe(pd.DataFrame(ipp), use_container_width=True, hide_index=True)

# ── TAB 3: INPUT PRICES, POLICY RADAR & SENSITIVITY ─────────────────────────
with tabs[2]:
    col_p1, col_p2 = st.columns([3, 2])
    with col_p1:
        st.markdown("### Global Input Price & Spread Tracker")
        if not df_inputs.empty:
            fig_ip = go.Figure()
            fig_ip.add_trace(go.Scatter(x=df_inputs["month"], y=df_inputs["module_global_usd_w"], name="Global Module ($/W)", line=dict(color="#f59e0b", width=2.5)))
            fig_ip.add_trace(go.Scatter(x=df_inputs["month"], y=df_inputs["topcon_cell_usd_w"], name="TOPCon Cell ($/W)", line=dict(color="#34d399", width=2.5)))
            fig_ip.update_layout(template="plotly_dark", height=300, title="Global Module vs. TOPCon Cell Spot ($/W)")
            st.plotly_chart(fig_ip, use_container_width=True)
            st.dataframe(df_inputs, use_container_width=True, hide_index=True)
        else:
            st.info("Add monthly price rows in `data/input_prices.csv`.")

    with col_p2:
        st.markdown("### Interactive EBITDA Sensitivity Simulator")
        st.caption("Illustrative ₹ Cr / GW module-maker annualized EBITDA impact:")
        vol_gw = st.slider("Annual Sales Volume (GW)", 1.0, 20.0, 5.0, 0.5)
        asp_delta = st.slider("Module ASP Move (₹/W)", -3.0, 3.0, -1.0, 0.25)
        cell_delta_usd = st.slider("Bought Cell Cost Move ($/W)", -0.02, 0.02, 0.005, 0.002)
        fx_rate = st.slider("USD / INR", 80.0, 92.0, 84.8, 0.2)
        integration_pct = st.slider("Captive Cell Share (%)", 0, 100, 30, 10)

        # Deterministic math: 1 GW = 1,000,000,000 W; ₹1/W on 1 GW = ₹100 Cr
        rev_impact_cr = vol_gw * asp_delta * 100.0
        bought_share = 1.0 - (integration_pct / 100.0)
        cost_impact_cr = vol_gw * (cell_delta_usd * fx_rate) * 100.0 * bought_share
        net_ebitda_delta_cr = rev_impact_cr - cost_impact_cr

        st.markdown(
            f"<div class='metric-card'><div class='metric-label'>Net Annual EBITDA Impact</div>"
            f"<div class='metric-value'>₹{net_ebitda_delta_cr:+,.0f} Cr</div>"
            f"<div class='metric-sub'>Rev: ₹{rev_impact_cr:+,.0f} Cr · Bought-Cell Cost: ₹{-cost_impact_cr:+,.0f} Cr</div></div>",
            unsafe_allow_html=True,
        )

    st.markdown("### India & US Policy / Regulatory Radar")
    for ev in sorted(policy_events, key=lambda x: x.get("date", ""), reverse=True):
        cls = "tag-pos" if "POS" in ev.get("impact_direction", "") else "tag-neg"
        st.markdown(
            f"<div class='policy-card'>"
            f"<span class='{cls}'>{ev.get('impact_direction')}</span> · "
            f"<strong>{ev.get('title')}</strong> ({ev.get('region')} · {ev.get('date')})<br/>"
            f"<span style='color:#cbd5e1;font-size:0.88rem;'>{ev.get('summary')}</span><br/>"
            f"<span style='color:#94a3b8;font-size:0.78rem;'>Affected: {', '.join(ev.get('affected_layers', []))}</span>"
            f"</div>",
            unsafe_allow_html=True,
        )

# ── TAB 4: EARNINGS & CROSS-SECTOR CONCALL BRAIN ────────────────────────────
with tabs[3]:
    st.markdown("### Ingest New Concall / Reg 33 / Investor Presentation")
    st.caption("Indexes full text permanently into SQLite FTS5, updates `thesis_memory.json`, logs stance shifts, and cross-checks stored solar research paper claims.")
    with st.form("ingest_filing_form"):
        fc1, fc2, fc3 = st.columns(3)
        f_company = fc1.selectbox("Company", [c["id"] for c in companies])
        f_period = fc2.text_input("Period (e.g. Q3_FY27)", value="Q3_FY27")
        f_type = fc3.selectbox("Document Type", ["concall_transcript", "reg33_result", "investor_presentation", "annual_report"])
        f_pdf = st.file_uploader("Upload PDF", type=["pdf"], key="filing_pdf")
        submitted = st.form_submit_button("Ingest & Run Belief Revision")
        if submitted:
            if not f_pdf:
                st.warning("Please upload a PDF first.")
            else:
                with st.spinner("Indexing PDF & running Belief Revision..."):
                    res = ingest_company_filing(
                        pdf_bytes=f_pdf.read(),
                        filename=f_pdf.name,
                        company_id=f_company,
                        period=f_period.strip(),
                        doc_type=f_type,
                        api_key=active_key,
                        model=model_choice,
                    )
                st.success(f"Done! Doc `{res['doc_id']}` — {res['chunks_indexed']} chunks indexed.")
                if "old_stance" in res:
                    st.write(f"**Stance:** {res['old_stance']} → **{res['new_stance']}** | **Paper Claims Updated:** {res['paper_claims_updated']}")
                    st.json(res.get("result", {}))
                else:
                    st.info(res.get("note", "Saved."))

    st.markdown("### Stance Change Log (Living Thesis Audit Trail)")
    slog = thesis_memory.get("stance_change_log", [])
    if slog:
        st.dataframe(pd.DataFrame(slog), use_container_width=True, hide_index=True)
    else:
        st.info("No stance updates yet. Upload your first concall or Reg 33 PDF above to start building cumulative memory.")

    st.markdown("### Guidance vs. Actuals Ledger")
    gled = thesis_memory.get("guidance_ledger", [])
    if gled:
        st.dataframe(pd.DataFrame(gled), use_container_width=True, hide_index=True)
    else:
        st.caption("Guidance quotes extracted from concalls will accumulate here quarter by quarter.")

# ── TAB 5: COMPANY DEEP-DIVE & FORENSIC STRIP ───────────────────────────────
with tabs[4]:
    pick = st.selectbox("Select Company", [c["id"] for c in companies], format_func=lambda x: f"{x} — {comp_map[x]['name']}")
    info = comp_map[pick]
    st.markdown(f"### {info['name']} (`{info['exchange']}: {info['symbol']}`)")
    st.caption(f"Bucket: **{info['bucket']}** · Sub-layer: {info['sub_layer']} · Exposure: {info['key_exposure']}")

    col_d1, col_d2 = st.columns(2)
    with col_d1:
        st.markdown("#### Living AI Thesis Snapshot")
        t_view = thesis_memory.get("companies", {}).get(pick)
        if t_view:
            st.write(f"**Latest Period:** {t_view.get('latest_period')} · **Stance:** {t_view.get('stance')} ({t_view.get('conviction_0_to_10')}/10)")
            st.write(t_view.get("quarter_summary", ""))
            if t_view.get("cross_company_ripples"):
                st.write("**Cross-Company Ripples:**", "; ".join(t_view["cross_company_ripples"]))
        else:
            st.info(f"No filings ingested for {pick} yet. Upload a concall or Reg 33 PDF in Tab 4.")

    with col_d2:
        st.markdown("#### Forensic Red-Flag Strip")
        f_co = forensics.get("companies", {}).get(pick)
        if f_co:
            st.json(f_co)
        else:
            st.caption("No forensic data seeded yet — will populate automatically from Annual Reports (CFO/EBITDA, WC days, CWIP/Gross Block, RPT %, Pledge, Auditor/KMP exits).")

# ── TAB 6: RESEARCH LAB (PERMANENT SOLAR PAPER MEMORY) & MULTI-AGENT CIO ───
with tabs[5]:
    st.markdown("### 📚 Permanent Solar Research Paper Memory")
    st.caption("Upload solar-sector research papers (CRISIL, ICRA, IEA, BNEF, MNRE, brokerage notes). Every claim is stored permanently and recalled automatically when new filings or papers arrive.")

    with st.form("ingest_paper_form"):
        pc1, pc2, pc3 = st.columns(3)
        p_title = pc1.text_input("Paper Title", placeholder="e.g. India Solar Cell Outlook FY27")
        p_org = pc2.text_input("Source / Org", placeholder="e.g. ICRA / CRISIL / BNEF")
        p_date = pc3.text_input("Publication Date", placeholder="2026-12-15")
        p_pdf = st.file_uploader("Upload Solar Research Paper PDF", type=["pdf"], key="paper_pdf")
        p_submit = st.form_submit_button("Add to Permanent Solar Memory")
        if p_submit:
            if not p_pdf:
                st.warning("Upload a PDF paper first.")
            else:
                with st.spinner("Indexing paper & extracting verifiable claims..."):
                    pres = ingest_solar_paper(
                        pdf_bytes=p_pdf.read(),
                        filename=p_pdf.name,
                        title=p_title.strip() or p_pdf.name,
                        source_org=p_org.strip() or "Unknown",
                        pub_date=p_date.strip(),
                        api_key=active_key,
                        model=model_choice,
                    )
                st.success(f"Stored `{pres['doc_id']}` ({pres['chunks_indexed']} searchable chunks, {pres['claims_extracted']} claims extracted).")
                st.write(pres.get("summary", ""))

    st.markdown("#### Stored Solar Research Claims Ledger")
    if claims_list:
        df_cl = pd.DataFrame(claims_list)
        st_filter = st.multiselect("Filter Status", ["Open", "Confirmed", "Contradicted", "Outdated"], default=["Open", "Confirmed", "Contradicted", "Outdated"])
        df_cl = df_cl[df_cl["status"].isin(st_filter)]
        show_c = [c for c in ["claim_id", "source_org", "pub_date", "topic", "metric", "value_or_range", "target_year", "status", "claim_text"] if c in df_cl.columns]
        st.dataframe(df_cl[show_c], use_container_width=True, hide_index=True)
    else:
        st.info("No solar research papers uploaded yet. Once added, their claims stay here permanently and get checked against every future filing.")

    st.divider()
    st.markdown("### 🧠 Grounded Copilot & Multi-Agent IC Debate (Bull / Bear / CIO)")
    q_topic = st.text_input("Ask a question or set an IC debate topic", placeholder="e.g. Are Indian solar module makers facing an overcapacity margin glut in FY28E?")
    q_co = st.selectbox("Scope", ["ALL"] + [c["id"] for c in companies], key="ic_scope")

    b1, b2, b3 = st.columns(3)
    if b1.button("Ask Grounded Copilot", use_container_width=True):
        if q_topic.strip():
            with st.spinner("Searching memory & drafting cited answer..."):
                st.markdown(ask_copilot(q_topic, company_id=q_co, api_key=active_key, model=model_choice))
    if b2.button("Run Bull / Bear / CIO Debate", use_container_width=True):
        if q_topic.strip():
            with st.spinner("Running 3-agent Investment Committee debate..."):
                res = run_ic_debate(q_topic, company_id=q_co, api_key=active_key, model=model_choice)
            dc1, dc2 = st.columns(2)
            with dc1:
                st.markdown("#### 🐂 Bull / Growth Analyst")
                st.write(res["bull"])
            with dc2:
                st.markdown("#### 🐻 Bear / Forensic Analyst")
                st.write(res["bear"])
            st.markdown("#### ⚖️ CIO Synthesis & Decision")
            st.info(res["cio"])
    if b3.button("Search Raw Memory (No AI)", use_container_width=True):
        if q_topic.strip():
            hits = search_memory(q_topic, company_id=q_co, limit=6)
            if not hits:
                st.warning("No matching chunks found in local SQLite memory yet.")
            else:
                for h in hits:
                    st.markdown(f"**{h['title']}** (p.{h['page_num']}, `{h['doc_type']}`): {h['content'][:450]}…")
