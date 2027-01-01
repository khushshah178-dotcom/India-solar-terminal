"""
Interactive Animated Sun-to-Grid Solar Value Chain (v1.4)
Clean Light Institutional Theme with:
- Day / Night live animation toggle (shows BESS discharging at night!)
- Clickable mini-diagrams & visual breakdowns inside EVERY node:
  * Solar Panel (Quartz -> Poly -> Ingot -> Wafer -> Cell -> Module + ₹/W Cost Stack Bar)
  * Inverter (DC -> IGBT switching -> AC Sine Wave + String vs Central vs Micro)
  * Transformer (Copper Coil Step-Up Diagram + Side-by-side Inverter vs Transformer card)
  * Power Grid (Evacuation, 50 Hz Balancing & Curtailment Risk)
  * BESS (Day Charge / Night Discharge Loop + Cell -> Pack -> Container)
  * Solar EPC (6-Step Turnkey Build Lifecycle)
  * IPP / Developers (25-Year Debt + Equity -> PPA -> Cashflow Loop)
  * Homes & Factories (Rooftop, Agri-Pumps, C&I, Data Centers)
- Linked Indian listed tickers & typical margin bands on every node
"""

SUN_TO_GRID_HTML = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<style>
/* v195-focus-css */
.node-card, .svg-node { transition: opacity 180ms ease-out, transform 180ms ease-out; }
.detail-drawer, #detail-panel, .info-panel { transition: opacity 200ms ease-out, transform 200ms ease-out; }

  * { box-sizing: border-box; font-family: 'Inter', system-ui, -apple-system, sans-serif; }
  body { margin: 0; padding: 4px; background: transparent; color: #0f172a; }
  .wrap {
    background: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 12px;
    padding: 13px 15px 15px 15px;
    box-shadow: 0 1px 3px rgba(15,23,42,0.06);
  }
  .hdr { display: flex; justify-content: space-between; align-items: center; gap: 10px; margin-bottom: 9px; flex-wrap: wrap; }
  .hdr-title { font-size: 13.5px; font-weight: 700; color: #0f172a; }
  .hdr-sub { font-size: 11px; color: #475569; }
  .mode-btn {
    border: 1px solid #cbd5e1; background: #fef3c7; color: #92400e;
    border-radius: 999px; padding: 4px 12px; font-size: 11px; font-weight: 700;
    cursor: pointer; transition: all 0.2s;
  }
  .mode-btn.night { background: #1e293b; color: #f8fafc; border-color: #334155; }

  svg.main-svg {
    width: 100%; height: auto; display: block;
    background: #f8fafc; border-radius: 10px; border: 1px solid #e2e8f0;
    transition: background 0.35s ease;
  }
  svg.main-svg.night-bg { background: #0f172a; border-color: #334155; }

  .node { cursor: pointer; transition: transform 0.15s ease; }
  .node:hover rect { stroke-width: 2.5px; filter: drop-shadow(0 2px 5px rgba(2,132,199,0.22)); }
  .flow-line { stroke-dasharray: 8 6; animation: dash 1.1s linear infinite; }
  .flow-off { stroke-dasharray: 4 6; opacity: 0.2; animation: none; }
  @keyframes dash { to { stroke-dashoffset: -28; } }
  .sun-pulse { animation: pulse 2.4s ease-in-out infinite; transform-origin: 64px 86px; }
  @keyframes pulse { 0%,100% { transform: scale(1); opacity: 1; } 50% { transform: scale(1.07); opacity: 0.9; } }
  .badge { font-size: 9.5px; font-weight: 600; fill: #475569; }

  .detail-box {
    margin-top: 10px; background: #f8fafc; border: 1px solid #cbd5e1;
    border-left: 4px solid #0f172a; border-radius: 9px; padding: 12px 14px;
    display: grid; grid-template-columns: 1.35fr 1fr; gap: 14px;
  }
  .d-title { font-size: 13.5px; font-weight: 700; color: #0f172a; margin-bottom: 4px; }
  .d-desc { font-size: 11.8px; color: #334155; line-height: 1.48; margin-bottom: 8px; }
  .d-meta { font-size: 11.2px; color: #334155; line-height: 1.55; }
  .d-meta b { color: #0f172a; }
  .tk-pill {
    display: inline-block; background: #e0f2fe; color: #075985; border: 1px solid #7dd3fc;
    border-radius: 999px; padding: 1px 7px; font-size: 10px; font-weight: 700; margin: 2px 3px 0 0;
  }

  /* Mini visual box inside detail drawer */
  .mini-vis {
    background: #ffffff; border: 1px solid #e2e8f0; border-radius: 8px;
    padding: 9px 11px; margin-top: 6px;
  }
  .mini-lbl { font-size: 10px; font-weight: 700; color: #475569; text-transform: uppercase; letter-spacing: 0.4px; margin-bottom: 6px; }
  .cost-bar { display: flex; height: 22px; border-radius: 6px; overflow: hidden; border: 1px solid #cbd5e1; }
  .cost-seg { display: flex; align-items: center; justify-content: center; font-size: 9px; font-weight: 700; color: #ffffff; }
  .cost-leg { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 5px; font-size: 10px; color: #334155; }
  .dot { display: inline-block; width: 8px; height: 8px; border-radius: 2px; margin-right: 3px; vertical-align: middle; }

  .steps-row { display: flex; gap: 5px; flex-wrap: wrap; align-items: center; }
  .step-chip {
    background: #f1f5f9; border: 1px solid #cbd5e1; border-radius: 6px;
    padding: 4px 8px; font-size: 10px; font-weight: 700; color: #0f172a; cursor: pointer;
  }
  .step-chip.active { background: #e0f2fe; border-color: #0f172a; color: #0369a1; }
  .arr { color: #64748b; font-size: 11px; }

  .cmp-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; font-size: 10.5px; }
  .cmp-card { background: #f8fafc; border: 1px solid #cbd5e1; border-radius: 6px; padding: 6px 8px; line-height: 1.4; }
  .cmp-card b { color: #0f172a; }
</style>
</head>
<body>
<div class="wrap">
  <div class="hdr">
    <div>
      <div class="hdr-title">Interactive Sun-to-Grid Solar Value Chain</div>
      <div class="hdr-sub">Click <b>any node</b> below for animated mini-diagrams, cost breakdowns &amp; listed Indian stocks</div>
    </div>
    <button id="modeToggle" class="mode-btn" onclick="toggleDayNight()">☀ Day Mode (Solar Charging)</button>
  </div>

  <svg id="mainSvg" class="main-svg" viewBox="0 0 980 235">
    <!-- Sun / Moon -->
    <g id="sunGroup" class="sun-pulse">
      <circle id="celestial" cx="64" cy="86" r="26" fill="#f59e0b" opacity="0.24" />
      <circle id="celestialCore" cx="64" cy="86" r="17" fill="#f59e0b" />
    </g>
    <text id="celestialLabel" x="64" y="132" text-anchor="middle" font-size="11" font-weight="700" fill="#0f172a">Sunlight</text>
    <text id="celestialSub" x="64" y="146" text-anchor="middle" font-size="9.5" fill="#475569">Photons (Free)</text>

    <!-- Rays -->
    <g id="raysGroup">
      <line x1="88" y1="74" x2="144" y2="74" stroke="#f59e0b" stroke-width="2" class="flow-line" />
      <line x1="90" y1="86" x2="144" y2="86" stroke="#f59e0b" stroke-width="2" class="flow-line" />
      <line x1="88" y1="98" x2="144" y2="98" stroke="#f59e0b" stroke-width="2" class="flow-line" />
    </g>

    <!-- Flow connectors -->
    <line id="lineDC" x1="274" y1="86" x2="328" y2="86" stroke="#0f172a" stroke-width="2.6" class="flow-line" />
    <text x="301" y="77" text-anchor="middle" font-size="9" font-weight="700" fill="#0f172a">DC</text>

    <line id="lineAC1" x1="458" y1="86" x2="512" y2="86" stroke="#16a34a" stroke-width="2.6" class="flow-line" />
    <text x="485" y="77" text-anchor="middle" font-size="9" font-weight="700" fill="#16a34a">AC</text>

    <line id="lineAC2" x1="642" y1="86" x2="696" y2="86" stroke="#16a34a" stroke-width="2.6" class="flow-line" />
    <text x="669" y="77" text-anchor="middle" font-size="9" font-weight="700" fill="#16a34a">220/400kV</text>

    <line id="lineHomes" x1="816" y1="70" x2="854" y2="54" stroke="#16a34a" stroke-width="2.4" class="flow-line" />
    <line id="lineBess" x1="816" y1="102" x2="854" y2="122" stroke="#7c3aed" stroke-width="2.6" class="flow-line" />
    <text id="bessDirLbl" x="836" y="138" text-anchor="middle" font-size="8.5" font-weight="700" fill="#7c3aed">CHARGE →</text>

    <!-- Nodes -->
    <g class="node" onclick="selectNode('panel')">
      <rect x="148" y="48" width="126" height="76" rx="9" fill="#0f172a" stroke="#0369a1" stroke-width="1.8" />
      <text x="211" y="79" text-anchor="middle" font-size="12" font-weight="700" fill="#ffffff">Solar Panel</text>
      <text x="211" y="96" text-anchor="middle" font-size="9.5" fill="#e0f2fe">Cells → Module</text>
      <text x="211" y="110" text-anchor="middle" font-size="8.5" fill="#bae6fd">Click for ₹/W Cost</text>
      <text x="211" y="142" text-anchor="middle" class="badge">Makes DC Power</text>
    </g>

    <g class="node" onclick="selectNode('inverter')">
      <rect x="332" y="48" width="126" height="76" rx="9" fill="#ffffff" stroke="#0f172a" stroke-width="1.8" />
      <text x="395" y="79" text-anchor="middle" font-size="12" font-weight="700" fill="#0f172a">Inverter</text>
      <text x="395" y="96" text-anchor="middle" font-size="9.5" fill="#0f172a" font-weight="600">DC → AC</text>
      <text x="395" y="110" text-anchor="middle" font-size="8.5" fill="#64748b">Click for Waveform</text>
      <text x="395" y="142" text-anchor="middle" class="badge">BOS / Electronics</text>
    </g>

    <g class="node" onclick="selectNode('transformer')">
      <rect x="516" y="48" width="126" height="76" rx="9" fill="#ffffff" stroke="#7c3aed" stroke-width="1.8" />
      <text x="579" y="79" text-anchor="middle" font-size="12" font-weight="700" fill="#0f172a">Transformer</text>
      <text x="579" y="96" text-anchor="middle" font-size="9.5" fill="#7c3aed" font-weight="600">Step-Up Voltage</text>
      <text x="579" y="110" text-anchor="middle" font-size="8.5" fill="#64748b">vs. Inverter?</text>
      <text x="579" y="142" text-anchor="middle" class="badge">Grid Equipment</text>
    </g>

    <g class="node" onclick="selectNode('grid')">
      <rect x="700" y="48" width="116" height="76" rx="9" fill="#ecfdf5" stroke="#16a34a" stroke-width="1.8" />
      <text x="758" y="79" text-anchor="middle" font-size="12" font-weight="700" fill="#14532d">Power Grid</text>
      <text x="758" y="96" text-anchor="middle" font-size="9.5" fill="#15803d" font-weight="600">50 Hz Balance</text>
      <text x="758" y="110" text-anchor="middle" font-size="8.5" fill="#166534">Evacuation</text>
      <text x="758" y="142" text-anchor="middle" class="badge">Transmission Hub</text>
    </g>

    <g class="node" onclick="selectNode('demand')">
      <rect x="858" y="24" width="110" height="58" rx="8" fill="#dcfce7" stroke="#16a34a" stroke-width="1.6" />
      <text x="913" y="49" text-anchor="middle" font-size="10.5" font-weight="700" fill="#14532d">Homes &amp; Ind.</text>
      <text x="913" y="64" text-anchor="middle" font-size="8.8" fill="#166534">Demand &amp; Pumps</text>
    </g>

    <g class="node" onclick="selectNode('bess')">
      <rect x="858" y="96" width="110" height="58" rx="8" fill="#ede9fe" stroke="#7c3aed" stroke-width="1.6" />
      <text x="913" y="121" text-anchor="middle" font-size="10.5" font-weight="700" fill="#4c1d95">BESS (Battery)</text>
      <text x="913" y="136" text-anchor="middle" font-size="8.8" fill="#5b21b6">Store Day → Night</text>
    </g>

    <!-- Bottom Enablers: EPC & IPP -->
    <g class="node" onclick="selectNode('epc')">
      <rect x="220" y="168" width="240" height="50" rx="8" fill="#fef3c7" stroke="#d97706" stroke-width="1.5" stroke-dasharray="5 3" />
      <text x="340" y="189" text-anchor="middle" font-size="11" font-weight="700" fill="#92400e">Solar EPC Builders (Turnkey)</text>
      <text x="340" y="205" text-anchor="middle" font-size="9.2" fill="#78350f">Land → Design → Build → O&amp;M for Plant Owners</text>
    </g>

    <g class="node" onclick="selectNode('ipp')">
      <rect x="520" y="168" width="250" height="50" rx="8" fill="#e0f2fe" stroke="#0f172a" stroke-width="1.5" stroke-dasharray="5 3" />
      <text x="645" y="189" text-anchor="middle" font-size="11" font-weight="700" fill="#0c4a6e">IPP / Developers (Plant Owners)</text>
      <text x="645" y="205" text-anchor="middle" font-size="9.2" fill="#075985">Own Plant 25 yrs · Sell Power via PPA</text>
    </g>
  </svg>

  <div id="detailBox" class="detail-box"><div style="font-size:11px;color:#fbbf24;margin-top:6px;">⚠ Starter placeholder data — illustrative ₹/W cost stack, not live market quotes.</div>
</div>
</div>

<script>
let isNight = false;

const PANEL_STAGES = [
  { id: 'quartz', label: '1. Quartz', txt: 'High-purity silica sand mined & refined into metallurgical silicon (~98% pure).' },
  { id: 'poly', label: '2. Polysilicon', txt: 'Purified to 99.9999% solar grade. Spot crashed $22.7/kg → $5.39/kg (Dec 2026) on China oversupply.' },
  { id: 'ingot', label: '3. Ingot', txt: 'Melted polysilicon pulled into giant cylindrical mono-crystalline bricks.' },
  { id: 'wafer', label: '4. Wafer', txt: 'Diamond-wire sliced paper-thin (~130 μm). Next India ALMM List-III moat (target Jun 2028).' },
  { id: 'cell', label: '5. Solar Cell', txt: 'Doped with P/N layers + silver busbars to capture photons. ALMM List-II moat (in force since Dec 2026).' },
  { id: 'module', label: '6. Module', txt: '60–144 cells laminated in glass, EVA film, backsheet & Al frame. Heavy India overcapacity (~100+ GW).' },
];

const NODES = {
  panel: {
    title: 'Solar Panel (Module) — Cost Stack & Factory Chain',
    desc: 'Converts free sunlight photons directly into DC electricity. A typical Indian DCR module sells around ₹19–22/W vs. ~₹8–10/W globally because of BCD (40%) + ALMM protection.',
    money: 'Sells panels (₹/W) to EPC builders, rooftops & exporters.',
    margin: 'Module-only ~8–12% | Integrated ~18–25% (Illustrative · Dec 2026) EBITDA (higher for integrated cell makers & US exports).',
    risk: 'Standalone module overcapacity; real moat is captive Cells & Wafers.',
    tickers: ['WAAREEENER', 'PREMIERENE', 'EMMVEE', 'VIKRAMSOLR', 'SAATVIKGL', 'WEBELSOLAR', 'ALPEXSOLAR', 'INA', 'SOLEX · SWELECTES', 'BORORENEW (Glass)'],
    extra: `
      <div class="mini-vis">
        <div class="mini-lbl">Illustrative India DCR Module Cost Stack (₹/W)</div>
        <div class="cost-bar">
          <div class="cost-seg" style="width:38%; background:#0f172a;">Cell ~₹7.5</div>
          <div class="cost-seg" style="width:20%; background:#0ea5e9;">Glass/EVA</div>
          <div class="cost-seg" style="width:12%; background:#64748b;">Frame</div>
          <div class="cost-seg" style="width:14%; background:#475569;">Opex</div>
          <div class="cost-seg" style="width:16%; background:#16a34a;">EBITDA</div>
        </div>
        <div class="cost-leg">
          <span><i class="dot" style="background:#0f172a"></i>Captive/Bought Cell (35–42%)</span>
          <span><i class="dot" style="background:#0ea5e9"></i>Glass+EVA+JB (~₹3.8/W)</span>
          <span><i class="dot" style="background:#64748b"></i>Al Frame (~₹2.2/W)</span>
          <span><i class="dot" style="background:#475569"></i>Conversion/Opex (~₹2.8–3.0/W)</span>
          <span><i class="dot" style="background:#16a34a"></i>Margin</span>
        </div>
        <div class="mini-lbl" style="margin-top:8px;">Inside the Panel Factory (Click Stage):</div>
        <div class="steps-row" id="stageBtns"></div>
        <div id="stageDesc" style="font-size:10.5px; color:#334155; margin-top:5px;"></div>
      </div>`
  },
  inverter: {
    title: 'Solar Inverter (DC → AC Power Electronics)',
    desc: 'Panels make flat Direct Current (DC), while homes, factories, and the grid run on Alternating Current (AC at 50 Hz). Inverters are built from IGBT semiconductor switches, MPPT trackers, copper inductors, cooling heatsinks & circuit boards.',
    money: 'Sold per MW to rooftops (String/Micro) and solar parks (Central).',
    margin: '12–18% EBITDA on brand/software; heavily imported from China today.',
    risk: 'Firmware cybersecurity & import dependency for IGBT chips.',
    tickers: ['WAAREERTL', 'SWSOLAR'],
    extra: `
      <div class="mini-vis">
        <div class="mini-lbl">What an Inverter Actually Does (DC → AC)</div>
        <svg viewBox="0 0 360 66" style="width:100%; height:66px; background:#f8fafc; border-radius:6px;">
          <line x1="12" y1="33" x2="108" y2="33" stroke="#0f172a" stroke-width="3" />
          <text x="60" y="20" text-anchor="middle" font-size="9.5" font-weight="700" fill="#0f172a">Flat DC Input</text>
          <rect x="128" y="14" width="100" height="38" rx="6" fill="#0f172a" />
          <text x="178" y="31" text-anchor="middle" font-size="9.5" font-weight="700" fill="#fff">IGBT + MPPT</text>
          <text x="178" y="43" text-anchor="middle" font-size="8" fill="#e0f2fe">50 Hz Switching</text>
          <path d="M 248 33 Q 262 8 276 33 T 304 33 T 332 33 T 350 33" fill="none" stroke="#16a34a" stroke-width="2.6" />
          <text x="299" y="57" text-anchor="middle" font-size="9.5" font-weight="700" fill="#16a34a">Smooth AC Output</text>
        </svg>
        <div style="font-size:10px; color:#475569; margin-top:4px;"><b>Types:</b> Micro (per panel) · String (homes/C&amp;I) · Central (1–5 MW utility parks).</div>
      </div>`
  },
  transformer: {
    title: 'Power Transformer (Steps Up Voltage for Travel)',
    desc: 'Moving electricity over 50–500 km at low voltage wastes huge energy as heat. A transformer uses coiled copper windings around a magnetic iron core to boost voltage from 11/33 kV up to 220/400 kV — raising voltage reduces current, slashing I²R transmission losses.',
    money: 'Made-to-order heavy equipment priced by MVA rating.',
    margin: '14–22% (PVC-linked copper/CRGO; 12–24m EHV lead time; TARIL EHV vs CGPOWER dist./switchgear) EBITDA during grid capex supercycles.',
    risk: 'Copper & CRGO steel price spikes; long 12–18 month order cycles.',
    tickers: ['TARIL', 'CGPOWER'],
    extra: `
      <div class="mini-vis">
        <div class="mini-lbl">Inverter vs. Transformer — Exact Difference</div>
        <div class="cmp-grid">
          <div class="cmp-card"><b>Inverter</b><br>Changes <b>Current Type</b><br>(DC &rarr; AC)<br>IGBTs / SiC power semiconductors<br>Needed at every panel/site</div>
          <div class="cmp-card"><b>Transformer</b><br>Changes <b>Voltage Level</b><br>(AC &rarr; Higher/Lower AC)<br>Uses copper coils + iron core<br>Needed for grid travel</div>
        </div>
        <div style="font-size:10px; color:#475569; margin-top:5px;"><b>Rule of thumb:</b> Inverter makes AC usable; Transformer ships AC across India without losing power as heat.</div>
      </div>`
  },
  grid: {
    title: 'Power Grid — Transmission & 50 Hz Balancing',
    desc: 'The grid is India’s electricity highway. Every second, total power GENERATED must exactly equal power CONSUMED so frequency stays at 50.0 Hz. SLDC/RLDC control rooms balance solar spikes and dips across states.',
    money: 'Regulated transmission tariffs & substation EPC contracts.',
    margin: 'High visibility, regulated ROE for transmission assets.',
    risk: 'Evacuation bottleneck: if lines aren’t ready, solar plants face curtailment (wasted power).',
    tickers: ['TARIL', 'CGPOWER', 'ADANIGREEN', 'NTPCGREEN'],
    extra: `
      <div class="mini-vis">
        <div class="mini-lbl">Evacuation Chain (Why Projects Wait on the Grid)</div>
        <div class="steps-row">
          <span class="step-chip">Solar Park (33 kV)</span><span class="arr">&rarr;</span>
          <span class="step-chip">Pooling Substation</span><span class="arr">&rarr;</span>
          <span class="step-chip">400 kV Towers</span><span class="arr">&rarr;</span>
          <span class="step-chip">SLDC Dispatch</span><span class="arr">&rarr;</span>
          <span class="step-chip">City / Factory</span>
        </div>
        <div style="font-size:10px; color:#475569; margin-top:5px;"><b>Curtailment:</b> When sunny Rajasthan produces more power than outgoing wires can carry, grid operators tell plants to switch off.</div>
      </div>`
  },
  bess: {
    title: 'BESS — Battery Energy Storage Systems',
    desc: 'Giant lithium-ion (LFP) battery containers that soak up cheap surplus afternoon solar and discharge it during expensive evening peak hours (6–10 PM). Essential for FDRE (Firm & Dispatchable RE) tenders.',
    money: 'Mfg sells packs/containers (₹/kWh); IPPs earn peak tariffs & VGF subsidies.',
    margin: 'BESS integration ~10–16% EBITDA; VGF ₹9,160 Cr accelerates adoption.',
    risk: 'LFP cell imports from China; execution lag (1.06 GWh live vs 12.2 GWh awarded).',
    tickers: ['WAAREEENER', 'ADANIGREEN', 'NTPCGREEN', 'ACMESOLAR', 'KPIGREEN · CLEANMAX'],
    extra: `
      <div class="mini-vis">
        <div class="mini-lbl">Day vs. Night Function (Try the Toggle Above!)</div>
        <div class="steps-row">
          <span class="step-chip active">10 AM–4 PM: Charge Cheap Solar</span><span class="arr">&rarr;</span>
          <span class="step-chip" style="background:#ede9fe; border-color:#7c3aed; color:#4c1d95;">6 PM–10 PM: Discharge Evening Peak</span>
        </div>
        <div style="font-size:10px; color:#475569; margin-top:5px;"><b>Value chain:</b> Lithium Cell &rarr; Battery Module &rarr; Pack &rarr; Container (Mfg = <b>GWh</b>; IPP deployed = <b>MWh</b>).</div>
      </div>`
  },
  epc: {
    title: 'Solar EPC Builders (Engineering, Procurement, Construction)',
    desc: 'Turnkey contractors hired by IPPs, factories & governments to build the entire solar plant on a fixed budget and timeline — then operate & maintain (O&M) it for years.',
    money: 'Earns construction fee (₹ Cr/MW) + recurring O&M contracts.',
    margin: '6–12% EBITDA (asset-light, high Return on Capital when executed well).',
    risk: 'Fixed-price module cost jumps, land delays & working-capital stretch.',
    tickers: ['WAAREERTL', 'SWSOLAR', 'ORIANA', 'BONDADA', 'SOLARWORLD'],
    extra: `
      <div class="mini-vis">
        <div class="mini-lbl">6-Step Turnkey EPC Build Lifecycle</div>
        <div class="steps-row">
          <span class="step-chip">1. Land</span><span class="arr">&rarr;</span>
          <span class="step-chip">2. Design</span><span class="arr">&rarr;</span>
          <span class="step-chip">3. Procure</span><span class="arr">&rarr;</span>
          <span class="step-chip">4. Civil/MMS</span><span class="arr">&rarr;</span>
          <span class="step-chip">5. Commission</span><span class="arr">&rarr;</span>
          <span class="step-chip">6. O&amp;M</span>
        </div>
      </div>`
  },
  ipp: {
    title: 'IPP / Developers (Independent Power Producers)',
    desc: 'Long-term plant owners. They raise 75–80% debt + 20–25% equity, hire an EPC to build the plant, sign a 25-year Power Purchase Agreement (PPA) with SECI/NTPC/DISCOMs, and collect steady cashflow every month.',
    money: 'Long-term contracted electricity tariffs (₹2.5–3.5/kWh vanilla; higher for FDRE).',
    margin: '80–90% EBITDA margin (zero fuel cost), capital-intensive & interest-rate sensitive.',
    risk: 'Grid evacuation delays, unsigned PPAs, and DISCOM payment delays.',
    tickers: ['ADANIGREEN', 'NTPCGREEN', 'ACMESOLAR', 'KPIGREEN · CLEANMAX'],
    extra: `
      <div class="mini-vis">
        <div class="mini-lbl">25-Year IPP Money &amp; Power Loop</div>
        <div class="steps-row">
          <span class="step-chip">Debt + Equity</span><span class="arr">&rarr;</span>
          <span class="step-chip">Build Plant</span><span class="arr">&rarr;</span>
          <span class="step-chip">25-Yr PPA</span><span class="arr">&rarr;</span>
          <span class="step-chip active">Monthly Tariff</span><span class="arr">&rarr;</span>
          <span class="step-chip">Repay Debt</span>
        </div>
      </div>`
  },
  demand: {
    title: 'Homes, Farms, Factories & Data Centers (End Demand)',
    desc: 'India added 44.61 GW of solar in FY25-26 alone across 4 distinct demand engines: subsidized rooftops, agricultural solar pumps, commercial open-access buyers, and hyperscale AI data centers.',
    money: 'Lower power bills (rooftop/C&I) and zero-diesel farm irrigation (pumps).',
    margin: 'Policy-driven volume growth (₹75k Cr PM-Surya Ghar + ₹34k Cr PM-KUSUM).',
    risk: 'Subsidy pauses, net-metering rule changes & state DISCOM pushback.',
    tickers: ['SHAKTIPUMP · OSWALPUMPS · GKENERGY', 'WAAREEENER', 'PREMIERENE', 'WAAREERTL', 'ORIANA'],
    extra: `
      <div class="mini-vis">
        <div class="mini-lbl">4 Solar Demand Engines in India</div>
        <div class="cmp-grid">
          <div class="cmp-card"><b>Rooftop Homes</b><br>PM-Surya Ghar (₹75k Cr)<br>~22 GW live / 75L+ homes</div>
          <div class="cmp-card"><b>Agri Pumps</b><br>PM-KUSUM (₹34k Cr)<br>Shakti Pumps core driver</div>
          <div class="cmp-card"><b>C&amp;I Factories</b><br>Open Access / Group Captive<br>Lower grid tariffs</div>
          <div class="cmp-card"><b>Data Centers</b><br>24/7 Round-the-Clock RE<br>Drives Solar + BESS</div>
        </div>
      </div>`
  }
};

function selectStage(id) {
  const st = PANEL_STAGES.find(x => x.id === id) || PANEL_STAGES[5];
  document.querySelectorAll('#stageBtns .step-chip').forEach(el => {
    el.classList.toggle('active', el.dataset.sid === id);
  });
  const el = document.getElementById('stageDesc');
  if (el) el.innerHTML = '<b>' + st.label + ':</b> ' + st.txt;
}

function selectNode(key) {
  const n = NODES[key];
  if (!n) return;
  const tks = n.tickers.map(t => `<span class="tk-pill">${t}</span>`).join('');
  document.getElementById('detailBox').innerHTML = `
    <div>
      <div class="d-title">${n.title}</div>
      <div class="d-desc">${n.desc}</div>
      ${n.extra}
    </div>
    <div class="d-meta">
      <div><b>How it makes money:</b> ${n.money}</div>
      <div style="margin-top:5px;"><b>Typical margin:</b> ${n.margin}</div>
      <div style="margin-top:5px;"><b>Key risk / bottleneck:</b> ${n.risk}</div>
      <div style="margin-top:7px;"><b>Tracked Indian Stocks:</b><br>${tks}</div>
    </div>`;
  if (key === 'panel') {
    const row = document.getElementById('stageBtns');
    row.innerHTML = PANEL_STAGES.map(s => `<span class="step-chip" data-sid="${s.id}" onclick="selectStage('${s.id}')">${s.label}</span>`).join('<span class="arr">&rarr;</span>');
    selectStage('cell');
  }
}

function toggleDayNight() {
  isNight = !isNight;
  const btn = document.getElementById('modeToggle');
  const svg = document.getElementById('mainSvg');
  const cel = document.getElementById('celestial');
  const core = document.getElementById('celestialCore');
  const lbl = document.getElementById('celestialLabel');
  const sub = document.getElementById('celestialSub');
  const rays = document.getElementById('raysGroup');
  const dc = document.getElementById('lineDC');
  const ac1 = document.getElementById('lineAC1');
  const ac2 = document.getElementById('lineAC2');
  const bl = document.getElementById('bessDirLbl');

  if (isNight) {
    btn.className = 'mode-btn night';
    btn.textContent = '🌙 Night Mode (BESS Discharging)';
    svg.classList.add('night-bg');
    cel.setAttribute('fill', '#cbd5e1');
    core.setAttribute('fill', '#e2e8f0');
    lbl.setAttribute('fill', '#f8fafc');
    lbl.textContent = 'Nighttime';
    sub.setAttribute('fill', '#94a3b8');
    sub.textContent = '0 W from Sun';
    rays.style.opacity = '0.08';
    dc.setAttribute('class', 'flow-off');
    ac1.setAttribute('class', 'flow-off');
    ac2.setAttribute('class', 'flow-off');
    bl.textContent = '← DISCHARGE';
    selectNode('bess');
  } else {
    btn.className = 'mode-btn';
    btn.textContent = '☀ Day Mode (Solar Charging)';
    svg.classList.remove('night-bg');
    cel.setAttribute('fill', '#f59e0b');
    core.setAttribute('fill', '#f59e0b');
    lbl.setAttribute('fill', '#0f172a');
    lbl.textContent = 'Sunlight';
    sub.setAttribute('fill', '#475569');
    sub.textContent = 'Photons (Free)';
    rays.style.opacity = '1';
    dc.setAttribute('class', 'flow-line');
    ac1.setAttribute('class', 'flow-line');
    ac2.setAttribute('class', 'flow-line');
    bl.textContent = 'CHARGE →';
    selectNode('panel');
  }
}

selectNode('panel');
</script>
</body>
</html>
"""
