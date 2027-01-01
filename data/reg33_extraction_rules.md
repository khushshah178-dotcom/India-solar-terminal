# Reg 33 Quarterly Financial Results Extraction Rules (Verbatim Spec — Priority Rank 2)

> In the terminal's Truth Hierarchy: **Audited AR (1) > Reg 33 Results (2) > Investor Pres. (3) > Concall Transcript (4)**. Reg 33 is the quarterly anchor of truth.

## 1. Global Rules (Non-Negotiable Guardrails)
1. **Source & Page Lock:** Extract ONLY from the uploaded Reg 33 PDF. Never invent numbers or blend with prior PDFs without tagging. Cite `(Table Name | Note # | PDF p. #)` on every extracted figure.
2. **Table Lock (Consolidated First):** Indian Reg 33 PDFs usually contain both Standalone and Consolidated tables in the same file. **ALWAYS extract Consolidated as primary.** Use Standalone `[SA]` only if Consolidated is not published (no subsidiaries/JVs).
3. **Unit Lock (Watch Lakhs vs. Crores vs. Millions!):** Different solar companies file Reg 33 in different units — some even switch units after IPO! Always read the exact header (`₹ in Lakhs` / `₹ in Crores` / `₹ in Millions`) on every single table and standardize all outputs to **₹ Crores** (`1 Cr = 100 Lakhs = 10 Millions`).
4. **Deterministic Math Only:** Extract raw numbers only via OCR/LLM. Compute ALL sums, QoQ %, YoY %, Core EBITDA, margins, and validation checks in Python/SQL/Excel — never trust AI mental math.
5. **Anti-Leakage Rule:** If a table is absent in that quarter (e.g., Balance Sheet & Cash Flow are not required in Q1 and Q3 Reg 33 filings), explicitly output `[NA — not required in Q1/Q3 Reg 33]`. Never fabricate or pull forward last quarter's balance sheet.
6. **Filing Metadata & Lineage:** Capture `filing_date_time`, **Market Hours vs. Post-Market** release flag, and `is_latest = true` lineage so revised filings never double-count a quarter.

### Standard Data Tags
- `[LIMITED-REVIEW]` — Unaudited quarterly result reviewed by the statutory auditor (standard for Q1, Q2, Q3).
- `[AUDITED]` — Full-year audited result (standard for Q4/FY column).
- `[SA]` — Standalone only (no subsidiaries / Consolidated not published).
- `[DERIVED]` — Balancing figure calculated by formula (e.g., `Q4 = Full Year − 9M`).
- `[RESTATED]` — Prior-quarter/year comparative restated or reclassified (store old + new + reason).
- `[NEEDS-REVIEW]` — Quarantined filing where OCR text density is low OR any of the 6 vertical math tie-outs fail (`|Diff| > 0.05`).
- `[NR]` — Not Reported in the filing.
- `[NA]` — Not Applicable / not required in that quarter (e.g., BS & CF in Q1/Q3).

---

## 2. Execution Workflow (3 Sequential Passes)
- **Pass 1 — Cover Letter, Table Detection & Unit Lock:** Identify filing date/time (Market Hours vs Post-Market), Consolidated vs `[SA]`, exact unit header per table, auditor opinion (unmodified vs qualified/emphasis of matter), and detect scanned vs digital pages.
- **Pass 2 — Raw Line-Item Extraction (P&L, Notes, and Q2/Q4 BS+CF):** Extract raw numbers verbatim with `(Table Name | Note # | PDF p. #)` provenance. Extract IPO/QIP proceeds utilization table if present, segment reporting, and exceptional items/other income notes.
- **Pass 3 — Python Verification, Tie-Outs, Traps & Lineage:** Hand raw JSON to `reg33_formulas.py` (0% AI) to normalize to ₹ Cr, run all 6 vertical math tie-outs, run 6 accounting trap checks, compute Implied `Q4 = FY − 9M` when Q4 PDF is uploaded, run `Reg 33 FY vs Audited AR` diff check, and set `[NEEDS-REVIEW]` quarantine if any tie-out fails (`|Diff| > 0.05`).

---

## 3. Six Vertical Math Tie-Outs (Target Diff = `0.00`, Quarantine if `|Diff| > 0.05`)
1. `Total Income = Revenue from Operations + Other Income`
2. `Total Expenses = Sum(COGS + Inventory Change + Purchases + Employee + Finance + D&A + Other Expenses)`
3. `Profit Before Tax (PBT) = Total Income − Total Expenses + Exceptional Items + Share of Associate/JV`
4. `Profit After Tax (PAT) = PBT − Total Tax Expense`
5. `Owners' PAT + Non-Controlling Interest (NCI) = Total PAT`
6. `Total Assets = Total Equity + Total Liabilities` (for Q2/H1 and Q4/FY filings only; `[NA]` in Q1/Q3)

---

## 4. Six Production Trap Checks & Annualization Rules
1. **H1 / Q2 Annualization Trap (CRITICAL):** On Q2/H1 Reg 33 filings, DO NOT compute `DSO = (Receivables ÷ H1 Revenue) × 365` (doubles receivable days!). Use `× 182.5`, or better yet **TTM Revenue** (`FY_prev − H1_prev + H1_curr`) with `× 365`. Always divide **Net Debt by TTM EBITDA**, never a single quarter.
2. **Unit Switch Trap:** Flag `UNIT_CHECK` if Revenue jumps `>5×` or drops `<0.2×` vs. prior quarter/year (signals `Lakhs` vs `Crores` mismatch).
3. **Other Income / FX Inflation Trap:** Strip Other Income & non-operating FX gains to compute **Core EBITDA** separately from Reported EBITDA.
4. **IPO / QIP Proceeds Cash Trap:** Flag unutilized IPO/QIP proceeds held in bank FDs so they aren't confused with free operating cash flow or core operating interest income.
5. **Stock Splits & Bonus Issues Trap:** Keep multi-year comparisons in **₹ Crores** (Revenue, Core EBITDA, Owners' PAT) rather than unadjusted EPS.
6. **Implied Q4 Balancing Trap:** When Q4/FY Reg 33 is published, verify `Implied Q4 = FY − 9M` and tag `[DERIVED]` if not directly printed; flag any `[RESTATED]` comparative deltas.
