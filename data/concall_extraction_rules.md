# Concall Transcript Extraction Rules (Verbatim Spec — Priority Rank 4)

## 1. Global Rules (Non-Negotiable Guardrails)
1. **Source & Speaker Lock:** Extract ONLY from the uploaded Concall Transcript (PDF/TXT). Never invent numbers or pull unprovided external facts from memory. Cite `(Speaker Name / Role | Prepared Remarks or Q&A | PDF p. #)` on every card.
2. **Truth Hierarchy:** Always tag `source_type = CONCALL`. Verbal call claims (e.g., ~20% margin) must never overwrite audited Annual Report figures (`source_type = AR`) or Reg 33 figures (`source_type = REG33`).
3. **One Fact = One Primary Topic:** Assign each extracted card to **exactly 1 of the 15 rubric topics** below.
4. **Strict Anti-Leakage Rule:** If a topic has zero qualifying disclosures in a quarter, output `[NR]` and leave the bucket empty. Never stretch an unrelated fact (e.g., Total Equity, CEO bio, M&A stake price) to fill an empty topic.
5. **Drop Pure Fluff:** Skip operator instructions, pleasantries, and generic India 500 GW macro boilerplate unless tied to a company-specific number, decision, or target.
6. **Normalization Keys:** Standardize `company_id`, `subsidiary_name`, `quarter_fy` (e.g., `Q3FY26`), `₹ Crores` / `$ Millions`, `GW` / `MWp`, and `₹/Wp` or `$/Wp` so timelines and quarter-over-quarter diffs stay aligned.

### Standard Data Tags
- `[ACTUAL]` — Historical/reported number stated on the call.
- `[GUIDE]` — Forward-looking management guidance (capture exact timeframe: e.g., `Q4FY27`, `FY28`).
- `[REVISED]` — Guidance, capex, or COD date changed/delayed vs. prior call (`Old → New`).
- `[DEFLECT]` — Management avoided giving a direct numeric answer ("we'll share offline," "broadly in line").
- `[RISK]` — Explicit risk, bottleneck, tariff threat, or margin headwind acknowledged.
- `[NR]` — Not Discussed / Not Reported on the call.
- `[NA]` — Not Applicable to the company's business model.

---

## 2. Execution Workflow (3 Sequential Passes)
Never run one mega-prompt on a full transcript. Run 3 passes:
- **Pass 1 — Metadata & Prepared Remarks:** Extract company, `quarter_fy`, call date, speaker roster (flag any **new CFO/COO/CXO speakers** or departed executives), and prepared-remarks facts mapped to Topics 1–15.
- **Pass 2 — Q&A Forensics & Deflection Audit:** Scan every analyst question and management response. Log `[ACTUAL]`, `[GUIDE]`, `[REVISED]`, `[DEFLECT]`, `[RISK]`, and flag **channel inventory commentary** (distributor/dealer stocking or destocking).
- **Pass 3 — Quarter-over-Quarter Diff, Tone Shift & AR Cross-Check:** Compare against prior quarter's extracted cards (`Say-Do Diff`, `[DROPPED]` recurring metrics, `Tone Shift 1–10`, `Deflection Rate %`, and the 4 AR cross-checks).

---

## 3. Canonical 15-Topic Rubric (Strict Include / Exclude)
1. **Capacity & Commissioning (COD)** — Include: GW/MWp installed, under-construction, COD dates, cell/module/wafer/ingot/polysilicon ramps. Exclude: generic industry capacity talk.
2. **Production, Volumes & Utilization** — Include: MWp/GW produced or sold, CUFs, utilization %, ramp-up run-rates. Exclude: revenue totals without volume.
3. **Order Book & Pipeline** — Include: total order book (₹ Cr or GW), inflows, executable backlog, L1 pipeline, customer mix, US vs. domestic share. Exclude: unsigned MOUs unless flagged as MOU.
4. **Pricing, ASP & Realizations** — Include: module/cell ASP (`₹/Wp` or `$/Wp`), DCR vs. non-DCR spread, domestic vs. export pricing, contract vs. spot. Exclude: pure revenue growth without price.
5. **Margins & Cost Structure** — Include: gross margin %, EBITDA %, EBITDA/Wp, wafer/cell/polysilicon/freight input costs, in-house vs. outsourced cell cost. Exclude: Total Equity or balance-sheet ratios.
6. **Capex & Funding** — Include: FY/multi-year capex guidance, ₹ Cr/GW capex intensity, IPO/QIP/debt/internal accrual funding mix, PLI eligibility. Exclude: M&A share-purchase valuation unless tied to capacity capex.
7. **Working Capital, Cash & Debt** — Include: DSO/DIO/DPO, customer advances, gross/net debt, cash balance, interest cost, channel inventory. Exclude: generic liquidity reassurances without numbers.
8. **Exports, US Market & Tariffs** — Include: US revenue/order share, AD/CVD/UFLPA/Section 201/reciprocal tariff impact, US assembly plants, FEOC rules. Exclude: unquantified export ambitions.
9. **Domestic Policy & Regulatory (ALMM/DCR/BCD)** — Include: ALMM List-I/II/III impact, DCR demand/pricing, PM-Surya Ghar, PM-KUSUM, BCD/AIDC/IGST changes. Exclude: boilerplate 500 GW macro intro.
10. **Technology Roadmap (TOPCon / HJT / BC / Perovskite)** — Include: cell efficiency %, line conversions (Mono-PERC → TOPCon/HJT), wafer sizes, bifaciality, R&D spend. Exclude: marketing adjectives ("world-class").
11. **Subsidiaries, JVs & Backward Integration** — Include: specific subsidiary/JV updates, ingot/wafer/polysilicon/glass/frame/inverter/BESS integration timelines. Exclude: CEO/board bios.
12. **Customer Mix & Segment Diversification** — Include: utility vs. C&I vs. retail/rooftop vs. EPC vs. OEM/IPP mix, top-customer concentration. Exclude: unnamed "strong customer interest."
13. **Guidance & Forward Targets** — Include: explicit revenue, EBITDA, margin, volume, or capacity targets with exact timeframe (`Q4FY27`, `FY28`). Exclude: vague "strong growth ahead."
14. **Risks, Bottlenecks & Headwinds** — Include: supply-chain delays, approval/bis/ALMM delays, power/transmission bottlenecks, margin pressure, FX/freight spikes, attrition. Exclude: generic disclaimer text.
15. **One-Offs, Litigation & Governance** — Include: warranty claims, inventory write-downs, tax disputes, auditor changes, promoter pledges, related-party transactions, key management exits/hires. Exclude: operator notices.

---

## 4. Quantitative Forensics & Cross-Checks
- **Deflection Rate %:** `count([DEFLECT]) / total_numeric_analyst_questions * 100` (computed in Python — 0% AI).
- **Tone Shift Score (1–10):** Track quarter-over-quarter confidence shift (1 = defensive/evasive, 10 = highly confident/specific).
- **Say-Do Diff & `[DROPPED]` Metrics:** Match prior quarter's `[GUIDE]` promises against current quarter `[ACTUAL]`/`[REVISED]` outcomes. Flag any recurring metric discussed last quarter that vanished this quarter as `[DROPPED]`.
- **4 AR Cross-Checks:**
  1. Concall verbal EBITDA margin % vs. Audited AR / Reg 33 Core EBITDA %.
  2. Concall stated Order Book / Revenue guidance vs. Audited AR Revenue run-rate.
  3. Concall Capex guidance vs. Audited AR PPE + CWIP additions.
  4. Concall Net Debt / Cash commentary vs. Audited AR / Reg 33 Balance Sheet.
- **Additional Signals:** Explicitly flag **channel inventory / destocking commentary** and **new/departed speaker roster changes**.
