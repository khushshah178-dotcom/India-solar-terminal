"""
solar_analytics_v192.py — Institutional Buy-Side Solar Analytics (0% AI Pure Python)

Panels:
  1. render_ev_gw_and_sensitivity_panel(): EV / Operational GW, EV / FY+2E Total GW,
     and ASP (₹/Wp) × EBITDA Margin (%) implied EBITDA/Wp matrix.
  2. render_conversion_spread_panel(): Spot Module - Cell spread from data/input_prices.csv
     compared against reported Gross Margin %.
  3. render_overcapacity_clock_upgrade(): Live stacked Operational + Under-Construction + Announced GW
     from data/capacity_gw.json + ALMM milestone markers from data/policy_events.json.
  4. render_pre_earnings_tearsheet(): 1-click Pre-Earnings Prep tearsheet combining open [GUIDE]
     promises, last quarter's [DEFLECT] questions, [DROPPED-SLIDE]/[REVISED] alerts, and recent policy changes.
"""
from __future__ import annotations

import csv
import json
import os
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

DATA_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")


def _load_json(filename: str, default: Any) -> Any:
    path = os.path.join(DATA_DIR, filename)
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _to_float(val: Any) -> float | None:
    if val is None or isinstance(val, bool):
        return None
    try:
        return float(str(val).replace(",", "").replace("₹", "").replace("$", "").strip())
    except (ValueError, TypeError):
        return None


def compute_module_cell_spreads() -> pd.DataFrame:
    """Pure-Python Module - Cell conversion spread from data/input_prices.csv."""
    path = os.path.join(DATA_DIR, "input_prices.csv")
    if not os.path.exists(path):
        return pd.DataFrame()
    rows = []
    with open(path, "r", encoding="utf-8") as f:
        for r in csv.DictReader(f):
            mod_g = _to_float(r.get("module_global_usd_w"))
            cell_g = _to_float(r.get("topcon_cell_usd_w"))
            dcr_inr = _to_float(r.get("india_dcr_module_inr_w"))
            fx = _to_float(r.get("usd_inr")) or 84.5
            spread_usd = round(mod_g - cell_g, 4) if (mod_g is not None and cell_g is not None) else None
            cell_inr = round(cell_g * fx, 2) if cell_g is not None else None
            dcr_spread_inr = round(dcr_inr - cell_inr, 2) if (dcr_inr is not None and cell_inr is not None) else None
            rows.append({
                "Month": r.get("month", ""),
                "Global Module ($/W)": mod_g,
                "TOPCon Cell ($/W)": cell_g,
                "Global Mod−Cell ($/W)": spread_usd,
                "India DCR Mod (₹/W)": dcr_inr,
                "Cell Est. (₹/W)": cell_inr,
                "India DCR Mod−Cell (₹/W)": dcr_spread_inr,
            })
    return pd.DataFrame(rows)


def compute_live_capacity_totals() -> dict[str, float]:
    """Sum Operational + Under-Construction + Announced Module & Cell GW from capacity_gw.json."""
    cap = _load_json("capacity_gw.json", {})
    items = cap if isinstance(cap, list) else cap.get("companies", cap.get("rows", []))
    totals = {
        "module_operational_gw": 0.0,
        "module_pipeline_gw": 0.0,
        "cell_operational_gw": 0.0,
        "cell_pipeline_gw": 0.0,
    }
    if not isinstance(items, list):
        return totals
    for row in items:
        if not isinstance(row, dict):
            continue
        totals["module_operational_gw"] += _to_float(row.get("module_gw_operational") or row.get("module_gw")) or 0.0
        totals["module_pipeline_gw"] += _to_float(row.get("module_gw_under_construction") or row.get("module_pipeline_gw")) or 0.0
        totals["cell_operational_gw"] += _to_float(row.get("cell_gw_operational") or row.get("cell_gw")) or 0.0
        totals["cell_pipeline_gw"] += _to_float(row.get("cell_gw_under_construction") or row.get("cell_pipeline_gw")) or 0.0
    return {k: round(v, 2) for k, v in totals.items()}


def build_asp_margin_matrix(
    asps: list[float] | None = None,
    margins_pct: list[float] | None = None,
) -> pd.DataFrame:
    """Return ASP (₹/Wp) × EBITDA Margin (%) -> EBITDA (₹/Wp) matrix."""
    asps = asps or [14.0, 16.0, 18.0, 20.0, 22.0, 24.0]
    margins_pct = margins_pct or [12.0, 15.0, 18.0, 20.0, 22.0, 25.0]
    data = {}
    for m in margins_pct:
        data[f"{m:.0f}% Margin"] = [round(a * (m / 100.0), 2) for a in asps]
    return pd.DataFrame(data, index=[f"₹{a:.0f}/Wp" for a in asps])


def render_ev_gw_and_sensitivity_panel(companies: list[dict[str, Any]]) -> None:
    """Tab 3 / Tab 7: EV/GW snapshot + ASP × EBITDA Margin implied EBITDA/Wp sensitivity grid."""
    st.markdown("#### Solar Valuation: EV / GW & ASP × Margin Sensitivity Grid")
    c1, c2, c3, c4 = st.columns(4)
    ev_cr = c1.number_input("Company EV (₹ Cr)", min_value=0.0, value=60000.0, step=1000.0, key="v192_ev_cr")
    op_gw = c2.number_input("Operational GW", min_value=0.1, value=12.0, step=0.5, key="v192_op_gw")
    fy2_gw = c3.number_input("FY+2E Total GW", min_value=0.1, value=25.0, step=0.5, key="v192_fy2_gw")
    util = c4.slider("Utilization %", 40, 100, 80, key="v192_util")

    m1, m2, m3 = st.columns(3)
    m1.metric("EV / Operational GW", f"₹{ev_cr / op_gw:,.0f} Cr/GW")
    m2.metric("EV / FY+2E Total GW", f"₹{ev_cr / fy2_gw:,.0f} Cr/GW")
    implied_ebitda_wp = round((ev_cr / 10.0) / (fy2_gw * 1000.0 * (util / 100.0)), 2) if fy2_gw > 0 else 0.0
    m3.metric("Implied EV/Wp (FY+2E Effective)", f"₹{implied_ebitda_wp:.2f}/Wp")

    st.caption("Implied **EBITDA / Wp (₹)** Matrix — ASP (₹/Wp) × EBITDA Margin (%). Pure-play manufacturers only (exclude IPPs/EPCs/diversified giants).")
    st.dataframe(build_asp_margin_matrix(), use_container_width=True)


def render_conversion_spread_panel() -> None:
    """Tab 3: Spot Module − Cell conversion spread from data/input_prices.csv."""
    st.markdown("#### Spot Conversion Spread: Module − Cell (`input_prices.csv`)")
    df = compute_module_cell_spreads()
    if df.empty:
        st.caption("Add rows to `data/input_prices.csv` to plot Module − Cell spreads.")
        return
    st.caption("Note: `Cell − Wafer` activates once a wafer price column is added to `input_prices.csv`.")
    st.dataframe(df, use_container_width=True, hide_index=True)

    fig = go.Figure()
    fig.add_trace(go.Scatter(x=df["Month"], y=df["Global Mod−Cell ($/W)"], mode="lines+markers", name="Global Mod−Cell ($/W)"))
    fig.update_layout(height=250, margin=dict(l=20, r=20, t=25, b=20), template="plotly_white", yaxis_title="$/W")
    st.plotly_chart(fig, use_container_width=True)


def render_overcapacity_clock_upgrade() -> None:
    """Tab 4: Live Operational + Pipeline GW stacked bar from capacity_gw.json + ALMM milestones."""
    totals = compute_live_capacity_totals()
    policies = _load_json("policy_events.json", [])
    p_list = policies if isinstance(policies, list) else policies.get("events", [])
    almm_milestones = [
        f"{p.get('date','?')} — {p.get('title', p.get('event',''))}"
        for p in p_list
        if isinstance(p, dict) and "ALMM" in str(p.get("title", "") + str(p.get("event", ""))).upper()
    ]

    st.markdown("#### Live Covered-Peer Supply Totals (`capacity_gw.json`)")
    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Module Operational", f"{totals['module_operational_gw']:.1f} GW")
    k2.metric("Module Pipeline", f"{totals['module_pipeline_gw']:.1f} GW")
    k3.metric("Cell Operational", f"{totals['cell_operational_gw']:.1f} GW")
    k4.metric("Cell Pipeline", f"{totals['cell_pipeline_gw']:.1f} GW")

    fig = go.Figure()
    fig.add_trace(go.Bar(name="Operational GW", x=["Modules", "Cells"], y=[totals["module_operational_gw"], totals["cell_operational_gw"]]))
    fig.add_trace(go.Bar(name="Under-Construction / Pipeline GW", x=["Modules", "Cells"], y=[totals["module_pipeline_gw"], totals["cell_pipeline_gw"]]))
    fig.update_layout(barmode="stack", height=240, margin=dict(l=20, r=20, t=25, b=20), template="plotly_white", yaxis_title="GW")
    st.plotly_chart(fig, use_container_width=True)
    if almm_milestones:
        st.caption("ALMM Policy Milestones: " + " · ".join(almm_milestones[:4]))


def render_pre_earnings_tearsheet(company_id: str) -> None:
    """Tab 5 / Tab 8: 1-Click Pre-Earnings Prep Tearsheet (0% AI)."""
    from memory_store import get_management_promises, get_concall_deep, get_ir_pres_deep

    st.markdown(f"#### 1-Click Pre-Earnings Prep Tearsheet — `{company_id}`")
    if st.button("📋 Generate Pre-Earnings Tearsheet", key=f"v192_pre_earn_{company_id}"):
        promises = get_management_promises(company_id)
        open_guides = [p for p in promises if str(p.get("status") or "").upper() in ("OPEN", "PENDING", "ON TRACK", "")]
        cc = get_concall_deep(company_id)
        deflects = []
        revised = []
        if cc:
            for c in cc[0].get("payload", {}).get("cards", []):
                tag = str(c.get("tag") or "").upper()
                if "DEFLECT" in tag:
                    deflects.append(c)
                if "REVISED" in tag:
                    revised.append(c)
        ir = get_ir_pres_deep(company_id)
        dropped_slides = ir[0].get("payload", {}).get("dropped_slides", []) if ir else []

        policies = _load_json("policy_events.json", [])
        p_list = policies if isinstance(policies, list) else policies.get("events", [])
        recent_pol = sorted([p for p in p_list if isinstance(p, dict) and p.get("date")], key=lambda x: str(x.get("date")), reverse=True)[:4]

        c1, c2, c3, c4 = st.columns(4)
        c1.metric("Open [GUIDE] Items", len(open_guides))
        c2.metric("Last-Q [DEFLECT] Qs", len(deflects))
        c3.metric("[REVISED] / [DROPPED]", f"{len(revised)} / {len(dropped_slides)}")
        c4.metric("Recent Policy Moves", len(recent_pol))

        if open_guides:
            with st.expander(f"Open Management Promises ({len(open_guides)})", expanded=True):
                st.dataframe(pd.DataFrame(open_guides[:12]), use_container_width=True, hide_index=True)
        if deflects:
            with st.expander(f"Unanswered [DEFLECT] Questions from Last Call ({len(deflects)})", expanded=True):
                st.dataframe(pd.DataFrame(deflects), use_container_width=True, hide_index=True)
        if dropped_slides:
            st.warning("Active `[DROPPED-SLIDE]` Alerts: " + ", ".join(dropped_slides))
        if recent_pol:
            st.markdown("**Recent Policy Events to Ask About on the Call:**")
            for rp in recent_pol:
                st.write(f"- **{rp.get('date')}** — {rp.get('title') or rp.get('event','')}")
