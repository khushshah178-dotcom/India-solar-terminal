"""
Modular v1.9 UI panels for India Solar Intelligence Terminal:
- Tab 3: Management-Quoted Price Benchmarks (Min / Median / Max / Spread)
- Tab 4: Major Moves takeaway strip (0% AI) + Voice Input helper
- Tab 5: Coverage Snapshot + QoQ Charts
- Tab 6: Dedicated Financials & 4-Pass Annual Report Deep View (5 Sub-Views + Tie-Outs + Excel/CSV Export)
- Tab 9: Current->Proposed live lookup + Add as Benchmark + Revert/Edit + View & Remove Saved Data Manager
"""
from __future__ import annotations

import json
import os
import statistics
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from ar_deep_extractor import run_ar_4pass_extraction
from ar_formulas import (
    build_ar_excel_bytes,
    build_ar_scorecard,
    compute_year_ratios,
    run_tie_outs_and_traps,
    to_float,
)
from memory_store import (
    delete_document_and_claims,
    get_ar_deep,
    get_coverage_matrix,
    get_financials_extracted,
    list_ar_deep,
    list_documents,
)

IST = timezone(timedelta(hours=5, minutes=30))
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(BASE_DIR, "data")
BENCH_FILE = os.path.join(DATA_DIR, "price_benchmarks.json")
INPUT_PRICES_FILE = os.path.join(DATA_DIR, "input_prices.csv")
CAP_FILE = os.path.join(DATA_DIR, "capacity_gw.json")
CHANGELOG_FILE = os.path.join(DATA_DIR, "changelog.json")


def _load_json(path: str, default: Any) -> Any:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def _save_json(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)


def transcribe_voice_if_provided(api_key: str, model_name: str, key: str, label: str = "🎙️ Speak question") -> str:
    """Renders native st.audio_input and transcribes audio via Gemini (₹0 extra cost)."""
    if not hasattr(st, "audio_input"):
        return ""
    audio = st.audio_input(label, key=key)
    if not audio:
        return ""
    sig = f"{key}_last_len"
    raw = audio.getvalue()
    if not raw or st.session_state.get(sig) == len(raw):
        return st.session_state.get(f"{key}_txt", "")
    if not api_key:
        st.caption("Add Gemini API Key in sidebar to transcribe voice.")
        return ""
    try:
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=api_key)
        resp = client.models.generate_content(
            model=model_name,
            contents=[
                types.Part.from_bytes(data=raw, mime_type="audio/wav"),
                "Transcribe this spoken equity research question verbatim as plain text. No preamble.",
            ],
        )
        txt = (getattr(resp, "text", "") or "").strip()
        st.session_state[sig] = len(raw)
        st.session_state[f"{key}_txt"] = txt
        if txt:
            st.caption(f"🎙️ Heard: *{txt}*")
        return txt
    except Exception as exc:
        st.caption(f"Voice transcription error: {exc}")
        return ""


def render_price_benchmarks_panel() -> None:
    """Tab 3: Peer-Quoted Price Benchmarks with Min / Median / Max / Spread (0% AI)."""
    bdata = _load_json(BENCH_FILE, {"benchmarks": []})
    rows = bdata.get("benchmarks", []) if isinstance(bdata, dict) else []
    st.markdown("### Management-Quoted Price Benchmarks (From Tab 9 Approvals)")
    if not rows:
        st.info("No quoted benchmarks appended yet. In **Tab 9 (Data Inbox)**, click **`➕ Add as Benchmark`** on any `PRICE_DISCLOSURE` card to compare management quotes side by side here.")
        return
    df = pd.DataFrame(rows)
    st.dataframe(df[["company", "metric", "quoted_value", "midpoint_num", "unit", "source", "added_at"]].rename(
        columns={
            "company": "Company", "metric": "Metric / Segment", "quoted_value": "Original Quote",
            "midpoint_num": "Midpoint", "unit": "Unit", "source": "Source Citation", "added_at": "Added",
        }
    ), use_container_width=True, hide_index=True)

    # Spread summary per metric (pure Python)
    summary_rows = []
    for metric, grp in df.groupby("metric"):
        nums = [float(x) for x in grp["midpoint_num"].dropna().tolist() if isinstance(x, (int, float))]
        if nums:
            summary_rows.append({
                "Metric": metric,
                "Quotes": len(grp),
                "Min": round(min(nums), 3),
                "Median": round(statistics.median(nums), 3),
                "Max": round(max(nums), 3),
                "Spread": round(max(nums) - min(nums), 3),
            })
    if summary_rows:
        st.caption("Dispersion Summary (0% AI — Pure Python)")
        st.dataframe(pd.DataFrame(summary_rows), use_container_width=True, hide_index=True)


def append_price_benchmark(prop: dict[str, Any]) -> bool:
    """Appends a PRICE_DISCLOSURE proposal into data/price_benchmarks.json without overwriting Tab 3."""
    import re
    bdata = _load_json(BENCH_FILE, {"benchmarks": []})
    if not isinstance(bdata, dict) or not isinstance(bdata.get("benchmarks"), list):
        bdata = {"benchmarks": []}
    val_str = str(prop.get("proposed_value") or "").strip()
    nums = [float(x) for x in re.findall(r"\d+(?:\.\d+)?", val_str)]
    midpoint = round(sum(nums[:2]) / min(len(nums), 2), 4) if nums else None
    unit = "¢/W" if "cent" in val_str.lower() or "¢" in val_str else ("$/W" if "$/" in val_str or "$" in val_str else ("₹/W" if "₹" in val_str or "inr" in val_str.lower() else ""))
    entry = {
        "id": f"bm_{uuid.uuid4().hex[:8]}",
        "company": str(prop.get("entity_id") or ""),
        "metric": str(prop.get("field") or ""),
        "quoted_value": val_str,
        "midpoint_num": midpoint,
        "unit": unit,
        "source": str(prop.get("citation") or ""),
        "added_at": datetime.now(IST).strftime("%Y-%m-%d %H:%M IST"),
    }
    bdata["benchmarks"].append(entry)
    _save_json(BENCH_FILE, bdata)
    return True


def lookup_live_current_value(prop: dict[str, Any]) -> str:
    """Replaces placeholder 'Verify vs Tab 3' with real live value from input_prices.csv or capacity_gw.json."""
    cur = str(prop.get("current_value") or "").strip()
    if cur and "verify vs tab" not in cur.lower() and cur.lower() not in ("not tracked", "none", "n/a"):
        return cur
    field_l = str(prop.get("field") or "").lower()
    if prop.get("item_type") == "PRICE_DISCLOSURE" and os.path.exists(INPUT_PRICES_FILE):
        try:
            pdf = pd.read_csv(INPUT_PRICES_FILE)
            if not pdf.empty:
                last = pdf.iloc[-1]
                dt_lbl = str(last.get("date") or last.iloc[0])
                if "cell" in field_l and "cell" in " ".join(pdf.columns).lower():
                    for col in pdf.columns:
                        if "cell" in col.lower():
                            return f"{last[col]} (Tab 3: {col}, {dt_lbl})"
                if "module" in field_l:
                    for col in pdf.columns:
                        if "dcr" in field_l and "dcr" in col.lower():
                            return f"{last[col]} (Tab 3: {col}, {dt_lbl})"
                        if "export" in field_l and ("us" in col.lower() or "exp" in col.lower()):
                            return f"{last[col]} (Tab 3: {col}, {dt_lbl})"
                    for col in pdf.columns:
                        if "mod" in col.lower():
                            return f"{last[col]} (Tab 3: {col}, {dt_lbl})"
        except Exception:
            pass
        return "Not yet tracked (new benchmark)"
    if prop.get("item_type") == "CAPACITY_UPDATE":
        cap = _load_json(CAP_FILE, {"manufacturing": [], "ipp": []})
        eid = str(prop.get("entity_id") or "")
        fld = str(prop.get("field") or "")
        for grp in ("manufacturing", "ipp"):
            for r in cap.get(grp, []):
                if r.get("id") == eid and fld in r:
                    return f"{r.get(fld)} (live Tab 1)"
    return cur or "Not yet tracked"


def render_major_moves_strip(sum_rows: list[dict[str, Any]]) -> None:
    """Renders crisp Python-computed Major Up / Down Moves (0% AI) excluding Pre-Move noise."""
    clean = []
    for r in sum_rows:
        if "Pre-Move" in str(r.get("Anomaly", "")):
            continue
        d0 = to_float(r.get("Event Day %"))
        w1 = to_float(r.get("1W %"))
        score = d0 if d0 is not None else 0.0
        if (d0 is not None and abs(d0) >= 2.0) or (w1 is not None and abs(w1) >= 4.0):
            clean.append((score, r, d0, w1))
    if not clean:
        return
    ups = sorted([x for x in clean if (x[2] or 0) > 0 or (x[3] or 0) >= 5.0], key=lambda x: -(x[3] if x[3] is not None else x[0]))[:3]
    dns = sorted([x for x in clean if (x[2] or 0) < 0 or (x[3] or 0) <= -5.0], key=lambda x: (x[3] if x[3] is not None else x[0]))[:3]
    if not ups and not dns:
        return
    lines = ["<div class='dark-card' style='padding:12px 16px; margin:8px 0;'><b>Major Confirmed Policy Moves (0% AI — excl. Pre-Move noise)</b><ul style='margin:6px 0 0 18px; font-size:13px;'>"]
    for _, r, d0, w1 in ups:
        lines.append(f"<li><span class='pos'>▲</span> <b>{r['Scheme']}</b> — {r['Milestone']} ({r['Date']}): Day 0 <b>{r.get('Event Day %','—')}</b> · 1W <b>{r.get('1W %','—')}</b></li>")
    for _, r, d0, w1 in dns:
        lines.append(f"<li><span class='neg'>▼</span> <b>{r['Scheme']}</b> — {r['Milestone']} ({r['Date']}): Day 0 <b>{r.get('Event Day %','—')}</b> · 1W <b>{r.get('1W %','—')}</b></li>")
    lines.append("</ul></div>")
    st.markdown("".join(lines), unsafe_allow_html=True)


def render_coverage_snapshot(companies: list[dict[str, Any]], key_prefix: str = "cov") -> None:
    """Compact Saved vs. Missing Coverage Matrix (shown in Tab 5 & Tab 9)."""
    rows = get_coverage_matrix(companies)
    if not rows:
        st.caption("No documents ingested yet in `solar_memory.db`.")
        return
    n_retry = sum(1 for r in rows if "OK" not in str(r.get("Needs Retry", "")))
    st.markdown(
        f"<div class='kpi-strip'>"
        f"<div class='kpi-chip'>Companies Saved <b>{len(rows)} / {len(companies)}</b></div>"
        f"<div class='kpi-chip'>Needs Retry / Flagged <b>{n_retry}</b></div>"
        f"</div>",
        unsafe_allow_html=True,
    )
    with st.expander(f"📋 Coverage Snapshot — What's Already Saved vs. Needs Retry ({len(rows)} companies)", expanded=False):
        _pcs_df = pd.DataFrame(rows)
    _keep_cols = [col for col in _pcs_df.columns if col in ("Company", "Period") or any(str(val) not in ("—", "", "None", "nan") for val in _pcs_df[col].tolist())]
    _pcs_df = _pcs_df[_keep_cols]
    st.dataframe(_pcs_df, use_container_width=True, hide_index=True)
    st.download_button("⬇ Export Peer Comps (.csv)", _pcs_df.to_csv(index=False).encode("utf-8"), file_name="auto_peer_comps.csv", mime="text/csv", key="pcs_csv_dl")


def render_qoq_financial_charts(fins: list[dict[str, Any]], company_id: str) -> None:
    """v1.9.4: Chronological QoQ charts, dedup (period, basis), zero-nan KPIs, EMPTY/RETRY banner & FY-leak guard."""
    from period_utils import parse_period_rank
    from solar_analytics_v192 import style_plotly_fig

    if not fins:
        render_empty_state(f"No structured Reg 33 / Annual Report financials saved yet for <b>{company_id}</b>. Upload a filing above to populate charts.")
        return

    raw_df = pd.DataFrame(fins).copy()
    num_cols = [c for c in ["revenue_cr", "op_ebitda_cr", "pat_cr", "ebitda_margin_pct", "rm_pct_sales", "other_income_cr", "da_cr", "finance_cost_cr"] if c in raw_df.columns]
    for c in num_cols:
        raw_df[c] = pd.to_numeric(raw_df[c], errors="coerce")

    # Separate real populated rows vs empty all-null rows (NEVER mark empty rows PASS!)
    has_data = raw_df[["revenue_cr", "op_ebitda_cr", "pat_cr"]].notna().any(axis=1) if all(x in raw_df.columns for x in ["revenue_cr", "op_ebitda_cr", "pat_cr"]) else raw_df[num_cols].notna().any(axis=1)
    empty_df = raw_df[~has_data].copy()
    df = raw_df[has_data].copy()

    if df.empty:
        st.warning(f"All {len(empty_df)} saved period(s) for **{company_id}** are empty/unextracted (`EMPTY / RETRY`). Re-run via **Run Deep Extractor** below.")
        return

    if "doc_type" in df.columns:
        df["doc_type"] = df["doc_type"].astype(str).replace({"reg33_result": "Reg 33", "concall_transcript": "Concall", "annual_report": "Annual Report", "investor_presentation": "IR Pres"})
    if "identity_status" in df.columns:
        def _clean_status(row):
            st_val = str(row.get("identity_status") or "").upper()
            core_ok = all(pd.notna(row.get(k)) for k in ("revenue_cr", "op_ebitda_cr", "pat_cr") if k in row.index)
            if not core_ok and pd.notna(row.get("revenue_cr")):
                return "PARTIAL"
            return st_val or "—"
        df["identity_status"] = df.apply(_clean_status, axis=1)

    # Deduplicate (period, basis): prefer CONSOLIDATED & latest highest-revenue populated record
    df["_is_consol"] = df.get("basis", pd.Series("", index=df.index)).astype(str).str.upper().str.contains("CONSOL").astype(int)
    df["_rank"] = df["period"].astype(str).apply(parse_period_rank)
    df = df.sort_values(["_rank", "_is_consol"], ascending=[True, True])
    if "basis" in df.columns:
        df = df.drop_duplicates(subset=["period", "basis"], keep="last")
    else:
        df = df.drop_duplicates(subset=["period"], keep="last")
    df = df.sort_values("_rank").reset_index(drop=True)
    # v1.9.7: Never mix 3M quarterly & 12M annual rows in the same QoQ KPI/chart!
    _q_only = df[df["period"].astype(str).str.upper().str.startswith("Q")].copy()
    if not _q_only.empty:
        df = _q_only.reset_index(drop=True)

    # Quarter vs FY Sanity Guard (catches FY totals accidentally saved inside Q1-Q4 slot!)
    fy_rows = df[df["period"].astype(str).str.upper().str.startswith("FY")]
    max_fy_rev = float(fy_rows["revenue_cr"].max()) if (not fy_rows.empty and fy_rows["revenue_cr"].notna().any()) else None
    if max_fy_rev and max_fy_rev > 0:
        for _, r_chk in df.iterrows():
            p_s = str(r_chk.get("period", "")).upper()
            rv = to_float(r_chk.get("revenue_cr"))
            if p_s.startswith("Q") and rv is not None and rv > max_fy_rev * 0.65:
                st.error(f"⚠️ **Possible Full-Year / H1 Column Mislabeled as Quarter:** `{r_chk.get('period')}` Revenue `₹{rv:,.1f} Cr` exceeds 65% of FY revenue (`₹{max_fy_rev:,.1f} Cr`). Verify or remove in **Inbox → Section 6**.")

    latest = df.iloc[-1]
    prev = df.iloc[-2] if len(df) >= 2 else None

    def _fmt(v: Any, suffix: str = "") -> str:
        f = to_float(v)
        if f is None or pd.isna(f):
            return "—"
        return f"{f:,.1f}{suffix}"

    def _delta(curr_v: Any, prev_v: Any, is_bps: bool = False) -> str | None:
        c, p = to_float(curr_v), to_float(prev_v)
        if c is None or p is None or pd.isna(c) or pd.isna(p) or (not is_bps and abs(p) < 1e-6):
            return None
        if is_bps:
            return f"{(c - p) * 100:+.0f} bps"
        return f"{((c - p) / abs(p)) * 100:+.1f}%"

    k1, k2, k3, k4 = st.columns(4)
    k1.metric(f"Revenue ({latest.get('period','')})", _fmt(latest.get("revenue_cr")), _delta(latest.get("revenue_cr"), prev.get("revenue_cr") if prev is not None else None))
    k2.metric("Core EBITDA (₹ Cr)", _fmt(latest.get("op_ebitda_cr")), _delta(latest.get("ebitda_margin_pct"), prev.get("ebitda_margin_pct") if prev is not None else None, is_bps=True))
    k3.metric("PAT (₹ Cr)", _fmt(latest.get("pat_cr")), _delta(latest.get("pat_cr"), prev.get("pat_cr") if prev is not None else None))
    k4.metric("EBITDA %", _fmt(latest.get("ebitda_margin_pct"), "%"), latest.get("identity_status") or "—")
    _prov_p = "3M" if str(latest.get("period", "")).upper().startswith("Q") else "12M"
    st.caption(f"Provenance: `₹ Cr · {str(latest.get('basis','CONSOL'))[:6]} · {_prov_p} · {latest.get('citation','') or 'Source PDF'}`")

    # Python auto-insight bullets (clean HTML <b> tags — NO raw ** asterisks!)
    insights = []
    if prev is not None:
        r_c, r_p = to_float(latest.get("revenue_cr")), to_float(prev.get("revenue_cr"))
        p_c, p_p = to_float(latest.get("pat_cr")), to_float(prev.get("pat_cr"))
        m_c, m_p = to_float(latest.get("ebitda_margin_pct")), to_float(prev.get("ebitda_margin_pct"))
        if all(pd.notna(x) for x in (r_c, r_p, p_c, p_p)) and abs(r_p) > 1e-6 and abs(p_p) > 1e-6:
            rg = (r_c / r_p - 1) * 100
            pg = (p_c / p_p - 1) * 100
            insights.append(f"Revenue moved <b>{rg:+.1f}%</b> vs prior period ({prev['period']}), while PAT moved <b>{pg:+.1f}%</b>.")
        if pd.notna(m_c) and pd.notna(m_p):
            insights.append(f"EBITDA margin shifted <b>{(m_c - m_p)*100:+.0f} bps</b> ({m_p:.1f}% → {m_c:.1f}%).")
    oi_c, pbt_c = to_float(latest.get("other_income_cr")), to_float(latest.get("pbt_cr"))
    if oi_c is not None and pbt_c and pbt_c > 0 and (oi_c / pbt_c) >= 0.20:
        insights.append(f"⚠ <b>Other Income is {(oi_c/pbt_c)*100:.0f}% of PBT</b> — inspect for tariff refunds or one-offs.")
    if insights:
        st.markdown("<div class='panel-card' style='padding:10px 14px; margin:6px 0 12px 0; font-size:12.5px;'>" + " &nbsp;·&nbsp; ".join(insights) + "</div>", unsafe_allow_html=True)

    # Warning banner ABOVE charts so missing periods are visible first
    if not empty_df.empty:
        miss_p = sorted(empty_df["period"].astype(str).unique().tolist())
        st.warning(f"**{len(miss_p)} Period(s) Need Re-Extraction (`EMPTY / RETRY`):** " + ", ".join(miss_p))

    # 2 side-by-side Plotly charts (chronological X-axis + Institutional Light theme)
    _bw = 0.35 if len(df) <= 3 else None
    c_l, c_r = st.columns(2)
    with c_l:
        fig = go.Figure()
        fig.add_bar(x=df["period"], y=df["revenue_cr"], name="Revenue (₹ Cr)", marker_color="#0f172a", width=_bw)
        if "pat_cr" in df.columns:
            fig.add_bar(x=df["period"], y=df["pat_cr"], name="PAT (₹ Cr)", marker_color="#15803d", width=_bw)
        if "ebitda_margin_pct" in df.columns:
            fig.add_scatter(x=df["period"], y=df["ebitda_margin_pct"], name="EBITDA %", yaxis="y2", mode="lines+markers", line=dict(color="#b45309", width=2.5))
        style_plotly_fig(fig, height=340, y_title="₹ Cr")
        fig.update_layout(
            title=dict(text="Revenue, PAT & EBITDA %", y=0.96),
            barmode="group",
            bargap=0.35,
            legend=dict(orientation="h", yanchor="top", y=-0.22, xanchor="center", x=0.5),
            margin=dict(l=48, r=56, t=48, b=72),
            yaxis2=dict(overlaying="y", side="right", showgrid=False, title="Margin %", tickformat=".1f", ticksuffix="%"),
        )
        st.plotly_chart(fig, use_container_width=True)
    with c_r:
        fig2 = go.Figure()
        if "op_ebitda_cr" in df.columns:
            fig2.add_bar(x=df["period"], y=df["op_ebitda_cr"], name="Core EBITDA (₹ Cr)", marker_color="#0284c7", opacity=0.55, width=_bw)
        if "rm_pct_sales" in df.columns:
            fig2.add_scatter(x=df["period"], y=df["rm_pct_sales"], name="RM % of Sales", yaxis="y2", mode="lines+markers", line=dict(color="#dc2626", width=2.5))
        style_plotly_fig(fig2, height=340, y_title="₹ Cr")
        fig2.update_layout(
            title=dict(text="Core EBITDA & RM % Cost Ratio", y=0.96),
            bargap=0.45,
            legend=dict(orientation="h", yanchor="top", y=-0.22, xanchor="center", x=0.5),
            margin=dict(l=48, r=56, t=48, b=72),
            yaxis=dict(title="EBITDA (₹ Cr)"),
            yaxis2=dict(title="RM %", overlaying="y", side="right", showgrid=False, tickformat=".1f", ticksuffix="%"),
        )
        st.plotly_chart(fig2, use_container_width=True)

    # Human-readable table headers + uniform comma / 1-dec / '—'
    col_map = {
        "period": "Period", "doc_type": "Type", "basis": "Basis",
        "revenue_cr": "Revenue (₹ Cr)", "rm_pct_sales": "RM %",
        "op_ebitda_cr": "Core EBITDA (₹ Cr)", "ebitda_margin_pct": "EBITDA %",
        "other_income_cr": "Other Inc.", "da_cr": "D&A", "finance_cost_cr": "Fin. Cost",
        "pat_cr": "PAT (₹ Cr)", "identity_status": "Check",
    }
    show_cols = [c for c in col_map.keys() if c in df.columns]
    disp = df[show_cols].copy()
    for c in num_cols:
        if c in disp.columns:
            disp[c] = disp[c].apply(lambda v: f"{float(v):,.1f}" if (v is not None and pd.notna(v)) else "—")
    disp = disp.rename(columns=col_map).fillna("—")
    st.dataframe(disp.iloc[::-1], use_container_width=True, hide_index=True)

def render_ar_deep_tab_section(company_id: str, api_key: str, model_name: str) -> None:
    """Tab 6: 4-Pass Verbatim Annual Report Deep Engine (5 Sub-Views + Excel/CSV Export)."""
    st.markdown(f"### Institutional 4-Pass Annual Report Deep View — {company_id}")
    st.caption("Powered verbatim by **`data/ar_extraction_rules.md`** · Pure-Python math, 3 Tie-Outs & 6 Trap Checks (`ar_formulas.py`).")

    docs = [d for d in [d for d in list_documents() if str(d.get("company_id") or "").upper() == str(company_id or "").upper()] if d.get("doc_type") == "annual_report"]
    c_sel, c_btn, c_fr = st.columns([2.2, 1.4, 0.9])
    ar_choices = [f"{d.get('period') or d.get('quarter')} ({d.get('doc_id')[:10]})" for d in docs]
    sel_ar_doc = c_sel.selectbox("Saved Annual Report", ar_choices if ar_choices else ["Upload an AR PDF first"], key=f"ar_deep_sel_{company_id}")
    force_ar = c_fr.checkbox("Re-run all 4 passes", key=f"ar_deep_force_{company_id}")
    if c_btn.button("▶ Run 4-Pass AR Deep Extraction", type="primary", disabled=not docs, key=f"ar_deep_run_{company_id}", use_container_width=True):
        if not api_key:
            st.error("Enter a Gemini API Key in the sidebar or Secrets first.")
        else:
            idx = ar_choices.index(sel_ar_doc)
            target_doc = docs[idx]
            prog = st.progress(0, text="Starting 4-Pass extraction...")
            try:
                run_ar_4pass_extraction(
                    api_key=api_key,
                    doc_id=target_doc["doc_id"],
                    company_id=company_id,
                    fy=str(target_doc.get("quarter") or "FY26"),
                    model_name=model_name,
                    force_rerun=force_ar,
                    progress_cb=lambda f, m: prog.progress(min(1.0, max(0.0, f)), text=m),
                )
                st.success("4-Pass Annual Report extraction complete!")
                st.rerun()
            except Exception as exc:
                st.error(f"AR Deep Extraction error: {exc}")

    ar = get_ar_deep(company_id)
    if not ar:
        st.info("No 4-Pass Annual Report deep analysis saved yet for this company. Upload/fetch an Annual Report above and click **Run 4-Pass AR Deep Extraction**.")
        return

    p1 = ar.get("pass1_meta_audit") or {}
    p2 = ar.get("pass2_financials") or {}
    p3 = ar.get("pass3_footnotes") or {}
    p4 = ar.get("pass4_ops_brsr") or {}
    questions = ar.get("questions") or []
    unit = str(p2.get("original_unit") or p1.get("original_unit") or "INR Cr")
    years_dict = p2.get("years") if isinstance(p2.get("years"), dict) else {}
    fy_sorted = sorted(years_dict.keys())
    ratios_by_fy: dict[str, dict[str, Any]] = {}
    prev_yd = None
    for yk in fy_sorted:
        yd = dict(years_dict.get(yk) or {})
        if yk == fy_sorted[-1]:
            yd["msme_overdue_gt_45d"] = p3.get("msme_overdue_gt_45d")
            yd["misc_unitemized_expense"] = (p3.get("other_expenses_split") or {}).get("misc_unitemized_expense")
            yd["warranty_additions_pl"] = (p3.get("warranty_roll_forward") or {}).get("additions_pl")
            yd["rpt_sales_total"] = (p3.get("rpt_summary") or {}).get("rpt_sales_total")
            yd["sales_volume_mwp"] = p4.get("sales_volume_mwp")
            yd["production_volume_mwp"] = p4.get("production_volume_mwp")
            yd["avg_operational_capacity_mwp"] = p4.get("avg_operational_capacity_mwp")
            yd["new_gw_added"] = p4.get("new_gw_added")
        ratios_by_fy[yk] = compute_year_ratios(yd, prev_yd, unit=unit)
        prev_yd = yd

    latest_key = fy_sorted[-1] if fy_sorted else ar.get("fy", "FY")
    latest_yd = dict(years_dict.get(latest_key) or {})
    latest_yd["msme_overdue_gt_45d"] = p3.get("msme_overdue_gt_45d")
    latest_yd["misc_unitemized_expense"] = (p3.get("other_expenses_split") or {}).get("misc_unitemized_expense")
    latest_yd["subsequent_events"] = p1.get("subsequent_events")
    prior_rev = ratios_by_fy[fy_sorted[-2]].get("total_revenue_from_ops_cr") if len(fy_sorted) >= 2 else None
    val = run_tie_outs_and_traps(latest_yd, unit=unit, prev_revenue_cr=prior_rev)
    scorecard = build_ar_scorecard(ar, val)

    # 1-Click Excel / CSV export
    yr_rows = [{"FY": yk, **(years_dict.get(yk) or {})} for yk in fy_sorted]
    x_bytes, x_mime = build_ar_excel_bytes(company_id, ar.get("fy", "FY"), yr_rows, ratios_by_fy, val["tie_outs"], val["traps"])
    ext = "xlsx" if "spreadsheetml" in x_mime else "csv"
    st.download_button(
        f"📥 Export 3Y AR Model & Tie-Outs (.{ext})",
        data=x_bytes,
        file_name=f"{company_id}_{ar.get('fy','FY')}_AR_Deep.{ext}",
        mime=x_mime,
        key=f"ar_exp_{company_id}",
    )

    # Exact 5 Sub-Views from User's Section 7
    sub = st.tabs([
        "1. Scorecard",
        "2. Financials & Tie-Outs",
        "3. Solar Ops Dashboard",
        "4. Red Flags & Footnotes",
        "5. Mgmt Questions",
    ])
    with sub[0]:
        st.markdown(f"**{p1.get('company_name', company_id)}** · `{p1.get('fiscal_year', ar.get('fy'))}` · Basis: `{p1.get('reporting_basis','[NR]')}` · Original Unit: `{unit}` · Tax Regime: `{p1.get('tax_regime_note','[NR]')}`")
        if p1.get("reclassification_note"):
            st.caption(f"Reclassification note: {p1['reclassification_note']}")
        st.dataframe(pd.DataFrame(scorecard), use_container_width=True, hide_index=True)
        for t in (p4.get("executive_takeaways") or [])[:5]:
            st.markdown(f"- {t}")
    with sub[1]:
        st.markdown("##### 3 Mandatory Tie-Out Checks (Target 0.00)")
        st.dataframe(pd.DataFrame(val["tie_outs"]), use_container_width=True, hide_index=True)
        if ratios_by_fy:
            st.markdown("##### Computed Ratios (0% AI — Pure Python)")
            rat_df = pd.DataFrame(ratios_by_fy).T.reset_index().rename(columns={"index": "FY"})
            st.dataframe(rat_df, use_container_width=True, hide_index=True)
    with sub[2]:
        caps = p4.get("capacity_stages") or []
        if caps:
            st.markdown("##### Capacity by Stage (GW)")
            st.dataframe(pd.DataFrame(caps), use_container_width=True, hide_index=True)
        c1, c2 = st.columns(2)
        with c1:
            st.markdown("**Tech Mix %:** " + json.dumps(p4.get("tech_mix_pct") or {}))
            st.markdown("**Market Mix %:** " + json.dumps(p4.get("market_mix_pct") or {}))
        with c2:
            st.markdown("**Order Book:** " + json.dumps(p4.get("order_book") or {}))
            st.markdown("**Sub-Sector Add-Ons:** " + json.dumps(p4.get("sub_sector_addons") or {}))
    with sub[3]:
        st.markdown("##### 6 Automated Trap Checks & Transparency Warnings")
        st.dataframe(pd.DataFrame(val["traps"]), use_container_width=True, hide_index=True)
        with st.expander("CARO Clauses & Auditor Report"):
            st.json({"auditor": p1.get("auditor_firm_name"), "opinion": p1.get("opinion_type"), "kam": p1.get("key_audit_matters"), "caro": p1.get("caro")})
        with st.expander("CWIP Aging, Warranty Roll-Forward, RPT & Contingent Liabilities"):
            st.json({"cwip_aging": p3.get("cwip_aging"), "warranty": p3.get("warranty_roll_forward"), "rpt": p3.get("rpt_summary"), "contingent": p3.get("contingent_liabilities")})
        with st.expander("Form AOC-1 Subsidiaries, Shareholding/Pledge & KMP Churn"):
            st.json({"aoc1": p3.get("aoc1_subsidiaries"), "shareholding": p3.get("shareholding_pledge"), "kmp_resignations": p3.get("kmp_resignations")})
    with sub[4]:
        if questions:
            for i, q in enumerate(questions, 1):
                st.markdown(f"**{i}.** {q}")
        else:
            st.info("No management questions generated yet.")


def render_saved_data_manager() -> None:
    """Tab 9: Searchable View & Remove Saved Data Manager (checkboxes + confirm)."""
    st.markdown("#### 9. View & Remove Saved Data (Full Control)")
    st.caption("Nothing is ever deleted automatically. Filter, tick specific item(s), and confirm to remove them cleanly from SQLite + linked research claims.")
    docs = list_documents()
    if not docs:
        st.info("No documents saved in `solar_memory.db` yet.")
        return
    df = pd.DataFrame(docs)
    f1, f2 = st.columns(2)
    cos = ["ALL"] + sorted(df["company_id"].dropna().unique().tolist())
    types = ["ALL"] + sorted(df["doc_type"].dropna().unique().tolist())
    sc = f1.selectbox("Filter Company", cos, key="mgr_co")
    st_t = f2.selectbox("Filter Doc Type", types, key="mgr_dt")
    fdf = df.copy()
    if sc != "ALL":
        fdf = fdf[fdf["company_id"] == sc]
    if st_t != "ALL":
        fdf = fdf[fdf["doc_type"] == st_t]

    fdf = fdf.head(60).reset_index(drop=True)
    options = [f"{r['company_id']} · {r.get('period', r.get('quarter', ''))} · {r['doc_type']} · {str(r.get('doc_id',''))[:8]}" for _, r in fdf.iterrows()]
    sel = st.multiselect("Select item(s) to remove", options, key="mgr_del_pick")
    confirm = st.checkbox("Confirm permanent removal of selected item(s) (re-sync to GitHub afterwards)", key="mgr_del_confirm")
    if st.button("🔴 Remove Selected Item(s)", disabled=not (sel and confirm), key="mgr_del_btn"):
        removed = 0
        for label in sel:
            idx = options.index(label)
            did = str(fdf.iloc[idx]["doc_id"])
            title_h = str(fdf.iloc[idx].get("title") or "")
            delete_document_and_claims(did, title_hint=title_h)
            removed += 1
        st.session_state["unsynced_changes"] = st.session_state.get("unsynced_changes", 0) + removed
        st.success(f"Removed {removed} saved item(s). Click **🟢 SYNC CHANGES TO GITHUB** in the sidebar to save this cleanup.")
        st.rerun()


def render_revert_applied_control() -> None:
    """Tab 9: 1-Click Revert/Edit for previously applied capacity updates."""
    hist_path = os.path.join(DATA_DIR, "capacity_history.jsonl")
    if not os.path.exists(hist_path):
        return
    rows = []
    try:
        with open(hist_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    rows.append(json.loads(line))
    except Exception:
        return
    if not rows:
        return
    recent = rows[-15:][::-1]
    opts = [f"{r.get('entity_id')} · {r.get('field')}: {r.get('old_value')} → {r.get('new_value')} ({r.get('timestamp','')[:10]})" for r in recent]
    with st.expander("↩ Revert / Edit Applied Change"):
        pick = st.selectbox("Pick an applied update", opts, key="rev_pick")
        r_sel = recent[opts.index(pick)]
        override_v = st.text_input("New value (leave blank to revert to old value)", value="", key="rev_val")
        if st.button("↩ Apply Revert / Edit", key="rev_btn"):
            target_v = override_v.strip() if override_v.strip() else r_sel.get("old_value")
            cap = _load_json(CAP_FILE, {"manufacturing": [], "ipp": []})
            changed = False
            for grp in ("manufacturing", "ipp"):
                for item in cap.get(grp, []):
                    if item.get("id") == r_sel.get("entity_id"):
                        item[r_sel["field"]] = target_v
                        changed = True
            if changed:
                _save_json(CAP_FILE, cap)
                st.session_state["unsynced_changes"] = st.session_state.get("unsynced_changes", 0) + 1
                st.success(f"Updated {r_sel.get('entity_id')}.{r_sel.get('field')} → {target_v}. Click Sync to save to GitHub.")
                st.rerun()
            else:
                st.warning("Entity not found in capacity_gw.json.")


# ==============================================================================
# v1.9.1 MODULAR PANELS (Concall 3-Mode, Reg 33/IR Deep, Truth Badges, Peer Comps)
# ==============================================================================
def render_direct_filing_links_bar(symbol: str, bse_code: str = "") -> None:
    """Compact 1-click direct NSE / BSE / Screener links for HTTP 403 or BSE-only tickers."""
    try:
        from nse_fetcher import get_direct_filing_links
        links = get_direct_filing_links(symbol, bse_code=bse_code)
        st.caption(
            f"Direct Filing Links ({symbol}): "
            f"[NSE Announcements]({links['nse_announcements']}) · "
            f"[NSE Financials]({links['nse_financials']}) · "
            f"[NSE Annual Reports]({links['nse_annual_reports']}) · "
            f"[BSE Filings]({links['bse_filings']}) · "
            f"[Screener]({links['screener']})"
        )
    except Exception:
        pass


def render_concall_3mode_panel(company_id: str) -> None:
    """Tab 5: 3-Mode Concall Deep View with Hide Empty [NR]/[NA] toggle ON by default."""
    from memory_store import get_concall_deep
    from concall_forensics import (
        RUBRIC_15_TOPICS,
        filter_cards_hide_empty,
        group_cards_by_topic,
        compute_say_do_and_dropped,
        compute_tone_delta,
    )

    records = get_concall_deep(company_id)
    if not records:
        st.caption(f"No 15-topic concall deep records for `{company_id}` yet. Upload/extract a transcript in Tab 5 to populate 15-topic forensics, Deflection %, and Say-Do Diff.")
        return

    c_top1, c_top2 = st.columns([3, 1])
    with c_top1:
        mode = st.radio(
            "Concall Forensics View",
            ["Single Quarter Tearsheet", "Compare 2 Quarters", "Single Topic Timeline"],
            horizontal=True,
            key=f"cc3_mode_{company_id}",
        )
    with c_top2:
        hide_empty = st.toggle("Hide [NR] / [NA]", value=True, key=f"cc3_hide_{company_id}")

    try:
        from period_utils import sort_periods_desc as _spd_cc
        periods = _spd_cc([r["period"] for r in records])
    except Exception:
        periods = [r["period"] for r in records]
    by_period = {r["period"]: r for r in records}

    if mode == "Single Quarter Tearsheet":
        sel_p = st.selectbox("Quarter", periods, key=f"cc3_sq_{company_id}")
        rec = by_period[sel_p]
        p = rec.get("payload", {})
        defl = p.get("deflection", {})
        active_cards = filter_cards_hide_empty(p.get("cards", []), hide_empty=hide_empty)
        m1, m2, m3 = st.columns(3)
        m1.metric("Deflection Rate", f"{defl.get('rate_pct', 0.0):.1f}%", f"{defl.get('deflect_count', 0)}/{defl.get('total_questions', 0)} Qs")
        m2.metric("Tone Score (1–10)", f"{p.get('tone_score_1_to_10', 'NR')}")
        m3.metric("Active Cards", len(active_cards))
        if p.get("channel_inventory_flags"):
            st.warning("Channel Inventory Flags: " + " | ".join(str(x) for x in p["channel_inventory_flags"]))
        if not active_cards:
            st.info(f"No active 15-topic cards for {company_id} {sel_p}.")
        else:
            grouped = group_cards_by_topic(p.get("cards", []), hide_empty=hide_empty)
            topic_opts = ["ALL TOPICS"] + list(grouped.keys())
            sel_tf = st.selectbox("Filter Topic", topic_opts, key=f"cc3_tf_{company_id}_{sel_p}")
            flat_rows = []
            for topic, cards in grouped.items():
                if sel_tf != "ALL TOPICS" and topic != sel_tf:
                    continue
                for c in cards:
                    if isinstance(c, dict):
                        flat_rows.append({"Topic": topic, **{k: v for k, v in c.items() if k != "topic"}})
            if flat_rows:
                _fdf = pd.DataFrame(flat_rows)
                st.dataframe(_fdf, use_container_width=True, hide_index=True)
                st.download_button(
                    "⬇ Export 15-Topic Forensics (.csv)",
                    data=_fdf.to_csv(index=False).encode("utf-8"),
                    file_name=f"concall_forensics_{company_id}_{sel_p.replace(' ', '_')}.csv",
                    mime="text/csv",
                    key=f"cc3_csv_{company_id}_{sel_p}",
                )

    elif mode == "Compare 2 Quarters":
        if len(periods) < 2:
            st.info("Need at least 2 extracted quarters to compare side-by-side.")
            return
        cc1, cc2 = st.columns(2)
        p_new = cc1.selectbox("Newer Quarter", periods, index=0, key=f"cc3_cmp_new_{company_id}")
        p_old = cc2.selectbox("Prior Quarter", periods, index=min(1, len(periods) - 1), key=f"cc3_cmp_old_{company_id}")
        r_new, r_old = by_period[p_new]["payload"], by_period[p_old]["payload"]
        td = compute_tone_delta(r_old.get("tone_score_1_to_10"), r_new.get("tone_score_1_to_10"))
        sd = compute_say_do_and_dropped(r_old.get("cards", []), r_new.get("cards", []))
        k1, k2, k3 = st.columns(3)
        k1.metric("Tone Shift", td["label"])
        k2.metric("[DROPPED] Topics", len(sd["dropped_topics"]))
        k3.metric("[REVISED] Cards", len(sd["revised_cards"]))
        if sd["dropped_topics"]:
            st.warning("Dropped Recurring Topics: " + ", ".join(sd["dropped_topics"]))
        if sd["revised_cards"]:
            st.dataframe(pd.DataFrame(sd["revised_cards"]), use_container_width=True, hide_index=True)

    else:
        sel_topic = st.selectbox("Select Rubric Topic", RUBRIC_15_TOPICS, key=f"cc3_topic_{company_id}")
        rows = []
        for r in records:
            for c in r.get("payload", {}).get("cards", []):
                ct = str(c.get("topic") or "")
                if ct == sel_topic or ct.split(".")[0] == sel_topic.split(".")[0]:
                    row = {"Quarter": r["period"], **c}
                    rows.append(row)
        rows = filter_cards_hide_empty(rows, hide_empty=hide_empty)
        if rows:
            st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
        else:
            st.info(f"No disclosures for `{sel_topic}` (toggle off `Hide [NR] / [NA]` to view empty tags).")


def render_reg33_ir_deep_section(company_id: str) -> None:
    """Tab 6: Reg 33 6-tie-out quarantine view, IR Pres [DROPPED-SLIDE] alerts, and Truth Hierarchy badges."""
    from memory_store import get_reg33_deep, get_ir_pres_deep, list_ar_deep, get_concall_deep
    from truth_hierarchy import resolve_official_metric

    st.markdown("#### Reg 33 Deep Verification & Quarantine Gate")
    r33_rows = get_reg33_deep(company_id)
    if not r33_rows:
        st.caption(f"No Reg 33 deep records for `{company_id}` yet.")
    else:
        for row in r33_rows[:3]:
            p = row.get("payload", {})
            calc = p.get("calc", {})
            qflag = row.get("quality_flag", "OK")
            hdr = f"{company_id} · {row.get('period')} · Basis: {p.get('basis','?')} · Unit: {p.get('unit_header_detected','?')} → ₹ Cr · Status: {qflag}"
            with st.expander(hdr, expanded=(qflag == "[NEEDS-REVIEW]")):
                if qflag == "[NEEDS-REVIEW]":
                    st.error("⚠️ QUARANTINED [NEEDS-REVIEW] — Low OCR density or vertical math tie-out failed (|Diff| > 0.05). Verify against raw PDF before trusting charts.")
                m1, m2, m3, m4 = st.columns(4)
                m1.metric("Core EBITDA (₹ Cr)", f"{calc.get('core_ebitda_cr', 'NR')}")
                m2.metric("Core EBITDA %", f"{calc.get('core_ebitda_pct', 'NR')}%")
                m3.metric("DSO (days)", f"{calc.get('dso_days', 'NR')}", calc.get("dso_basis", ""))
                m4.metric("Net Debt / TTM EBITDA", f"{calc.get('net_debt_to_ttm_ebitda', 'NR')}")
                if calc.get("tie_outs"):
                    st.dataframe(pd.DataFrame(calc["tie_outs"]), use_container_width=True, hide_index=True)
                for trap in calc.get("traps", []):
                    st.warning(trap)

    st.markdown("#### Investor Presentation Vision & [DROPPED-SLIDE] Alerts")
    ir_rows = get_ir_pres_deep(company_id)
    if not ir_rows:
        st.caption(f"No Investor Presentation Vision records for `{company_id}` yet.")
    else:
        for row in ir_rows[:2]:
            p = row.get("payload", {})
            dropped = p.get("dropped_slides", [])
            with st.expander(f"{company_id} · {row.get('period')} · {len(p.get('extracted_slides', []))} data slides extracted", expanded=bool(dropped)):
                if dropped:
                    st.warning("[DROPPED-SLIDE] Removed vs prior quarter: " + ", ".join(dropped))
                if p.get("cards"):
                    st.dataframe(pd.DataFrame(p["cards"]), use_container_width=True, hide_index=True)

    # Truth Hierarchy Cross-Source Audit: Audited AR (1) > Reg 33 (2) > IR Pres (3) > Concall (4)
    ar_rows = list_ar_deep(company_id)
    cc_rows = get_concall_deep(company_id)
    if ar_rows or r33_rows or ir_rows or cc_rows:
        recs_margin: list[dict[str, Any]] = []
        if ar_rows:
            ar_fy = ar_rows[0]
            ar_p = ar_fy.get("payload") or ar_fy.get("ratios") or {}
            ar_eb = ar_p.get("core_ebitda_margin_pct") or ar_p.get("ebitda_margin_pct")
            if ar_eb is not None:
                recs_margin.append({"doc_type": "annual_report", "value": ar_eb, "citation": f"AR {ar_fy.get('fy','')}"})
        if r33_rows:
            r_calc = r33_rows[0].get("payload", {}).get("calc", {})
            if r_calc.get("core_ebitda_pct") is not None:
                recs_margin.append({"doc_type": "reg33_result", "value": r_calc["core_ebitda_pct"], "citation": f"Reg 33 {r33_rows[0].get('period','')}"})
        if ir_rows:
            for c in ir_rows[0].get("payload", {}).get("cards", []):
                if "ebitda" in str(c.get("metric") or "").lower() and "%" in str(c.get("value") or ""):
                    recs_margin.append({"doc_type": "investor_presentation", "value": c.get("value"), "citation": c.get("slide_num", "IR"), "driver_note": c.get("summary", "")})
        if cc_rows:
            for c in cc_rows[0].get("payload", {}).get("cards", []):
                if "ebitda" in str(c.get("metric") or "").lower() and "%" in str(c.get("value") or ""):
                    recs_margin.append({"doc_type": "concall", "value": c.get("value"), "citation": c.get("speaker", "Concall"), "driver_note": c.get("summary", "")})
        if len(recs_margin) >= 2:
            st.markdown("#### Truth Hierarchy Audit (AR > Reg 33 > IR Pres > Concall)")
            res = resolve_official_metric(recs_margin, metric_kind="margin")
            off = res.get("official")
            if off:
                st.caption(f"Official Core EBITDA Margin: **{off.get('value')}** ({off.get('source_label')} · {off.get('citation','')})")
            for fl in res.get("flags", []):
                st.warning(fl)
            if res.get("superseded"):
                with st.expander("Source Hierarchy Audit Drawer (is_official = false)"):
                    st.dataframe(pd.DataFrame(res["superseded"]), use_container_width=True, hide_index=True)

        # COD Slippage table from IR Presentation plant_status_updates
        if len(ir_rows) >= 2:
            from truth_hierarchy import check_cod_slippage
            old_plants = {str(p.get("plant_or_location","")).lower(): p for p in ir_rows[1].get("payload", {}).get("plant_status_updates", [])}
            slips = []
            for np in ir_rows[0].get("payload", {}).get("plant_status_updates", []):
                op = old_plants.get(str(np.get("plant_or_location","")).lower())
                if op and op.get("cod") and np.get("cod"):
                    chk = check_cod_slippage(op["cod"], "investor_presentation", np["cod"], "investor_presentation")
                    if chk:
                        slips.append({"Plant": np.get("plant_or_location"), "Prior COD": op["cod"], "Current COD": np["cod"], "Shift": chk["gap_text"]})
            if slips:
                st.markdown("#### Project COD Slippage Monitor")
                st.dataframe(pd.DataFrame(slips), use_container_width=True, hide_index=True)


def render_peer_comps_strip(companies: list[dict[str, Any]]) -> None:
    """Tab 7: Auto Peer-Comps Strip (activates once 3+ companies have extracted financials)."""
    from memory_store import get_financials_extracted, get_concall_deep

    rows = []
    for co in companies:
        cid = str(co.get("id") or co.get("symbol") or "").upper()
        if not cid:
            continue
        fins = get_financials_extracted(company_id=cid)
        if not fins:
            continue
        latest = fins[0]
        cc = get_concall_deep(cid)
        defl = f"{cc[0].get('deflection_pct', 0.0):.1f}%" if cc else "—"
        cap_data = _load_json(os.path.join(DATA_DIR, "capacity_gw.json"), {})
        cap_items = cap_data.get("manufacturing", []) if isinstance(cap_data, dict) else (cap_data if isinstance(cap_data, list) else [])
        cap_row = next((x for x in cap_items if isinstance(x, dict) and str(x.get("id") or x.get("symbol") or "").upper() == cid), {}) if isinstance(cap_items, list) else {}
        _rev = latest.get("revenue_cr")
        _rev_fmt = f"₹{float(_rev):,.1f}" if (_rev is not None and pd.notna(_rev)) else "—"
        _pat = latest.get("pat_cr")
        _pat_fmt = f"₹{float(_pat):,.1f}" if (_pat is not None and pd.notna(_pat)) else "—"
        _nd_ebitda = latest.get("net_debt_ebitda") if len(fins) >= 4 else None
        _nd_fmt = f"{float(_nd_ebitda):.2f}x" if (_nd_ebitda is not None and pd.notna(_nd_ebitda)) else "—"
        _dso = latest.get("dso_days")
        _dso_fmt = f"{float(_dso):.1f} ⚠" if (_dso is not None and pd.notna(_dso) and float(_dso) > 90) else (f"{float(_dso):.1f}" if (_dso is not None and pd.notna(_dso)) else "—")
        _op_gw = cap_row.get("module_gw_live")
        _cell_uc = cap_row.get("cell_gw_uc_planned")
        _eb_m = latest.get("ebitda_margin_pct")
        if _eb_m is None and _rev is not None and pd.notna(_rev) and float(_rev) > 0:
            _eb_raw = latest.get("op_ebitda_cr")
            if _eb_raw is not None and pd.notna(_eb_raw):
                _eb_m = round(float(_eb_raw) / float(_rev) * 100.0, 1)
        _eb_m_fmt = f"{float(_eb_m):.1f}%" if (_eb_m is not None and pd.notna(_eb_m)) else "—"
        rows.append({
            "Company": cid,
            "Period": latest.get("period") or "—",
            "Revenue (₹ Cr)": _rev_fmt,
            "Gross Margin %": latest.get("gross_margin_pct") if latest.get("gross_margin_pct") is not None else "—",
            "Core EBITDA %": _eb_m_fmt,
            "PAT (₹ Cr)": _pat_fmt,
            "DCR %": latest.get("dcr_pct") if latest.get("dcr_pct") is not None else "—",
            "US Exp %": cap_row.get("us_export_pct") if cap_row.get("us_export_pct") is not None else "—",
            "ALMM L-II (GW)": cap_row.get("almm_list2_gw") if cap_row.get("almm_list2_gw") is not None else "—",
            "DSO": _dso_fmt,
            "DIO": latest.get("dio_days") if latest.get("dio_days") is not None else "—",
            "DPO": latest.get("dpo_days") if latest.get("dpo_days") is not None else "—",
            "Net Debt / TTM EBITDA": _nd_fmt,
            "Op. Mod GW": _op_gw if _op_gw is not None else "—",
            "Cell UC GW": _cell_uc if _cell_uc is not None else "—",
            "Deflection %": defl,
        })

    if len(rows) >= 3:
        st.markdown("#### Auto Peer-Comps Strip (Side-by-Side Institutional Benchmarks)")
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)
    else:
        st.caption(f"Auto Peer-Comps Strip activates automatically once 3+ companies have extracted financials ({len(rows)}/3 loaded).")


def render_deep_extractor_upload_box(
    company_id: str,
    api_key: str,
    model_name: str = "gemini-3.5-flash-lite",
    allowed_types: list[str] | None = None,
    key_prefix: str = "deep_up",
) -> None:
    """Unified v1.9.2 deep extractor uploader triggering reg33 / concall / ir_pres extractors + optional GitHub auto-sync."""
    import uuid
    from reg33_deep_extractor import run_reg33_deep_extraction
    from concall_deep_extractor import run_concall_deep_extraction
    from ir_pres_deep_extractor import run_ir_pres_deep_extraction
    from github_sync import sync_data_files_to_github, is_github_sync_configured
    from memory_store import get_concall_deep, get_ir_pres_deep

    types_list = allowed_types or ["reg33_result", "concall_transcript", "investor_presentation"]
    labels = {
        "reg33_result": "Reg 33 Quarterly PDF (6 Tie-Outs + Quarantine)",
        "concall_transcript": "Concall Transcript (3-Pass, 15-Topic Forensics)",
        "investor_presentation": "Investor Presentation (Slide Triage + Vision AI)",
    }
    with st.expander("⚡ Run Deep Extractor (Verbatim Rules Engine)", expanded=False):
        c1, c2, c3 = st.columns([2, 1, 1])
        sel_type = c1.selectbox("Document Type", types_list, format_func=lambda x: labels.get(x, x), key=f"{key_prefix}_t_{company_id}")
        sel_period = c2.text_input("Period (e.g. Q2FY27)", value="Q2FY27", key=f"{key_prefix}_p_{company_id}")
        auto_sync = c3.checkbox("Auto-sync DB to GitHub", value=True, key=f"{key_prefix}_sync_{company_id}")
        up = st.file_uploader("Upload PDF", type=["pdf"], key=f"{key_prefix}_f_{company_id}")
        if up is not None and st.button("🚀 Extract & Save Deep Record", type="primary", key=f"{key_prefix}_btn_{company_id}"):
            if not api_key:
                st.error("Add Gemini API Key in sidebar or Streamlit Secrets first.")
                return
            pdf_bytes = up.read()
            doc_id = f"{company_id}_{sel_type}_{sel_period}_{uuid.uuid4().hex[:6]}"
            with st.spinner(f"Running {sel_type} deep extraction for {company_id} ({sel_period})..."):
                try:
                    if sel_type == "reg33_result":
                        out = run_reg33_deep_extraction(api_key, doc_id, company_id, sel_period, pdf_bytes, model_name=model_name)
                        st.success(f"Saved Reg 33 deep record · Status: {out.get('calc', {}).get('quality_flag', 'OK')}")
                    elif sel_type == "concall_transcript":
                        prev = get_concall_deep(company_id)
                        prev_cards = prev[0].get("payload", {}).get("cards", []) if prev else []
                        out = run_concall_deep_extraction(api_key, doc_id, company_id, sel_period, pdf_bytes, model_name=model_name, prev_cards=prev_cards)
                        st.success(f"Saved Concall deep record · Deflection: {out.get('deflection', {}).get('rate_pct', 0):.1f}%")
                    else:
                        prev_ir = get_ir_pres_deep(company_id)
                        prev_topics = prev_ir[0].get("payload", {}).get("slide_topics", []) if prev_ir else []
                        out = run_ir_pres_deep_extraction(api_key, doc_id, company_id, sel_period, pdf_bytes, model_name=model_name, prev_slide_topics=prev_topics)
                        st.success(f"Saved IR Pres Vision record · {len(out.get('extracted_slides', []))} data slides read!")
                    if auto_sync and is_github_sync_configured():
                        sres = sync_data_files_to_github(files=["data/solar_memory.db"])
                        if sres.get("ok"):
                            st.info("Synced `data/solar_memory.db` to GitHub.")
                        else:
                            st.warning(sres.get("message", "GitHub sync skipped."))
                    st.rerun()
                except Exception as exc:
                    st.error(f"Deep extraction failed: {exc}")


def render_section_header(title: str, subtitle: str = "") -> None:
    """Unified 3px navy left-bar section header matching the v1.9.4 Brand Header Card."""
    sub_html = f'<div class="sec-sub">{subtitle}</div>' if subtitle else ""
    st.markdown(f'<div class="sec-hdr"><div class="sec-title">{title}</div>{sub_html}</div>', unsafe_allow_html=True)


def render_empty_state(message: str) -> None:
    """Calm institutional empty-state card replacing flat blue st.info boxes."""
    st.markdown(f'<div class="empty-card">{message}</div>', unsafe_allow_html=True)


def render_post_ipo_filing_matrix(company_id: str, prices_db: dict[str, Any], as_of_fy: int = 27, as_of_q: int = 2) -> None:
    """v1.9.6: 0%-AI Post-IPO Filing Matrix showing Reg 33 / Concall / IR Pres / AR presence per quarter."""
    from datetime import date
    from memory_store import list_documents_by_company
    try:
        from solar_analytics_v192 import normalize_period_label
    except Exception:
        normalize_period_label = lambda s: str(s or "").strip().upper()

    rows = prices_db.get("companies", {}).get(company_id, [])
    first_dt_str = ""
    if isinstance(rows, dict):
        first_dt_str = str(rows.get("first_date") or "")
    elif isinstance(rows, list) and rows:
        first_dt_str = str(rows[0].get("date") or "")

    start_fy, start_q = 24, 1
    if first_dt_str and len(first_dt_str) >= 7:
        try:
            y, m = int(first_dt_str[:4]), int(first_dt_str[5:7])
            # Indian FY: Apr-Jun=Q1 FY(y+1), Jul-Sep=Q2 FY(y+1), Oct-Dec=Q3 FY(y+1), Jan-Mar=Q4 FY(y)
            if m >= 4:
                start_fy = (y + 1) % 100
                start_q = 1 if m <= 6 else (2 if m <= 9 else 3)
            else:
                start_fy = y % 100
                start_q = 4
        except Exception:
            pass

    have: dict[tuple[str, str], bool] = {}
    try:
        from v197_engine import get_all_company_filings
        for d in get_all_company_filings(company_id):
            have[(normalize_period_label(d.get("period")), str(d.get("doc_type") or "").lower())] = True
    except Exception:
        for d in list_documents_by_company(company_id):
            have[(normalize_period_label(d.get("period")), str(d.get("doc_type") or "").lower())] = True
    try:
        from memory_store import list_ar_deep, get_ir_pres_deep
        for ar_r in list_ar_deep(company_id):
            ap = normalize_period_label(ar_r.get("fy") or ar_r.get("period"))
            if ap:
                have[(ap, "annual_report")] = True
        for ir_r in get_ir_pres_deep(company_id):
            ip = normalize_period_label(ir_r.get("period"))
            if ip:
                have[(ip, "investor_presentation")] = True
    except Exception:
        pass

    quarters = []
    for fy in range(as_of_fy, max(start_fy, 23) - 1, -1):
        for q in (4, 3, 2, 1):
            if (fy, q) > (as_of_fy, as_of_q):
                continue
            if (fy, q) < (start_fy, start_q):
                continue
            quarters.append((fy, q))

    if not quarters:
        return

    tbl_rows = []
    for fy, q in quarters:
        p_lbl = f"Q{q} FY{fy}"
        fy_lbl = f"FY{fy}"
        tbl_rows.append({
            "Period": p_lbl,
            "Reg 33": "✅" if have.get((p_lbl, "reg33_result")) else "—",
            "Concall": "✅" if have.get((p_lbl, "concall_transcript")) else "—",
            "IR Pres": "✅" if have.get((p_lbl, "investor_presentation")) else "—",
            "Annual Report": "✅" if (have.get((fy_lbl, "annual_report")) or have.get((p_lbl, "annual_report"))) else "—",
        })

    with st.expander(f"📋 Post-IPO Filing Matrix — {company_id} (Since {first_dt_str[:10] if first_dt_str else 'FY24'} · 0% AI)", expanded=False):
        st.caption("Green check = saved in `solar_memory.db` (synced or unsynced). Upload Reg 33 / AR in **Tab 6**, Concalls / IR PPT in **Tab 5**.")
        st.dataframe(pd.DataFrame(tbl_rows), use_container_width=True, hide_index=True)
