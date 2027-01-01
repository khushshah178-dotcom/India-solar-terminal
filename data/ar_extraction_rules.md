# Annual Report Deep Extraction Rules (Verbatim User Specification)

> This file is loaded directly by `ar_deep_extractor.py` on every Annual Report extraction run.
> All rules, tags, tiers, fields, tie-outs, trap checks, and missing-data fallbacks below are preserved verbatim.

## 1. System Rules (Anti-Hallucination & Pipeline Guardrails)
Enforce these rules on every extraction run:
1. Source Lock: Extract ONLY from the uploaded Annual Report PDF. Never fill missing values from memory or unprovided external filings (Q4 presentations, ALMM lists, credit ratings). If missing from the PDF, output [NR].
2. Citation Lock: Every extracted number, table, and red flag must store (Note #, PDF p. #) as provenance.
3. Table Lock: Confirm the table header explicitly says Consolidated (not Standalone) and record the original unit (₹ Lakhs, ₹ Crores, $ Millions) before converting. Standardize all financial outputs to ₹ Crores (1 Crore = 100 Lakhs) or $ Millions.
4. Multi-Pass Extraction (Recommended for 250–400 Page PDFs): Never ask an LLM to extract everything in one shot. Run 4 sequential passes (Pass 1: Metadata + Audit/CARO + Governance/Subsequent Events; Pass 2: Face P&L, BS, CF + Tie-outs; Pass 3: Footnotes—PPE/CWIP, WC, Debt, RPT, Warranty, Contingent, AOC-1, FX, PLI; Pass 4: Ops/Capacity/Order Book + BRSR + Synthesis).
5. Deterministic Math Rule: Extract raw line items only via AI/OCR. Compute all margins, ratios, working-capital days, and tie-out checks in Python/Excel formulas—never trust LLM mental arithmetic.
6. Completeness Rule: Never omit a requested field to save space. Always populate one of the standard tags below.

### Standard Data Tags
- `[SA]` — Standalone only (Consolidated financials do not exist or have no subsidiaries).
- `[NR]` — Not Reported in the Annual Report.
- `[EST]` — Analyst Estimate / Back-Calculated (must display exact formula).
- `[EXT]` — External Source Required/Used (Investor Pres., Earnings Call, Credit Rating, ALMM list—cite document + date).
- `[NA]` — Not Applicable to the company's business model.
- `[RESTATED]` — Prior-year comparative figure restated (capture both old and new value + reason).

## 2. Step 0: Document Metadata & Header Fields
Extract first before parsing financial tables:
- company_name, nse_ticker, bse_code, cin
- fiscal_year (e.g., FY26), period_start, period_end
- reporting_basis: Consolidated (or Standalone [SA] with stated reason)
- original_unit & standardized_unit (₹ Crores / $ Millions)
- sub_sector_tag: Module Manufacturer | Integrated Cell+Module | Wafer/Ingot | Solar Glass/EVA/Component | EPC Contractor | IPP / Developer | Mixed
- face_value_per_share, basic_shares_count, diluted_shares_count, prior_year_restatement_flag
- subsequent_events (Events after the reporting period note — commissions, QIPs, fires, tariffs, big orders after March 31)
- [ADDITIVE] tax_regime_note (e.g. Sec 115BAB 15% vs 25.17% vs MAT / deferred tax reversal)
- [ADDITIVE] reclassification_note (prior-year line-item regroupings even without formal restatement)

## 3. Extraction Schema (Ordered by Importance)

### TIER 1 — VERY CRITICAL (Thesis Makers & Red Flags)
#### 1.1 Independent Auditor’s Report & CARO
- Keywords: Independent Auditor, Key Audit Matters, Emphasis of Matter, CARO, Annexure A
- Fields: opinion_type (Unmodified / Qualified / Adverse / Disclaimer), auditor_firm_name, auditor_tenure_or_resignation, emphasis_of_matter_text, key_audit_matters[] (specifically flag: inventory valuation, EPC PoC revenue recognition, warranty provisions, CWIP/goodwill impairment).
- CARO Clauses (Standalone level — standard Indian rule):
  - clause_i_ppe_inventory_records, clause_iii_related_party_loans_guarantees, clause_vii_statutory_dues_delay_gt_6m (GST/PF/TDS/Income Tax), clause_ix_loan_defaults_or_short_term_misuse, clause_xi_fraud_reported.

#### 1.2 Capacity, Technology, Market Mix & Order Book
- Keywords: GW, MW, Nameplate, Installed capacity, TOPCon, Mono-PERC, HJT, DCR, ALMM, Export, Order book
- Fields (for FY-1, FY, and Target/Guidance):
  - Capacity by stage (GW/MW): module, cell, wafer, ingot — split strictly into operational, trial_run_or_commissioned, under_construction. (Never include unbuilt MOUs.)
  - production_volume_mwp, sales_volume_mwp
  - tech_mix_pct: mono_perc, topcon, hjt, back_contact, other
  - market_mix_pct (by revenue & MW): domestic_dcr, domestic_non_dcr, exports_us_eu_row, captive_group_ipp
  - order_book_value, order_book_gw, order_book_mix, execution_timeline_months, pricing_clause (fixed_price vs pass_through)

#### 1.3 Consolidated Cash Flow Statement
- Keywords: Statement of Cash Flows, Operating activities, Purchase of property
- Fields (3 years if available):
  - pbt, da_adjustment, finance_cost_adj, interest_dividend_income_adj, unrealized_fx_adj, impairment_provisions_adj
  - op_profit_before_wc
  - wc_inventories, wc_trade_receivables, wc_other_assets, wc_trade_payables, wc_other_liabilities_and_contract_liabilities
  - income_taxes_paid, cfo
  - capex_ppe_cwip_advances, proceeds_from_ppe_sale, net_investments_purchased_sold, cfi
  - interest_paid (sits in Financing under Ind AS), debt_proceeds, debt_repayments, lease_payments, equity_issued_ipo_qip_warrants, dividends_paid, cff
  - net_change_in_cash, opening_cash, closing_cash

#### 1.4 Contingent Liabilities, Commitments & Warranty Provisions
- Keywords: Contingent liabilities, Commitments, Warranty, Guarantees, Liquidated damages, AD/CVD
- Fields:
  - tax_gst_customs_claims, commercial_legal_claims, corporate_bank_guarantees_given, capital_commitments_unexecuted, tariff_ad_cvd_disputes
  - Warranty Provision Roll-Forward Table: opening_balance, additions_charged_to_pl, utilized, reversals, closing_balance, warranty_policy_years

#### 1.5 Related Party Transactions (RPT)
- Keywords: Related party, Ind AS 24, Key Managerial Personnel, Enterprises over which
- Fields: rpt_sales_total, rpt_purchases_total, rpt_leases_services, rpt_loans_advances_given, rpt_guarantees_given, rpt_closing_receivables, rpt_closing_payables, top_rpt_entities[]

### TIER 2 — MOST IMPORTANT (3-Statement Model & Unit Economics)
#### 2.1 Profit & Loss Statement + Footnote Splits
- Keywords: Statement of Profit and Loss, Revenue from operations, Other income, Cost of materials consumed, Other expenses, Finance costs
- Fields:
  - revenue_products (modules/cells), revenue_services (EPC/O&M), revenue_power (IPP), revenue_scrap_other, revenue_pli_export_incentives, total_revenue_from_ops
  - other_income_recurring (FD interest), other_income_oneoff (FX gain, liability write-back, asset sale, MTM), total_other_income
  - cost_of_materials_consumed, purchase_of_stock_in_trade, change_in_inventory_fg_wip -> sum = total_material_cost
  - employee_benefits_expense (note ESOP cost if split)
  - Other Expenses Footnote: power_and_fuel, freight_and_logistics, warranty_expense, repairs_maintenance, legal_professional, bad_debts_ecl, net_fx_loss, csr_expense, misc_unitemized_expense, total_other_expenses
  - reported_ebitda_if_stated, depreciation_amortization, plant_machinery_useful_life_years
  - Finance Costs Footnote: interest_term_wc_loans, interest_lease_liabilities, lc_bg_bank_charges, borrowing_cost_capitalized, total_finance_cost
  - exceptional_items, pbt, current_tax, deferred_tax, total_tax, pat_total, pat_attributable_to_owners, nci_pat, oci_total, basic_eps, diluted_eps

#### 2.2 Balance Sheet Face + PPE / CWIP Footnotes
- Keywords: Balance Sheet, Property, Plant and Equipment, Capital work-in-progress, Ageing schedule
- Fields:
  - ppe_gross_block, accumulated_depreciation, ppe_net_block (Land, Building, Plant & Machinery), rou_assets_ind_as_116, intangible_assets_goodwill, deferred_tax_assets_net
  - cwip_total, cwip_lt_1y, cwip_1_2y, cwip_2_3y, cwip_gt_3y, cwip_overdue_or_overbudget_projects[]
  - equity_share_capital, other_equity, total_equity_owners, non_controlling_interest, total_current_assets, total_current_liabilities, total_liabilities, total_assets

#### 2.3 Working Capital Notes
- Keywords: Inventories, Trade receivables, Cash and cash equivalents, Other bank balances, Trade payables, Contract liabilities
- Fields:
  - Inventories: raw_materials, wip, finished_goods, goods_in_transit, stores_spares, inventory_nrv_write_down, total_inventory
  - Trade Receivables: gross_receivables, ecl_loss_allowance, net_receivables, aging: lt_6m, 6m_1y, 1_2y, 2_3y, gt_3y
  - Cash & Investments: cash_and_cash_equivalents, current_liquid_investments, restricted_margin_money_fds (separate from Free Cash!)
  - Other Current Assets: unbilled_revenue, advances_to_suppliers, gst_input_credit, pli_subsidy_receivable
  - Trade Payables: msme_total, msme_overdue_gt_45d (Sec 43B(h) tax risk), others_payables, acceptances_buyers_credit, total_trade_payables
  - Contract Liabilities: customer_advances

#### 2.4 Borrowings, Debt-Like Items & Liquidity
- Keywords: Borrowings, Lease liabilities, Current maturities, Maturity profile, Loan covenants, Buyer's credit
- Fields: lt_borrowings_non_current, st_borrowings_incl_cmltd, lease_liabilities_total, acceptances_hidden_debt, maturity_lt_1y, maturity_1_3y, maturity_gt_3y, covenant_breach_flag, assets_pledged_as_security

#### 2.5 Government Policy, Grants & PLI
- Keywords: Government grant, PLI, Production Linked, Deferred government, ALMM, ALCM, BCD
- Fields: pli_booked_in_pl, pli_cash_received, deferred_grant_balance, grant_accounting_method (reduces_ppe vs deferred_income), almm_alcm_approved_gw, almm_pending_gw

### TIER 3 — IMPORTANT (Governance, Subsidiaries & Long-Term Moat)
- 3.1 Segment & Subsidiary Data (Segment information, Ind AS 108, AOC-1): Segment Revenue/EBIT/Assets/Capex (Manufacturing, EPC, IPP, O&M); Geographic revenue (India, US, EU, RoW); Form AOC-1 per subsidiary/JV (name, ownership_pct, revenue, pat, debt, net_worth).
- 3.2 Shareholding, Pledge & Dilution (Shareholding pattern, Pledged, Encumbered, Warrants, ESOP, QIP): promoter_holding_pct (YoY delta), promoter_pledge_pct, fii_pct, dii_pct, public_pct, pending_esops_warrants_ccds_qip.
- 3.3 Board, KMP Churn & Pay (Key Managerial Personnel, Resignation, Median remuneration): Resignations of CFO/CS/CTO/Plant Head/Independent Directors (last 18 months, date + reason); md_promoter_pay_growth_pct vs median_employee_pay_growth_pct vs pat_growth_pct.
- 3.4 Concentration & FX Risk (Major customers, 10%, Foreign currency risk, Unhedged): Count & combined % of customers >10% of revenue; China/SE Asia RM import dependency; net unhedged USD/CNY exposure + PBT sensitivity to 1%/5% INR move.
- 3.5 Technology & R&D (Technology absorption, Research and Development, Efficiency): rd_capex, rd_opex, cell_efficiency_pct, bifaciality, wattage_class, yield_scrap_rate.
- 3.6 Targeted BRSR (BRSR, Water intensity, Energy intensity, LTIFR, Turnover rate, Traceability): Only mandatory for top 1,000 Indian listed firms by market cap (else [NA]). Pull: water_intensity, energy_intensity, attrition_pct, ltifr, uflpa_traceability_disclosure.

### TIER 4 — LOW PRIORITY (Skim Only)
- 5_year_summary_table (front pages)
- chairman_ceo_timeline_slips (compare promised vs. actual commissioning dates)
- csr_unspent_or_promoter_trust
- agm_special_business_items (dilution, borrowing-limit hikes, RPT approvals)

### SUB-SECTOR ADD-ONS
- If EPC Contractor: unbilled_revenue_contract_assets, retention_money, liquidated_damages_ld, bg_limit_utilization_pct
- If IPP / Developer: cuf_plf_pct_actual_vs_p50_p90, weighted_avg_ppa_tariff, ppa_counterparty_mix (SECI/NTPC vs State DISCOMs vs C&I), decommissioning_provision, non_recourse_spv_debt_vs_holdco_debt, dscr

## 4. Exact Backend Formulas (Compute in Python/Excel, Not AI)
- Core EBITDA = total_revenue_from_ops − total_material_cost − employee_benefits_expense − total_other_expenses (excl. Other Income & Exceptional Items)
- Gross Margin (%) = (total_revenue_from_ops − total_material_cost) ÷ total_revenue_from_ops × 100
- EBITDA Margin (%) = Core EBITDA ÷ total_revenue_from_ops × 100
- Realization per Wp = module_revenue ÷ module_sales_volume_wp
- EBITDA per Wp = Core EBITDA ÷ total_sales_volume_wp
- Capacity Utilization (%) = production_mwp ÷ average_operational_capacity_mwp × 100
- Capex per GW = (incremental_ppe + cwip_addition) ÷ new_gw_added
- Warranty Provision (%) = warranty_additions_pl ÷ total_revenue_from_ops × 100
- RPT Sales (%) = rpt_sales_total ÷ total_revenue_from_ops × 100
- CFO / EBITDA (%) = cfo ÷ Core EBITDA × 100
- Free Cash Flow (FCF) = cfo − capex_ppe_cwip_advances
- Free Cash = cash_and_cash_equivalents + current_liquid_investments (exclude restricted margin money FDs)
- Gross Debt (True) = lt_borrowings_non_current + st_borrowings_incl_cmltd + lease_liabilities_total + acceptances_hidden_debt
- True Net Debt = Gross Debt (True) − Free Cash
- Net Debt / EBITDA = True Net Debt ÷ Core EBITDA
- Interest Coverage = EBIT ÷ (total_finance_cost + borrowing_cost_capitalized)
- Effective Cost of Debt (%) = (total_finance_cost + borrowing_cost_capitalized) ÷ avg_gross_debt × 100
- Effective Tax Rate (%) = total_tax ÷ pbt × 100
- DSO = (avg_net_receivables ÷ total_revenue_from_ops) × 365
- DIO = (avg_total_inventory ÷ total_material_cost) × 365
- DPO = (avg_total_trade_payables ÷ total_material_cost) × 365
- Cash Conversion Cycle (CCC) = DSO + DIO − DPO
- Current Ratio = total_current_assets ÷ total_current_liabilities
- Asset Turnover = total_revenue_from_ops ÷ avg_ppe_net_block
- Capital Employed = total_equity_owners + non_controlling_interest + Gross Debt (True) − Free Cash
- RoCE (%) = EBIT ÷ avg_capital_employed × 100 (also compute excluding CWIP)
- RoE (%) = pat_attributable_to_owners ÷ avg_total_equity_owners × 100
- Enterprise Value (EV) = current_market_cap + True Net Debt + non_controlling_interest + preferred_stock

## 5. Automated Validation Rules (3 Mandatory Tie-Outs + 6 Traps)
### 3 Tie-Out Checks (Print Exact Diff — Target 0.00)
1. total_assets − (total_equity_owners + non_controlling_interest + total_liabilities) = 0
2. cf_closing_cash − bs_cash_and_cash_equivalents = 0 (excluding restricted FDs in Other Bank Balances)
3. debt_schedule_total − (lt_borrowings + st_borrowings_incl_cmltd) = 0 (keep Acceptances/Leases in separate reconciliation rows)

### 6 Automated Trap Checks
1. NCI Trap: Always use pat_attributable_to_owners for EPS/RoE/P&E when subsidiaries are <100% owned.
2. CMLTD Double-Count: Ensure Current Maturities of Long-Term Debt are counted once, never in both LT and ST debt.
3. MSME Sec 43B(h): Flag msme_overdue_gt_45d > 0 (tax disallowance risk).
4. Ind AS 116 Leases: Confirm lease_liabilities_total is included in Gross Debt (since rent is shifted into D&A + Interest).
5. Subsequent Events: Always extract post-year-end commissions, QIPs, fires, or tariffs.
6. OCI & Cash Flow Sign Check: Asset increase = negative (cash out); Liability increase = positive (cash in). Retained Earnings gap vs. PAT − Dividends is normally OCI or ESOP/QIP reserves.

## 6. Missing-Data Fallback Rules
- Consolidated financials: Use Standalone only if no subsidiaries/JVs exist; flag if omitted -> `Consolidated not published; no active subsidiaries — Standalone used [SA].`
- Prior-year restatement: Store both original & restated values + reason -> `FY-1 restated due to [reason] [RESTATED].`
- CARO on Consolidated: Pull from Standalone CARO (standard Ind AS rule) -> `CARO verified at Standalone level.`
- Effective GW / MW sold / ₹/Wp: Mark [NR] in PDF-only run; optionally pull [EXT] from Investor Pres./Earnings Call -> `MW sold [NR — check external source].`
- Tech / DCR / Order book: Use Ind AS 108 Geo Note for Exports; mark rest [NR] or [EXT] -> `Exports = X% (Geo Note). DCR split [NR].`
- Warranty movement table: Check Accounting Policies for expensed-as-incurred vs. accrued -> `Movement table [NR]; expensed as incurred.`
- Misc. Other Expenses >20%: Flag un-itemized share as transparency warning -> `Un-itemized 'Misc. Expenses' = X% [NR].`
- Capitalized interest / Acceptances / PLI cash: Cross-check CWIP note, Ind AS 107 Liquidity note, Other Current Assets -> `Not separately disclosed [NR].`
- AOC-1 / BRSR: Mark [NA] if no subsidiaries (AOC-1) or outside top 1,000 mkt cap (BRSR) -> `Not applicable [NA].`

## 7. Required 5-Tab / 5-Page Output Format
1. Tab 1 — Executive Summary & Scorecard: Metadata/Data Basis header, 3–5 bullet takeaways, and Green / Amber / Red status across Audit, Cash Flow/WC, Capacity/Tech, Debt, and Governance/RPT.
2. Tab 2 — Financials, Ratios & Tie-Outs: 3-year P&L, Balance Sheet, Cash Flow, Core EBITDA bridge, all Section 4 ratios, and the 3 printed Tie-Out checks.
3. Tab 3 — Solar Operational Dashboard: Capacity by stage, Tech mix, DCR/Non-DCR/Export mix, Realization/Wp, EBITDA/Wp, Capex/GW, Order Book, Sub-sector add-ons.
4. Tab 4 — Red Flags, Footnotes & Missing Data Log: Every [NR]/[SA]/[EST]/[RESTATED] item, CARO/KAM remarks, RPT table, Contingent Liabilities, Warranty roll-forward, CWIP aging, AOC-1, KMP churn, Trap checks.
5. Tab 5 — Management Questions: Auto-generate 5–7 sharp earnings-call questions directly from every critical [NR] gap and red flag.

Core Principle: If a solar company omits a critical metric that peers openly disclose (MW sold, CWIP commissioning date, DCR mix), treat the omission itself as a Red Flag—surface it in Tab 4, never bury it.
