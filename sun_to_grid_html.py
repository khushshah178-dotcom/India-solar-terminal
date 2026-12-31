"""
Interactive Animated Sun-to-Grid Value Chain Diagram (SVG + JS)
Clean Light Institutional Research Desk Theme
Rendered inside Streamlit via streamlit.components.v1.html.
"""

SUN_TO_GRID_HTML = """<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8" />
<style>
  * { box-sizing: border-box; font-family: 'Inter', system-ui, -apple-system, sans-serif; }
  body { margin: 0; padding: 0; background: #f8fafc; color: #0f172a; }
  .wrap { background: #ffffff; border: 1px solid #cbd5e1; border-radius: 12px; padding: 14px 16px; box-shadow: 0 1px 3px rgba(15,23,42,0.06); }
  .hdr { display: flex; justify-content: space-between; align-items: center; gap: 8px; flex-wrap: wrap; margin-bottom: 10px; }
  .hdr h3 { margin: 0; font-size: 14px; font-weight: 700; color: #0f172a; }
  .hint { font-size: 11px; color: #475569; }
  svg { width: 100%; height: auto; display: block; border-radius: 10px; background: linear-gradient(135deg, #fffbeb 0%, #f0f9ff 55%, #f8fafc 100%); border: 1px solid #e2e8f0; }
  .node { cursor: pointer; transition: filter 0.15s ease; }
  .node:hover { filter: drop-shadow(0 2px 5px rgba(2,132,199,0.28)); }
  .node.active rect, .node.active circle { stroke: #0284c7 !important; stroke-width: 2.8 !important; }
  .flow-dc { stroke-dasharray: 7 7; animation: dash 1.2s linear infinite; }
  .flow-ac { stroke-dasharray: 10 6; animation: dash 0.9s linear infinite; }
  .ray { stroke-dasharray: 4 5; animation: rays 1.4s linear infinite; }
  @keyframes dash { to { stroke-dashoffset: -28; } }
  @keyframes rays { to { stroke-dashoffset: -18; } }
  .pulse { animation: pulse 2.2s ease-in-out infinite; transform-origin: 62px 76px; }
  @keyframes pulse { 0%,100% { transform: scale(1); opacity: 0.25; } 50% { transform: scale(1.1); opacity: 0.42; } }
  .subchain { display: none; margin-top: 10px; padding: 10px 12px; background: #fffbeb; border: 1px solid #fcd34d; border-radius: 10px; }
  .subchain.open { display: block; }
  .sub-title { font-size: 11px; font-weight: 700; color: #b45309; text-transform: uppercase; letter-spacing: 0.5px; margin-bottom: 8px; display: flex; justify-content: space-between; align-items: center; }
  .sub-row { display: flex; align-items: center; gap: 6px; overflow-x: auto; padding-bottom: 2px; }
  .sub-btn { flex: 1; min-width: 102px; background: #ffffff; border: 1px solid #fbbf24; border-radius: 8px; padding: 7px 6px; text-align: center; cursor: pointer; color: #0f172a; font-size: 11px; font-weight: 600; transition: 0.15s; }
  .sub-btn:hover, .sub-btn.active { border-color: #b45309; background: #fef3c7; color: #78350f; }
  .sub-arrow { color: #d97706; font-size: 14px; font-weight: 700; }
  .detail { margin-top: 10px; background: #f8fafc; border: 1px solid #cbd5e1; border-left: 4px solid #0284c7; border-radius: 10px; padding: 12px 14px; display: grid; grid-template-columns: 1.45fr 1fr; gap: 14px; }
  .detail h4 { margin: 0 0 4px 0; font-size: 13.5px; color: #0f172a; font-weight: 700; }
  .detail p { margin: 0; font-size: 12px; line-height: 1.5; color: #334155; }
  .kv { font-size: 11.5px; color: #475569; margin-bottom: 4px; }
  .kv b { color: #0f172a; }
  .badge { display: inline-block; padding: 2px 7px; border-radius: 999px; font-size: 10px; font-weight: 600; background: #e0f2fe; color: #0369a1; border: 1px solid #bae6fd; margin: 2px 3px 0 0; }
  .toggle-btn { background: #ffffff; color: #92400e; border: 1px solid #f59e0b; border-radius: 6px; padding: 3px 8px; font-size: 10px; cursor: pointer; font-weight: 600; }
</style>
</head>
<body>
<div class="wrap">
  <div class="hdr">
    <h3>Animated Sun-to-Grid Solar Value Chain</h3>
    <span class="hint">Click any node for plain-English economics &bull; Click <b>Solar Panel</b> to zoom into factory chain</span>
  </div>

  <svg viewBox="0 0 1040 202" xmlns="http://www.w3.org/2000/svg">
    <g class="node" id="n-sun" onclick="selectNode('sun')">
      <circle class="pulse" cx="62" cy="76" r="28" fill="#f59e0b"/>
      <circle cx="62" cy="76" r="18" fill="#fbbf24" stroke="#d97706" stroke-width="1.8"/>
      <text x="62" y="122" text-anchor="middle" fill="#92400e" font-size="11" font-weight="700">Sunlight</text>
      <text x="62" y="136" text-anchor="middle" fill="#64748b" font-size="9.5">Photons (Free)</text>
    </g>

    <line class="ray" x1="88" y1="76" x2="146" y2="76" stroke="#d97706" stroke-width="2.2"/>
    <line class="ray" x1="84" y1="62" x2="146" y2="68" stroke="#f59e0b" stroke-width="1.6"/>
    <line class="ray" x1="84" y1="90" x2="146" y2="84" stroke="#f59e0b" stroke-width="1.6"/>

    <g class="node active" id="n-panel" onclick="selectNode('panel', true)">
      <rect x="148" y="42" width="128" height="68" rx="8" fill="#0369a1" stroke="#f59e0b" stroke-width="2.2"/>
      <line x1="190" y1="42" x2="190" y2="110" stroke="#7dd3fc" stroke-width="1" opacity="0.65"/>
      <line x1="232" y1="42" x2="232" y2="110" stroke="#7dd3fc" stroke-width="1" opacity="0.65"/>
      <line x1="148" y1="76" x2="276" y2="76" stroke="#7dd3fc" stroke-width="1" opacity="0.65"/>
      <text x="212" y="68" text-anchor="middle" fill="#ffffff" font-size="11.5" font-weight="700">Solar Panel</text>
      <text x="212" y="88" text-anchor="middle" fill="#fef3c7" font-size="9.5">Click to Zoom Chain</text>
      <text x="212" y="128" text-anchor="middle" fill="#334155" font-size="10" font-weight="600">Makes DC Power</text>
    </g>

    <line class="flow-dc" x1="276" y1="76" x2="338" y2="76" stroke="#0284c7" stroke-width="3"/>
    <text x="307" y="67" text-anchor="middle" fill="#0369a1" font-size="9.5" font-weight="700">DC</text>

    <g class="node" id="n-inverter" onclick="selectNode('inverter')">
      <rect x="340" y="46" width="112" height="60" rx="8" fill="#ffffff" stroke="#0284c7" stroke-width="1.8"/>
      <text x="396" y="72" text-anchor="middle" fill="#0f172a" font-size="11" font-weight="700">Inverter</text>
      <text x="396" y="88" text-anchor="middle" fill="#0284c7" font-size="9.5" font-weight="600">DC &rarr; AC</text>
      <text x="396" y="124" text-anchor="middle" fill="#64748b" font-size="9.5">BOS / Electronics</text>
    </g>

    <line class="flow-ac" x1="452" y1="76" x2="514" y2="76" stroke="#16a34a" stroke-width="3"/>
    <text x="483" y="67" text-anchor="middle" fill="#15803d" font-size="9.5" font-weight="700">AC</text>

    <g class="node" id="n-transformer" onclick="selectNode('transformer')">
      <rect x="516" y="46" width="116" height="60" rx="8" fill="#ffffff" stroke="#64748b" stroke-width="1.8"/>
      <text x="574" y="72" text-anchor="middle" fill="#0f172a" font-size="11" font-weight="700">Transformer</text>
      <text x="574" y="88" text-anchor="middle" fill="#6d28d9" font-size="9.5" font-weight="600">Step-Up Voltage</text>
      <text x="574" y="124" text-anchor="middle" fill="#64748b" font-size="9.5">Grid Equipment</text>
    </g>

    <line class="flow-ac" x1="632" y1="76" x2="692" y2="76" stroke="#16a34a" stroke-width="3"/>

    <g class="node" id="n-grid" onclick="selectNode('grid')">
      <rect x="694" y="46" width="112" height="60" rx="8" fill="#ffffff" stroke="#16a34a" stroke-width="1.8"/>
      <text x="750" y="72" text-anchor="middle" fill="#0f172a" font-size="11" font-weight="700">Power Grid</text>
      <text x="750" y="88" text-anchor="middle" fill="#15803d" font-size="9.5" font-weight="600">Transmission</text>
      <text x="750" y="124" text-anchor="middle" fill="#64748b" font-size="9.5">Evacuation Hub</text>
    </g>

    <line class="flow-ac" x1="806" y1="62" x2="862" y2="48" stroke="#16a34a" stroke-width="2.2"/>
    <line class="flow-ac" x1="806" y1="90" x2="862" y2="104" stroke="#16a34a" stroke-width="2.2"/>

    <g class="node" id="n-load" onclick="selectNode('load')">
      <rect x="864" y="22" width="152" height="48" rx="8" fill="#dcfce7" stroke="#16a34a" stroke-width="1.6"/>
      <text x="940" y="43" text-anchor="middle" fill="#14532d" font-size="10.5" font-weight="700">Homes &amp; Factories</text>
      <text x="940" y="58" text-anchor="middle" fill="#166534" font-size="9">Power Demand</text>
    </g>

    <g class="node" id="n-bess" onclick="selectNode('bess')">
      <rect x="864" y="84" width="152" height="48" rx="8" fill="#e0e7ff" stroke="#4f46e5" stroke-width="1.6"/>
      <text x="940" y="105" text-anchor="middle" fill="#312e81" font-size="10.5" font-weight="700">BESS (Batteries)</text>
      <text x="940" y="120" text-anchor="middle" fill="#4338ca" font-size="9">Store Day &rarr; Night</text>
    </g>

    <g class="node" id="n-epc" onclick="selectNode('epc')">
      <rect x="255" y="148" width="230" height="40" rx="8" fill="#fef3c7" stroke="#d97706" stroke-width="1.4" stroke-dasharray="4 2"/>
      <text x="370" y="166" text-anchor="middle" fill="#92400e" font-size="10.5" font-weight="700">Solar EPC Builders (Turnkey)</text>
      <text x="370" y="179" text-anchor="middle" fill="#78350f" font-size="9">Builds the entire plant for developers</text>
    </g>

    <g class="node" id="n-ipp" onclick="selectNode('ipp')">
      <rect x="520" y="148" width="250" height="40" rx="8" fill="#e0f2fe" stroke="#0284c7" stroke-width="1.4" stroke-dasharray="4 2"/>
      <text x="645" y="166" text-anchor="middle" fill="#0c4a6e" font-size="10.5" font-weight="700">IPP / Developers (Plant Owners)</text>
      <text x="645" y="179" text-anchor="middle" fill="#0369a1" font-size="9">Owns plant &amp; sells power 25 yrs (PPA)</text>
    </g>
  </svg>

  <div class="subchain open" id="subchain">
    <div class="sub-title">
      <span>Inside the Solar Panel Factory Chain (Click any stage)</span>
      <button class="toggle-btn" onclick="toggleSub()">Hide / Show</button>
    </div>
    <div class="sub-row">
      <div class="sub-btn" id="s-quartz" onclick="selectNode('quartz')">1. Quartz / Sand</div><span class="sub-arrow">&rarr;</span>
      <div class="sub-btn" id="s-poly" onclick="selectNode('poly')">2. Polysilicon</div><span class="sub-arrow">&rarr;</span>
      <div class="sub-btn" id="s-ingot" onclick="selectNode('ingot')">3. Ingot</div><span class="sub-arrow">&rarr;</span>
      <div class="sub-btn" id="s-wafer" onclick="selectNode('wafer')">4. Wafer</div><span class="sub-arrow">&rarr;</span>
      <div class="sub-btn" id="s-cell" onclick="selectNode('cell')">5. Solar Cell</div><span class="sub-arrow">&rarr;</span>
      <div class="sub-btn" id="s-module" onclick="selectNode('module')">6. Solar Module</div>
    </div>
  </div>

  <div class="detail" id="detail-box"></div>
</div>

<script>
const INFO = {
  sun: { title: "Sunlight (Free Fuel)", plain: "Photons hit silicon atoms inside a solar panel and knock electrons loose — creating electricity with zero fuel cost and no moving parts.", money: "Free input. India's high solar irradiation (~250–300 sunny days/yr) gives lower LCOE than new coal.", margin: "N/A (Fuel Cost = ₹0)", bottleneck: "Daytime-only generation (needs BESS or wind-solar hybrid FDRE for night demand).", tickers: ["Sector Driver"] },
  panel: { title: "Solar Panel (Module) — Click stages above to zoom in", plain: "The big glass rectangle on rooftops and desert solar parks. Inside are 60–144 solar cells wired together and sealed in glass, EVA film, and an aluminum frame.", money: "Sells completed panels (₹/W) to EPC builders, rooftop installers, and export buyers.", margin: "10–20% EBITDA (higher for US/DCR)", bottleneck: "High India module capacity (~100+ GW) creates overcapacity risk; real moat is backward integration into Cells & Wafers.", tickers: ["WAAREEENER", "PREMIERENE", "EMMVEE", "VIKRAMSOLR", "SAATVIKGL", "ALPEXSOLAR", "INA.BO", "SOLEX"] },
  quartz: { title: "1. Quartz / Sand (Metallurgical Silicon)", plain: "High-purity quartz rock is melted with carbon in furnaces to make 98–99% pure metallurgical silicon — the raw starting ingredient for every solar panel.", money: "Commodity mining & smelting (sold per tonne).", margin: "Cyclical commodity margin", bottleneck: "Very limited solar-grade refining inside India; mostly imported upstream.", tickers: ["Upstream Commodity"] },
  poly: { title: "2. Polysilicon (Ultra-Pure Silicon)", plain: "Metallurgical silicon is chemically purified to 99.9999999% (9N–11N) purity so electrons flow freely with minimal energy loss.", money: "Sold in $/kg to ingot makers. Huge swings (~$22.7/kg in early 2023 to ~$5.39/kg in Dec 2026).", margin: "Cyclical / Low-Mid (oversupplied globally)", bottleneck: "Almost 0 operating Indian capacity today — heavily China-dominated.", tickers: ["Import Reliant (China)"] },
  ingot: { title: "3. Ingot (Silicon Crystal Cylinder)", plain: "Polysilicon is melted and slowly pulled into a single-crystal cylinder so electricity flows cleanly in one direction.", money: "Converts $/kg polysilicon into monocrystalline ingots.", margin: "10–20% (integrated)", bottleneck: "Only ~2 GW operating in India (2026); ~100 GW announced ahead of conditional ALMM List-III (Jun 2028).", tickers: ["WAAREEENER (UC)", "PREMIERENE (Plan)", "EMMVEE (Plan)", "VIKRAMSOLR (Plan)", "SAATVIKGL (Plan)"] },
  wafer: { title: "4. Wafer (Paper-Thin Silicon Slices)", plain: "Diamond-wire saws slice the ingot into ultra-thin squares thinner than a fingernail. India imported ~38 GW of wafers from China in FY25–26.", money: "Sold as $/wafer to solar cell factories.", margin: "10–20% (protected if ALMM List-III kicks in)", bottleneck: "KEY upcoming frontier — ALMM List-III target Jun 1, 2028 requires ≥3 independent units & ≥15 GW.", tickers: ["WAAREEENER (UC)", "PREMIERENE (Plan)", "VIKRAMSOLR (Plan)"] },
  cell: { title: "5. Solar Cell (The Electricity Brain)", plain: "The magic layer that turns sunlight into electricity. Wafers are coated with special layers and silver paste lines (PERC / TOPCon) to trap photons.", money: "Sold in $/W or ₹/W. Protected by ALMM List-II (Jun 2026) and 27.5% customs duty (BCD+AIDC).", margin: "18–30% EBITDA (KEY MOAT)", bottleneck: "BIGGEST India bottleneck today (~49 GW ALMM List-II vs 200+ GW modules).", tickers: ["PREMIERENE", "WAAREEENER", "EMMVEE", "WEBELSOLAR", "VIKRAMSOLR (UC)", "SAATVIKGL (UC)", "ALPEXSOLAR (UC)"] },
  module: { title: "6. Solar Module (Finished Panel + Glass/EVA/Frame)", plain: "Cells are wired in strings, sandwiched between solar glass and EVA film, and framed in aluminum for 25+ years outdoors.", money: "Sold as finished ₹/W panels (DCR domestic-cell panels earn a premium).", margin: "10–20% EBITDA (Glass/Frames ADD helps ancillaries)", bottleneck: "Oversupplied assembly layer — utilization % and captive cell share decide winners vs losers.", tickers: ["WAAREEENER", "PREMIERENE", "VIKRAMSOLR", "EMMVEE", "SAATVIKGL", "ALPEXSOLAR", "INA.BO", "BORORENEW"] },
  inverter: { title: "Inverter & BOS (DC to AC Translator)", plain: "Solar panels produce DC (like a battery), but homes and the grid need AC. Inverters convert DC to AC safely.", money: "Sells inverters, pumps, cables, and mounting structures.", margin: "15–25%", bottleneck: "Growing localization; PM-KUSUM drives solar pump demand.", tickers: ["SHAKTIPUMP", "WAAREEENER (Plan)", "PREMIERENE (Plan)", "SAATVIKGL"] },
  transformer: { title: "Power Transformers (Voltage Booster)", plain: "To push electricity hundreds of kilometers without losing energy, transformers step up voltage for the highway grid.", money: "Custom power & distribution transformers (₹ Cr/MVA).", margin: "15–22%", bottleneck: "Severe global & domestic delivery lead times (multi-year order books).", tickers: ["TARIL", "CGPOWER"] },
  grid: { title: "Transmission Grid (Electricity Highway)", plain: "High-voltage towers and substations carry solar power from sunny parks to cities and factories across India.", money: "Regulated transmission tariffs & grid evacuation charges.", margin: "Regulated / Utility-like", bottleneck: "Substation delays cause curtailment risk for renewable plants.", tickers: ["TARIL", "CGPOWER"] },
  load: { title: "Homes, Factories & Farmers (End Demand)", plain: "Where electricity is used — residential rooftops (PM-Surya Ghar), C&I factories, data centers, and solar agri-pumps (PM-KUSUM).", money: "Pays ₹/kWh tariffs or buys rooftop kits (₹30k–₹78k subsidy).", margin: "Demand Anchor (44.6 GW solar added in FY25-26)", bottleneck: "DISCOM net-metering & subsidy disbursement pace.", tickers: ["PM-Surya Ghar", "PM-KUSUM", "C&I Open Access"] },
  bess: { title: "BESS — Battery Energy Storage Systems", plain: "Giant LFP battery containers that charge during sunny afternoons and discharge at night — solving solar's biggest weakness.", money: "Mfg sells GWh packs/containers; IPPs earn FDRE/peak-power tariffs on deployed MWh.", margin: "12–18% Mfg (emerging) | Fixed annuity for IPPs", bottleneck: "Execution lag: only 1.06 GWh commissioned under VGF vs 34–44 GWh target (Dec 2026).", tickers: ["WAAREEENER (5.15 GWh live)", "PREMIERENE (Plan)", "ADANIGREEN (10.1 GWh IPP)", "ACMESOLAR (5.2 GWh IPP)"] },
  epc: { title: "Solar EPC Builders (Turnkey Contractors)", plain: "Construction managers who buy panels, inverters, and steel, build the plant on time, and hand over keys to the developer.", money: "Turnkey contracts (₹ Cr/MW) + O&M fees.", margin: "5–19% EBITDA", bottleneck: "Working capital discipline, module price swings & grid delays.", tickers: ["WAAREERTL", "SWSOLAR", "ORIANA", "BONDADA", "SOLARWORLD"] },
  ipp: { title: "IPP / Renewable Developers (Long-Term Owners)", plain: "Raise debt/equity, own the solar + battery plant, and sell electricity under 25-year contracts (PPAs).", money: "Fixed ₹/kWh PPA tariffs over 25 years.", margin: "80–90% EBITDA (high D&A & interest)", bottleneck: "Cost of debt, CUF yield, grid curtailment & BESS execution.", tickers: ["ADANIGREEN", "NTPCGREEN", "ACMESOLAR", "KPIGREEN"] }
};

function selectNode(id, toggleIfPanel=false) {
  document.querySelectorAll('.node, .sub-btn').forEach(el => el.classList.remove('active'));
  const n = document.getElementById('n-' + id) || document.getElementById('s-' + id);
  if (n) n.classList.add('active');
  if (toggleIfPanel) document.getElementById('subchain').classList.add('open');
  const d = INFO[id] || INFO.panel;
  const tags = d.tickers.map(t => `<span class="badge">${t}</span>`).join('');
  document.getElementById('detail-box').innerHTML = `
    <div><h4>${d.title}</h4><p>${d.plain}</p></div>
    <div>
      <div class="kv"><b>How it makes money:</b> ${d.money}</div>
      <div class="kv"><b>Typical margin:</b> ${d.margin}</div>
      <div class="kv"><b>India bottleneck:</b> ${d.bottleneck}</div>
      <div>${tags}</div>
    </div>`;
}
function toggleSub() { document.getElementById('subchain').classList.toggle('open'); }
selectNode('panel');
</script>
</body>
</html>
"""
