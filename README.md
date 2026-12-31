# India Solar Intelligence Terminal (Complete v1)

End-to-end Indian solar sector research platform with:
- **Daily 4:25 PM IST automated market tracking** (`update_prices.py` + GitHub Actions) for **22 verified NSE/BSE solar & grid stocks**
- **Custom Equal-Weight India Solar Index vs. Nifty 500**, breadth (`>50/200-DMA`), 52W drawdown, and deterministic **Desk Alert Feed**
- **Value Chain & GW Capacity Map** + editable **India Overcapacity vs. Demand Bridge (FY25–FY29E)**
- **Global Input Prices, India/US Policy Radar & Interactive EBITDA Sensitivity Simulator**
- **Stateful Belief-Revision Pipeline** (`ingest_event.py`): reads concalls/Reg 33 PDFs, updates `thesis_memory.json`, logs stance shifts & guidance
- **Permanent Solar Research Paper Memory** (`memory_store.py` SQLite FTS5 + `data/research_claims.json`): indexes solar papers once and automatically recalls & checks their claims against every future filing
- **Multi-Agent IC Debate** (`ic_debate.py`): Bull Analyst vs. Bear/Forensic Analyst vs. CIO Synthesizer + citation-locked Grounded Copilot

## Deploy in 3 Steps (₹0/month)
1. Push this folder to a new GitHub repo (e.g., `india-solar-terminal`).
2. Run **Actions → Daily Solar Market Update → Run workflow** once (or `python update_prices.py` locally) to generate `data/prices_daily.json` and `data/desk_alerts.json`.
3. Connect the repo to **Streamlit Community Cloud** (main file `app.py`) and add `GEMINI_API_KEY = "your-key"` in **App Settings → Secrets** (optional: you can also paste your key in the sidebar).

## File Layout
- `app.py` — 6-tab institutional Streamlit UI
- `update_prices.py` — Daily weekday market & alert engine
- `memory_store.py` — Permanent SQLite + FTS5 document search index
- `ingest_event.py` — Concall/Reg 33 + solar research paper ingestion & belief revision
- `ic_debate.py` — Grounded Copilot + Bull/Bear/CIO debate engine
- `.github/workflows/daily_update.yml` — Mon–Fri 4:25 PM IST cron job
- `data/` — `companies.json`, `capacity_gw.json`, `demand_supply_bridge.json`, `input_prices.csv`, `policy_events.json`, `forensics.json`, `thesis_memory.json`, `research_claims.json`
