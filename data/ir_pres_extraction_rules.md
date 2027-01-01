# Investor Presentation Extraction Rules (Verbatim Spec — Priority Rank 3)

> Truth Hierarchy: **Audited AR (1) > Reg 33 (2) > Investor Presentation (3) > Concall Transcript (4)**.

## 1. Global Rules (Non-Negotiable Guardrails)
1. **Priority Rank = 3:** Never let an Investor Presentation overwrite an Audited Annual Report (1) or Reg 33 (2) financial statement number. Use it primarily to fill **operational gaps** (Capacity map, MWp sold, Order book, Mix, Retail KPIs) and to catch management's **Adjusted EBITDA** definitions.
2. **Vision / Image Parsing Rule (CRITICAL):** Unlike ARs/Reg 33, Investor Presentations bury critical numbers inside pie charts, bar graphs, waterfall bridges, and map icons. Always process selected data slides as images via Vision/multimodal AI (not plain text-only PDF extraction), or pie-chart labels will be missed.
3. **Slide Citation Lock:** Every extracted card, table, and chart number must store `(IR Pres. | Quarter | Slide #)`.
4. **Drop Marketing Fluff:** Do NOT run deep extraction on all 30–40 slides. First triage every slide into `EXTRACT` vs. `SKIP` (Pass 1 below).
5. **Anti-Leakage & Units Rule:** Standardize all outputs to `₹ Crores` (or `$ Millions`), `GW` / `MWp`, and `₹/Wp` or `$/Wp`. If a metric is absent, output `[NR]` — never infer percentages from unlabeled pie slices.

### Standard Data Tags
- `[ACTUAL]` — Reported number from a table on the slide.
- `[CHART-READ]` — Value read from a bar/pie/line chart (flag `[APPROX]` if chart lacks exact data labels).
- `[ADJ-METRIC]` — Company-defined "Adjusted" / "Operational" figure (e.g., Adjusted EBITDA incl. Other Income/FX/ESOP).
- `[GUIDE]` — Forward target, expansion roadmap, or expected COD date shown on slides.
- `[REVISED]` — Slide figure/COD changed vs. prior quarter's presentation (`Old → New`).
- `[DROPPED-SLIDE]` — Recurring metric/slide present last quarter that was quietly removed this quarter.
- `[NR]` — Not Reported in the deck.
- `[NA]` — Not Applicable to the company's business model.

---

## 2. Execution Workflow (3 Sequential Passes)
- **Pass 1 — Slide Triage (`EXTRACT` vs. `SKIP`):** Rapidly classify every slide by title/content into `EXTRACT` (financial summary, operational KPIs, capacity/expansion map, order book, customer/product/geo mix, margin bridge, guidance, debt/WC, industry demand-supply data tied to company) vs. `SKIP` (cover, safe harbor disclaimer, generic India 500 GW macro, awards/CSR/ESG photos, leadership bios, thank-you slide).
- **Pass 2 — Mini-PDF Vision Extraction (`pypdf` Slice → Gemini Vision):** Slice ONLY the `EXTRACT` slides into a compact mini-PDF and send directly to Gemini Vision AI so charts, pie slices, waterfall bridges, and map icons are read accurately. Tag every value with `[ACTUAL]`/`[CHART-READ]`/`[APPROX]`/`[ADJ-METRIC]`/`[GUIDE]` and `(IR Pres. | Quarter | Slide #)`.
- **Pass 3 — Cross-Checks, `[DROPPED-SLIDE]` Audit & Tab 9 Staging:**
  1. Compare IR operational/financial numbers against **Reg 33 (2)** and **Concall (4)** via `truth_hierarchy.py` (auto-flag `>100 bps` margin gap, `>5%` abs gap, `>1 mo` COD slippage).
  2. Compare current quarter slide topics against prior quarter IR deck and flag quietly removed recurring slides as `[DROPPED-SLIDE]`.
  3. Stage any **plant capacity / COD / location status updates** as pending proposals in **Tab 9: Data Inbox** (never silently overwrite `capacity_gw.json`).

---

## 3. Six Production Trap Checks
1. **Adjusted EBITDA vs. Core EBITDA Trap:** Flag when slide EBITDA includes Other Income, FX gains, or excludes ESOP/one-offs — tag `[ADJ-METRIC]` and keep Reg 33 Core EBITDA as official.
2. **Nameplate vs. Effective / Operational Capacity Trap:** Distinguish installed/commercial capacity vs. under-construction vs. announced MOUs.
3. **Unlabeled Pie-Slice Trap:** Never guess exact % shares from visual arc angles — output `[NR]` if data labels are missing; tag `[APPROX]` if reading off an axis tick.
4. **Annualized Run-Rate vs. Reported Quarter Trap:** Flag slides showing "exit run-rate" or "annualized Q2" revenues/EBITDA separately from actual reported figures.
5. **COD Slippage Trap:** Track every plant's expected commissioning quarter across consecutive IR decks and flag delays `> 1 month` / quarter shift as `[REVISED]`.
6. **Dropped-Slide Signal:** Treat disappearing order-book, utilization, ASP, or DCR-mix slides as a governance/disclosure red flag (`[DROPPED-SLIDE]`).
