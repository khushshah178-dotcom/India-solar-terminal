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
    """Sum Operational + Under-Construction Module & Cell GW from capacity_gw.json (manufacturing schema)."""
    cap = _load_json("capacity_gw.json", {})
    items = cap.get("manufacturing", []) if isinstance(cap, dict) else (cap if isinstance(cap, list) else [])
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
        totals["module_operational_gw"] += _to_float(row.get("module_gw_live")) or 0.0
        totals["module_pipeline_gw"] += _to_float(row.get("module_gw_uc") or row.get("module_gw_uc_planned")) or 0.0
        totals["cell_operational_gw"] += _to_float(row.get("cell_gw_live")) or 0.0
        totals["cell_pipeline_gw"] += _to_float(row.get("cell_gw_uc") or row.get("cell_gw_uc_planned")) or 0.0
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
        data[f"{m:.0f}% Margin"] = [f"₹{a * (m / 100.0):.2f}" for a in asps]
    return pd.DataFrame(data, index=[f"₹{a:.0f}/Wp" for a in asps])


def render_ev_gw_and_sensitivity_panel(companies: list[dict[str, Any]]) -> None:
    """Tab 3 (Full-Width): EV/GW snapshot with live company preset + 2-dec ASP × EBITDA Margin grid."""
    st.markdown("#### Solar Valuation: EV / GW & ASP × Margin Sensitivity Grid")
    cap = _load_json("capacity_gw.json", {})
    mfg_rows = [r for r in (cap.get("manufacturing", []) if isinstance(cap, dict) else []) if (_to_float(r.get("module_gw_live")) or 0) > 0]
    preset_names = ["Custom"] + [f"{r.get('id','')} — {r.get('company_name','')}" for r in mfg_rows]
    sel_preset = st.selectbox("Auto-Fill GW From Covered Manufacturer", preset_names, key="v194_ev_preset")
    def_op, def_fy2 = 12.0, 25.0
    if sel_preset != "Custom":
        pid = sel_preset.split(" — ")[0].strip()
        row = next((r for r in mfg_rows if r.get("id") == pid), {})
        def_op = float(_to_float(row.get("module_gw_live")) or 12.0)
        _mod_uc = _to_float(row.get("module_gw_uc") or row.get("module_gw_uc_planned")) or 0.0
        def_fy2 = max(def_op, def_op + float(_mod_uc))
        _cell_live = float(_to_float(row.get("cell_gw_live")) or 0.0)
        _cell_uc = float(_to_float(row.get("cell_gw_uc") or row.get("cell_gw_uc_planned")) or 0.0)
        _captive_pct = _to_float(row.get("default_captive_cell_pct"))
    else:
        _cell_live, _cell_uc, _captive_pct = 0.0, 0.0, None

    # Pull live MCap from prices_daily.json as initial EV proxy when preset chosen
    def_ev = 60000.0
    if sel_preset != "Custom":
        _pd_json = _load_json("prices_daily.json", {})
        _stk = next((s for s in _pd_json.get("stocks", []) if s.get("id") == pid), {})
        _mc = _to_float(_stk.get("mcap_cr") or _stk.get("market_cap_cr"))
        if _mc and _mc > 0:
            def_ev = float(_mc)

    c1, c2, c3, c4 = st.columns(4)
    ev_cr = c1.number_input("Company EV (₹ Cr)", min_value=0.0, value=def_ev, step=1000.0, key=f"v195_ev_{sel_preset}")
    op_gw = c2.number_input("Operational Mod GW", min_value=0.1, value=def_op, step=0.5, key=f"v194_op_{sel_preset}")
    fy2_gw = c3.number_input("FY+2E Total Mod GW", min_value=0.1, value=def_fy2, step=0.5, key=f"v194_fy2_{sel_preset}")
    util = c4.slider("Utilization %", 40, 100, 80, key="v192_util")

    if sel_preset != "Custom":
        _cap_note = f"Cell Live: **{_cell_live:.1f} GW** · Cell Planned/UC: **{_cell_uc:.1f} GW**"
        if _captive_pct is not None:
            _cap_note += f" · Captive Cell: **{_captive_pct:.0f}%**"
        st.caption(f"Integrated context ({pid}) — {_cap_note}. Pure module-GW EV/GW overstates integrated cell+module peers.")

    m1, m2, m3 = st.columns(3)
    m1.metric("EV / Operational GW", f"₹{ev_cr / op_gw:,.0f} Cr/GW")
    m2.metric("EV / FY+2E Total GW", f"₹{ev_cr / fy2_gw:,.0f} Cr/GW")
    # Exact unit conversion: ₹1 Cr = 10^7 ₹; 1 GW = 10^9 W -> (ev_cr * 10^7) / (fy2_gw * 10^9 * util/100) = ev_cr / (fy2_gw * util)
    implied_ev_wp = round(ev_cr / (fy2_gw * util), 2) if (fy2_gw > 0 and util > 0) else 0.0
    m3.metric("Implied EV/Wp (FY+2E Effective)", f"₹{implied_ev_wp:.2f}/Wp")

    st.caption("Implied **EBITDA / Wp (₹)** Matrix — ASP (₹/Wp) × EBITDA Margin (%). Pure-play manufacturers only (exclude IPPs/EPCs/diversified giants).")
    st.dataframe(build_asp_margin_matrix(), use_container_width=True)


def render_conversion_spread_panel() -> None:
    """Tab 3: Spot Module − Cell conversion spread from data/input_prices.csv."""
    st.markdown("#### Spot Conversion Spread: Module − Cell (`input_prices.csv`)")
    st.warning("⚠ Starter placeholder data — hand-entered seed prices (not live market quotes). Last verified: Dec 2026.")
    df = compute_module_cell_spreads()
    if df.empty:
        st.caption("Add rows to `data/input_prices.csv` to plot Module − Cell spreads.")
        return
    st.caption("Note: `Cell − Wafer` activates once a wafer price column is added to `input_prices.csv`.")
    if "Month" in df.columns:
        df = df.sort_values("Month", ascending=False).reset_index(drop=True)
    st.dataframe(df, use_container_width=True, hide_index=True)

    df_plot = df.sort_values("Month", ascending=True) if "Month" in df.columns else df
    fig = go.Figure()
    if "Global Mod−Cell ($/W)" in df_plot.columns:
        fig.add_trace(go.Scatter(x=df_plot["Month"], y=df_plot["Global Mod−Cell ($/W)"], mode="lines+markers", name="Global Mod−Cell ($/W)", line=dict(color="#0f172a", width=2)))
    if "India DCR Mod−Cell (₹/W)" in df_plot.columns:
        fig.add_trace(go.Scatter(x=df_plot["Month"], y=df_plot["India DCR Mod−Cell (₹/W)"], mode="lines+markers", name="India DCR Mod−Cell (₹/W)", yaxis="y2", line=dict(color="#0284c7", width=2, dash="dot")))
    fig.update_layout(
        title="Spot Module − Cell Conversion Spread (Global vs. India DCR)",
        height=275,
        margin=dict(l=25, r=35, t=40, b=25),
        template="plotly_white",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        yaxis=dict(title="Global ($/W)"),
        yaxis2=dict(title="India DCR (₹/W)", overlaying="y", side="right", showgrid=False),
    )
    if "Month" in df_plot.columns and len(df_plot) > 0:
        fig.update_xaxes(type="category")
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


# ==============================================================================
# v1.9.4 SHARED HELPERS: Plotly Theme, Promise Range Checker, HTML Tearsheet
# ==============================================================================
def style_plotly_fig(fig: go.Figure, height: int = 280, y_title: str = "") -> go.Figure:
    """Apply consistent Institutional Light Plotly styling across charts."""
    fig.update_layout(
        height=height,
        template="plotly_white",
        font=dict(family="Inter, -apple-system, sans-serif", size=12, color="#334155"),
        hovermode="x unified",
        margin=dict(l=20, r=20, t=28, b=24),
        paper_bgcolor="#ffffff",
        plot_bgcolor="#ffffff",
        yaxis=dict(title=y_title, gridcolor="#e2e8f0", zerolinecolor="#cbd5e1"),
        xaxis=dict(showgrid=False, linecolor="#cbd5e1"),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    return fig


def reconcile_promise_status_deterministic(target_text: str, actual_val: float | int | str | None, fallback_status: str = "PENDING") -> str:
    """
    Pure-Python promise range checker:
      - Actual inside guided range [low, high] -> DELIVERED
      - Actual above upper bound (> high) -> BEAT
      - Never falsely tag DELIVERED/BEAT promises as DELAYED!
    """
    import re
    if actual_val is None or str(actual_val).strip() == "":
        return fallback_status
    try:
        act = float(str(actual_val).replace(",", "").replace("₹", "").replace("%", "").strip())
    except (ValueError, TypeError):
        return fallback_status

    nums = [float(x.replace(",", "")) for x in re.findall(r"\d+(?:,\d+)*(?:\.\d+)?", str(target_text or ""))]
    if len(nums) >= 2:
        low, high = min(nums[0], nums[1]), max(nums[0], nums[1])
        if act > high:
            return "BEAT"
        if act >= low:
            return "DELIVERED"
        if act < low:
            return "MISSED"
    elif len(nums) == 1:
        tgt = nums[0]
        if act >= tgt * 1.02:
            return "BEAT"
        if act >= tgt * 0.98:
            return "DELIVERED"
    return fallback_status


def build_company_tearsheet_html(
    company_id: str,
    company_name: str,
    latest_fin: dict[str, Any] | None = None,
    promises: list[dict[str, Any]] | None = None,
    concall_cards: list[dict[str, Any]] | None = None,
) -> str:
    """Generate a clean, printable 1-page HTML Company Tearsheet for IC meetings."""
    lf = latest_fin or {}
    proms = (promises or [])[:8]
    cards = (concall_cards or [])[:6]
    prom_rows = "".join(
        f"<tr><td>{p.get('quarter','')}</td><td>{p.get('category','')}</td><td>{p.get('target_value','')}</td><td>{p.get('actual_value','—')}</td><td><b>{p.get('status','')}</b></td></tr>"
        for p in proms
    ) or "<tr><td colspan='5'>No promises logged yet.</td></tr>"
    card_items = "".join(
        f"<li><b>{c.get('topic','')}</b> ({c.get('tag','')}) — {c.get('summary','')}</li>"
        for c in cards
    ) or "<li>No v1.9.4 concall deep cards logged yet.</li>"

    return f"""<!DOCTYPE html>
<html><head><meta charset="utf-8"><title>{company_id} — Tearsheet</title>
<style>
  body {{ font-family: Inter, -apple-system, sans-serif; color: #0f172a; max-width: 900px; margin: 24px auto; padding: 0 20px; line-height: 1.45; }}
  .hdr {{ border-left: 4px solid #0f172a; padding: 8px 14px; background: #f8fafc; margin-bottom: 18px; }}
  h1 {{ margin: 0; font-size: 22px; }} .sub {{ color: #64748b; font-size: 12px; margin-top: 3px; }}
  .grid {{ display: grid; grid-template-columns: repeat(4, 1fr); gap: 10px; margin-bottom: 18px; }}
  .kpi {{ border: 1px solid #e2e8f0; border-radius: 8px; padding: 10px 12px; background: #fff; }}
  .k-lbl {{ font-size: 10px; color: #64748b; text-transform: uppercase; font-weight: 700; }}
  .k-val {{ font-size: 18px; font-weight: 700; margin-top: 2px; }}
  table {{ width: 100%; border-collapse: collapse; font-size: 12px; margin-bottom: 16px; }}
  th, td {{ border: 1px solid #e2e8f0; padding: 6px 8px; text-align: left; }}
  th {{ background: #f1f5f9; font-weight: 700; }}
  h2 {{ font-size: 14px; border-bottom: 1px solid #e2e8f0; padding-bottom: 4px; margin-top: 18px; }}
</style></head><body>
<div class="hdr"><h1>{company_id} — {company_name}</h1><div class="sub">India Solar Intelligence Terminal · 1-Page IC Tearsheet · Source Hierarchy: AR &gt; Reg 33 &gt; IR Pres &gt; Concall</div></div>
<div class="grid">
  <div class="kpi"><div class="k-lbl">Latest Period</div><div class="k-val">{lf.get('period','—')}</div></div>
  <div class="kpi"><div class="k-lbl">Revenue (₹ Cr)</div><div class="k-val">{lf.get('revenue_cr','—')}</div></div>
  <div class="kpi"><div class="k-lbl">Core EBITDA %</div><div class="k-val">{lf.get('ebitda_margin_pct','—')}</div></div>
  <div class="kpi"><div class="k-lbl">PAT (₹ Cr)</div><div class="k-val">{lf.get('pat_cr','—')}</div></div>
</div>
<h2>Management Promises &amp; Execution Ledger</h2>
<table><thead><tr><th>Quarter</th><th>Category</th><th>Target</th><th>Actual</th><th>Status</th></tr></thead><tbody>{prom_rows}</tbody></table>
<h2>Latest Concall Takeaways (15-Topic Rubric)</h2>
<ul>{card_items}</ul>
</body></html>"""


def render_company_tearsheet_download(company_id: str, company_name: str) -> None:
    """1-click downloadable printable HTML tearsheet button for Tab 7 Company Deep-Dive."""
    from memory_store import get_financials_extracted, get_management_promises, get_concall_deep

    fins = get_financials_extracted(company_id=company_id)
    valid_fins = [r for r in fins if r.get("revenue_cr") is not None]
    latest = valid_fins[0] if valid_fins else (fins[0] if fins else {})
    proms = get_management_promises(company_id)
    cc = get_concall_deep(company_id)
    cards = cc[0].get("payload", {}).get("cards", []) if cc else []
    html = build_company_tearsheet_html(company_id, company_name, latest, proms, cards)
    st.download_button(
        label=f"📄 Download {company_id} 1-Page IC Tearsheet (HTML)",
        data=html.encode("utf-8"),
        file_name=f"{company_id}_IC_Tearsheet.html",
        mime="text/html",
        key=f"v194_dl_ts_{company_id}",
    )


# --- v1.9.5 SHARED HYGIENE HELPERS ---
import re as _re

def normalize_period_label(raw: str | None) -> str:
    """Normalize 'Q2FY27' / 'q2 fy 27' -> 'Q2 FY27' and 'FY2026' -> 'FY26'."""
    s = str(raw or "").strip()
    if not s:
        return s
    m = _re.match(r"^(Q[1-4]|H[12]|FY)\s*[-]?\s*(?:FY\s*)?(\d{2,4})$", s, _re.I)
    if m:
        p, yr = m.group(1).upper(), m.group(2)[-2:]
        return f"{p} FY{yr}" if p != "FY" else f"FY{yr}"
    m2 = _re.match(r"^(Q[1-4]|H[12])\s*FY\s*(\d{2,4})$", s, _re.I)
    if m2:
        return f"{m2.group(1).upper()} FY{m2.group(2)[-2:]}"
    return s


def normalize_inr_millions_text(text: str | None) -> str:
    """Convert inline '₹26,318.52 million' / 'INR 15,096.89 mn' mentions to '₹2,631.9 Cr'."""
    s = str(text or "")
    if not s:
        return s
    s = _re.sub(r"\bINR\s*", "₹", s)
    def _conv(m):
        num_str = m.group(1).replace(",", "")
        try:
            val_cr = float(num_str) / 10.0
            return f"₹{val_cr:,.1f} Cr"
        except Exception:
            return m.group(0)
    s = _re.sub(r"₹\s*([0-9][0-9,]*(?:\.\d+)?)\s*(?:million|millions|mn)\b", _conv, s, flags=_re.I)
    return s


_BOILERPLATE_PATTERNS = [
    r"regulation\s*47\s*of\s*sebi",
    r"newspaper\s*(?:advertisement|publication|clipping)",
    r"regulation\s*31a",
    r"reclassification\s*of\s*promoter",
    r"holds?\s*under\s*10%\s*voting\s*rights",
    r"associated\s*since\s*(?:nov|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|dec)",
    r"audit\s*committee\s*(?:has\s*)?reviewed",
    r"intimation\s*of\s*board\s*meeting",
]

def is_non_earnings_boilerplate(text: str | None) -> bool:
    """Return True if text matches LODR compliance ads, reclassification, or KMP bios."""
    s = str(text or "").lower()
    if not s:
        return False
    return any(_re.search(pat, s) for pat in _BOILERPLATE_PATTERNS)


def canonical_topic_label(cat: str | None) -> str:
    """Strip leading numbering/whitespace so '8. Capex & Funding' == 'Capex & Funding'."""
    s = str(cat or "").strip()
    s = _re.sub(r"^\d+\.\s*", "", s)
    return _re.sub(r"\s+", " ", s).strip()


def normalize_direction(raw: str | None) -> str:
    """v1.9.6.1: Normalize any verbose direction string to plain UP / FLAT / DOWN / —.
    Checks leading prefix FIRST so 'FLAT (MIXED... VOLUME UP...)' stays FLAT."""
    s = str(raw or "").strip().upper()
    if not s or s in ("—", "-", "NONE", "NR", "NA", "N/A", "NULL"):
        return "—"
    # Strip any leading emoji/symbol noise before checking prefix
    s_lead = _re.sub(r"^[^A-Z]+", "", s)
    if s_lead.startswith("FLAT") or s_lead.startswith("STABLE") or s_lead.startswith("NEUTRAL") or s_lead.startswith("INLINE") or s_lead.startswith("IN-LINE"):
        return "FLAT"
    if s_lead.startswith("DOWN") or s_lead.startswith("NEG") or s_lead.startswith("BEAR") or s_lead.startswith("WEAK"):
        return "DOWN"
    if s_lead.startswith("UP") or s_lead.startswith("POS") or s_lead.startswith("BULL") or s_lead.startswith("STRONG"):
        return "UP"
    # Fallback keyword scan (word-boundary safe)
    has_down = bool(_re.search(r"\b(DOWN|DECLIN\w*|DROP\w*|DIP\w*|FALL\w*|COMPRESS\w*|LOWER|CUT\w*|MISS\w*|PRESSURE|WEAK\w*)\b", s))
    has_up = bool(_re.search(r"\b(UP|POSITIVE|BULL\w*|IMPROV\w*|EXPAND\w*|GROW\w*|INCREASE\w*|HIGHER|BEAT\w*|RAISE\w*)\b", s))
    if has_up and not has_down:
        return "UP"
    if has_down and not has_up:
        return "DOWN"
    return "FLAT"


def format_direction_pill(raw: str | None) -> str:
    """Compress verbose direction strings into crisp plain UP / FLAT / DOWN pills."""
    d = normalize_direction(raw)
    if d == "UP":
        return "🟢 UP"
    if d == "DOWN":
        return "🔴 DOWN"
    if d == "FLAT":
        return "🟡 FLAT"
    return "—"


CANONICAL_PROMISE_CATEGORIES = (
    "Capacity",
    "Margin",
    "Revenue",
    "Order Book",
    "Debt / Capex",
    "Policy / Export",
    "Product / Tech",
    "Governance",
    "M&A",
    "Other",
)


def canonical_promise_category(raw: str | None) -> str:
    """v1.9.6.1: Lock free-text promise categories into clean canonical enums (incl. Governance & M&A)."""
    s = str(raw or "").strip().lower()
    if not s:
        return "Other"
    if any(k in s for k in ("ceo", "cfo", "kmp", "board", "director", "resign", "governance", "audit", "promoter", "management change")):
        return "Governance"
    if any(k in s for k in ("m&a", "acquir", "acquisition", "merger", "buyout", "joint venture", "jv ", "stake", "divest")):
        return "M&A"
    if any(k in s for k in ("margin", "ebitda", "pat", "profit", "gross")):
        return "Margin"
    if any(k in s for k in ("capacity", "gw", "mw", "cell", "module", "wafer", "ingot", "cod", "commission")):
        return "Capacity"
    if any(k in s for k in ("revenue", "sales", "top line", "topline", "growth", "turnover")):
        return "Revenue"
    if any(k in s for k in ("order", "backlog", "pipeline", "bid")):
        return "Order Book"
    if any(k in s for k in ("debt", "capex", "leverage", "cash", "working capital")):
        return "Debt / Capex"
    if any(k in s for k in ("export", "us ", "45x", "almm", "policy", "pli", "tariff")):
        return "Policy / Export"
    if any(k in s for k in ("topcon", "hjt", "bess", "tech", "efficiency", "product", "glass")):
        return "Product / Tech"
    return "Other"


def is_uninformative_guidance(text: str | None) -> bool:
    """v1.9.6.1: Filter out placeholder 'Not explicitly guided' rows from Guidance Ledger."""
    s = str(text or "").strip().lower()
    if not s or s in ("—", "-", "n/a", "na", "none", "null", "nr", "nil"):
        return True
    bad_phrases = (
        "not explicitly guided",
        "no explicit guidance",
        "not guided",
        "not disclosed",
        "no specific guidance",
        "not quantified",
        "not provided in",
        "no quantitative guidance",
    )
    return any(p in s for p in bad_phrases)


def _current_indian_fy_q() -> tuple[int, int]:
    """Return (fy_yy, q_num) for today's date in Indian FY convention."""
    from datetime import date
    today = date.today()
    if today.month >= 4:
        fy = (today.year + 1) % 100
        q = 1 if today.month <= 6 else (2 if today.month <= 9 else 3)
    else:
        fy = today.year % 100
        q = 4
    return fy, q


def flag_overdue_promise(
    status: str | None,
    deadline_text: str | None,
    as_of_fy: int | None = None,
    as_of_q: int | None = None,
) -> str:
    """v1.9.6.1: Flag past-deadline OPEN/PENDING promises as OVERDUE / VERIFY.
    Supports Q# FY##, FY## (with proper raw \\b word boundaries), and calendar dates ('May 16, 2026', 'June 2026', '2026-05-16')."""
    from datetime import date
    st = str(status or "OPEN").strip().upper()
    if st not in ("OPEN", "PENDING", "IN_PROGRESS", "ON_TRACK", "DELAYED"):
        return st

    dl = str(deadline_text or "").strip().upper()
    if not dl:
        return st

    cur_fy, cur_q = _current_indian_fy_q()
    if as_of_fy is None:
        as_of_fy = cur_fy
    if as_of_q is None:
        as_of_q = cur_q

    # 1. Quarterly Indian FY deadline (e.g. 'Q1 FY26')
    m = _re.search(r"Q([1-4])\s*FY\s*2?(\d{2})", dl)
    if m:
        dq, dfy = int(m.group(1)), int(m.group(2))
        if (dfy, dq) < (as_of_fy, as_of_q):
            return "OVERDUE / VERIFY"
        return st

    # 2. Full FY deadline (e.g. 'FY26', 'FY 2026') — raw word boundaries
    m_fy = _re.search(r"\bFY\s*2?(\d{2})\b", dl)
    if m_fy and int(m_fy.group(1)) < as_of_fy:
        return "OVERDUE / VERIFY"

    # 3. Calendar date deadlines (e.g. 'May 16, 2026', 'June 2026', '2026-05-16')
    today = date.today()
    _months = {
        "JAN": 1, "JANUARY": 1, "FEB": 2, "FEBRUARY": 2, "MAR": 3, "MARCH": 3,
        "APR": 4, "APRIL": 4, "MAY": 5, "JUN": 6, "JUNE": 6,
        "JUL": 7, "JULY": 7, "AUG": 8, "AUGUST": 8, "SEP": 9, "SEPT": 9, "SEPTEMBER": 9,
        "OCT": 10, "OCTOBER": 10, "NOV": 11, "NOVEMBER": 11, "DEC": 12, "DECEMBER": 12,
    }
    m_iso = _re.search(r"\b(20\d{2})-(\d{2})-(\d{2})\b", dl)
    if m_iso:
        try:
            d_obj = date(int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3)))
            if d_obj < today:
                return "OVERDUE / VERIFY"
        except ValueError:
            pass
    m_mdy = _re.search(r"\b(JAN(?:UARY)?|FEB(?:RUARY)?|MAR(?:CH)?|APR(?:IL)?|MAY|JUN(?:E)?|JUL(?:Y)?|AUG(?:UST)?|SEP(?:T|TEMBER)?|OCT(?:OBER)?|NOV(?:EMBER)?|DEC(?:EMBER)?)\s+(\d{1,2})?,?\s*(20\d{2})\b", dl)
    if m_mdy:
        mo = _months.get(m_mdy.group(1), 0)
        dy = int(m_mdy.group(2)) if m_mdy.group(2) else 28
        yr = int(m_mdy.group(3))
        if mo:
            try:
                dy = min(dy, 28) if mo == 2 else min(dy, 30 if mo in (4, 6, 9, 11) else 31)
                if date(yr, mo, dy) < today:
                    return "OVERDUE / VERIFY"
            except ValueError:
                pass
    return st


def get_data_completeness_badges(company_id: str) -> dict[str, bool]:
    """Return AR / Reg 33 / IR Pres / Concall presence flags for a company."""
    res = {"AR": False, "Reg 33": False, "IR Pres": False, "Concall": False}
    try:
        from memory_store import list_documents
        docs = [d for d in list_documents() if str(d.get("company_id") or "").upper() == str(company_id).upper()] if company_id else []
        for d in docs:
            dt = str(d.get("doc_type") or "").lower()
            if "annual" in dt or dt == "ar":
                res["AR"] = True
            elif "reg33" in dt or "result" in dt:
                res["Reg 33"] = True
            elif "presentation" in dt or "ir_pres" in dt:
                res["IR Pres"] = True
            elif "concall" in dt or "transcript" in dt:
                res["Concall"] = True
    except Exception:
        pass
    return res
