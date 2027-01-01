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
        st.dataframe(pd.DataFrame(rows), use_container_width=True, hide_index=True)


def render_qoq_financial_charts(fins: list[dict[str, Any]], company_id: str) -> None:
    """Renders 4 KPI Cards + Python Auto-Insights + 2 Side-by-Side Plotly Charts + Clean Table."""
    if not fins:
        st.info(f"No structured Reg 33 / Annual Report financials saved yet for **{company_id}**.")
        return
    df = pd.DataFrame(fins).copy()
    # Sort chronologically oldest -> newest for charts
    df["_sort"] = df["period"].astype(str)
    df = df.sort_values("_sort").reset_index(drop=True)
    latest = df.iloc[-1]
    prev = df.iloc[-2] if len(df) >= 2 else None

    def _fmt(v: Any, suffix: str = "") -> str:
        f = to_float(v)
        return f"{f:,.2f}{suffix}" if f is not None else "—"

    def _delta(curr_v: Any, prev_v: Any, is_bps: bool = False) -> str | None:
        c, p = to_float(curr_v), to_float(prev_v)
        if c is None or p is None or (not is_bps and p == 0):
            return None
        if is_bps:
            return f"{(c - p) * 100:+.0f} bps"
        return f"{((c - p) / abs(p)) * 100:+.1f}%"

    k1, k2, k3, k4 = st.columns(4)
    k1.metric("Revenue (₹ Cr)", _fmt(latest.get("revenue_cr")), _delta(latest.get("revenue_cr"), prev.get("revenue_cr") if prev is not None else None))
    k2.metric("Op. EBITDA (₹ Cr)", _fmt(latest.get("op_ebitda_cr")), _delta(latest.get("ebitda_margin_pct"), prev.get("ebitda_margin_pct") if prev is not None else None, is_bps=True))
    k3.metric("PAT (₹ Cr)", _fmt(latest.get("pat_cr")), _delta(latest.get("pat_cr"), prev.get("pat_cr") if prev is not None else None))
    k4.metric("EBITDA Margin %", _fmt(latest.get("ebitda_margin_pct"), "%"), latest.get("identity_status") or "—")

    # Python auto-insight bullets
    insights = []
    if prev is not None:
        r_c, r_p = to_float(latest.get("revenue_cr")), to_float(prev.get("revenue_cr"))
        p_c, p_p = to_float(latest.get("pat_cr")), to_float(prev.get("pat_cr"))
        m_c, m_p = to_float(latest.get("ebitda_margin_pct")), to_float(prev.get("ebitda_margin_pct"))
        if r_c is not None and r_p and p_c is not None and p_p:
            rg = (r_c / r_p - 1) * 100
            pg = (p_c / p_p - 1) * 100
            insights.append(f"Revenue moved **{rg:+.1f}%** vs prior period ({prev['period']}), while PAT moved **{pg:+.1f}%**.")
        if m_c is not None and m_p is not None:
            insights.append(f"EBITDA margin shifted **{(m_c - m_p)*100:+.0f} bps** ({m_p:.1f}% → {m_c:.1f}%).")
    oi_c, pbt_c = to_float(latest.get("other_income_cr")), to_float(latest.get("pbt_cr"))
    if oi_c is not None and pbt_c and pbt_c > 0 and (oi_c / pbt_c) >= 0.20:
        insights.append(f"⚠ **Other Income is {(oi_c/pbt_c)*100:.0f}% of PBT** — inspect for tariff refunds or one-offs.")
    if insights:
        st.markdown("<div class='dark-card' style='padding:10px 14px; margin:6px 0 10px 0;'>" + " &nbsp;·&nbsp; ".join(insights) + "</div>", unsafe_allow_html=True)

    # 2 side-by-side Plotly charts
    c_l, c_r = st.columns(2)
    with c_l:
        fig = go.Figure()
        fig.add_bar(x=df["period"], y=df["revenue_cr"], name="Revenue (₹ Cr)", marker_color="#0f172a")
        if "pat_cr" in df.columns:
            fig.add_bar(x=df["period"], y=df["pat_cr"], name="PAT (₹ Cr)", marker_color="#10b981")
        if "ebitda_margin_pct" in df.columns:
            fig.add_scatter(x=df["period"], y=df["ebitda_margin_pct"], name="EBITDA Margin %", yaxis="y2", mode="lines+markers", line=dict(color="#f59e0b", width=2.5))
        fig.update_layout(
            title="Revenue, PAT & EBITDA Margin %", barmode="group", height=300, margin=dict(l=10, r=10, t=36, b=10),
            paper_bgcolor="#ffffff", plot_bgcolor="#f8fafc",
            yaxis2=dict(overlaying="y", side="right", showgrid=False, title="Margin %"),
            legend=dict(orientation="h", y=-0.22),
        )
        st.plotly_chart(fig, use_container_width=True)
    with c_r:
        fig2 = go.Figure()
        if "rm_pct_sales" in df.columns:
            fig2.add_scatter(x=df["period"], y=df["rm_pct_sales"], name="RM % of Sales", mode="lines+markers", line=dict(color="#ef4444", width=2.5))
        if "op_ebitda_cr" in df.columns:
            fig2.add_bar(x=df["period"], y=df["op_ebitda_cr"], name="Op. EBITDA (₹ Cr)", marker_color="#3b82f6", opacity=0.45)
        fig2.update_layout(
            title="Operating EBITDA & RM % Cost Ratio", height=300, margin=dict(l=10, r=10, t=36, b=10),
            paper_bgcolor="#ffffff", plot_bgcolor="#f8fafc",
            legend=dict(orientation="h", y=-0.22),
        )
        st.plotly_chart(fig2, use_container_width=True)

    # Clean human-readable table (zero raw snake_case headers, '—' instead of None)
    col_map = {
        "period": "Period", "doc_type": "Type", "basis": "Basis",
        "revenue_cr": "Revenue (₹ Cr)", "rm_pct_sales": "RM %",
        "op_ebitda_cr": "Op. EBITDA", "ebitda_margin_pct": "Margin %",
        "other_income_cr": "Other Inc.", "da_cr": "D&A", "finance_cost_cr": "Fin. Cost",
        "pat_cr": "PAT (₹ Cr)", "identity_status": "Check",
    }
    show_cols = [c for c in col_map.keys() if c in df.columns]
    clean_df = df[show_cols].rename(columns=col_map).fillna("—")
    st.dataframe(clean_df.iloc[::-1], use_container_width=True, hide_index=True)


def render_ar_deep_tab_section(company_id: str, api_key: str, model_name: str) -> None:
    """Tab 6: 4-Pass Verbatim Annual Report Deep Engine (5 Sub-Views + Excel/CSV Export)."""
    st.markdown(f"### Institutional 4-Pass Annual Report Deep View — {company_id}")
    st.caption("Powered verbatim by **`data/ar_extraction_rules.md`** · Pure-Python math, 3 Tie-Outs & 6 Trap Checks (`ar_formulas.py`).")

    docs = [d for d in list_documents(company_id=company_id) if d.get("doc_type") == "annual_report"]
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
    st.markdown("#### View & Remove Saved Data (Full Control)")
    st.caption("Nothing is ever deleted automatically. Filter, tick specific item(s), and confirm to remove them cleanly from SQLite + linked research claims.")
    docs = list_documents(company_id="ALL")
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
