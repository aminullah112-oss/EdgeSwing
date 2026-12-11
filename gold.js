/* Gold swing page. Reads data/gold/gold.json, published by .github/scripts/gold.py. */
(function () {
  "use strict";
  const DATA_URL = "data/gold/gold.json";
  const SETTINGS_KEY = "edgeNsePlanSettingsV1"; // shared with the equity terminal
  const NOTIONAL_CAP = 0.15;                     // same per-position cap as the scanner
  const COLORS = { trend_pullback: "#47e0ac", breakout_20: "#7aa7ff", rsi2_dip: "#b7a2ff", golden_reclaim: "#f5bd68",
    trend_rally_short: "#ff7e8d", breakdown_20: "#ff9f6b", rsi2_spike: "#e58cff", sma50_loss: "#ffd36b" };
  const MCX_KEY = "edgeGoldMcxPer10gV1";
  // MCX gold contracts: grams per lot. Prices are quoted per 10 g (Gold, Mini), 8 g (Guinea) or 1 g (Petal);
  // sizing here only needs the gold price per gram, so one input covers all four.
  const MCX_CONTRACTS = [["Gold Petal", 1], ["Gold Guinea", 8], ["Gold Mini", 100], ["Gold (1 kg)", 1000]];
  const VERDICT = { supported: "Edge supported", weak: "Weak evidence", no_edge: "No edge vs baseline", negative: "Negative", insufficient: "Too few trades" };
  const $ = s => document.querySelector(s);
  const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = (v, d = 2) => (v === null || v === undefined || Number.isNaN(v)) ? "—" : Number(v).toLocaleString("en-IN", { minimumFractionDigits: d, maximumFractionDigits: d });
  const signed = (v, d = 2, suffix = "") => v === null || v === undefined ? "—" : `<span class="${v > 0 ? "pos" : v < 0 ? "neg" : ""}">${v > 0 ? "+" : ""}${fmt(v, d)}${suffix}</span>`;
  const date = s => s ? new Date(s + "T00:00").toLocaleDateString("en-IN", { day: "numeric", month: "short", year: "numeric" }) : "—";
  let D = null, tradeTab = null;

  function settings() {
    let s = {};
    try { s = JSON.parse(localStorage.getItem(SETTINGS_KEY)) || {}; } catch { /* defaults */ }
    return { capital: Number(s.capital) > 0 ? Number(s.capital) : 1000000, riskPct: Number(s.riskPct) > 0 ? Number(s.riskPct) : 0.25, raw: s };
  }
  function saveSettings(capital, riskPct) {
    const s = settings().raw;
    try { localStorage.setItem(SETTINGS_KEY, JSON.stringify({ ...s, capital, riskPct })); } catch { /* private mode */ }
  }

  function mcxPer10g() { const v = Number(localStorage.getItem(MCX_KEY)); return v > 0 ? v : null; }

  function notice(kind, title, body) {
    return `<div class="notice notice-${kind}"><span class="notice-symbol">${kind === "warning" ? "!" : "i"}</span><div><strong>${esc(title)}</strong><p>${esc(body)}</p></div></div>`;
  }

  function renderNotices() {
    const parts = [];
    if (D.status === "stale") parts.push(notice("warning", "Data is stale", "The latest gold ETF bar is too old. Active signals are hidden until the next successful refresh."));
    if (D.status === "insufficient_history") parts.push(notice("warning", "History still loading", "The workflow backfills gold ETF history from 2013 in chunks. Setups need 250 sessions; evidence needs the full history."));
    for (const w of D.warnings || []) parts.push(notice("info", "Data note", w));
    const sup = (D.setups || []).some(s => s.verdict === "supported");
    if (D.setups?.length && !sup) parts.push(notice("warning", "No setup has a supported edge", "Treat every signal on this page as a paper-trading candidate. The verdicts recompute on every refresh."));
    $("#gNotices").innerHTML = parts.join("");
  }

  function metric(label, icon, value, foot, tag, tagKind) {
    return `<article class="metric-card"><div class="metric-top"><span>${label}</span><span class="metric-icon amber">${icon}</span></div><div class="metric-value">${value}</div><div class="metric-foot"><span class="metric-muted">${foot}</span><span class="metric-tag ${tagKind}">${tag}</span></div></article>`;
  }

  function renderMetrics() {
    const w = D.watch || {}, r = D.returns || {};
    const active = (D.setups || []).filter(s => s.active).length;
    $("#gMetrics").innerHTML = [
      metric("GOLDBEES CLOSE", "◆", `₹${fmt(D.last_close)}`, `1M ${r["1m"] ?? "—"}% · 1Y ${r["1y"] ?? "—"}%`, date(D.latest_date), "neutral"),
      metric("TREND", "↗", (w.trend || "—").toUpperCase(), `vs SMA200 ${w.pct_from_sma200 ?? "—"}%`, w.above_sma200 ? "Above SMA200" : "Below SMA200", w.above_sma200 ? "positive" : "warning"),
      metric("ACTIVE SETUPS", "⌁", String(active).padStart(2, "0"), `of ${(D.setups || []).length} rules (long and short)`, D.status === "ready" ? "Latest close" : "Suppressed", D.status === "ready" ? "positive" : "warning"),
      metric("DAILY RANGE (ATR)", "≈", `${fmt(w.atr_pct)}%`, `RSI14 ${fmt(w.rsi14, 1)} · RSI2 ${fmt(w.rsi2, 1)}`, "Stop = 2 × ATR", "neutral"),
    ].join("");
  }

  function sizing(plan) {
    const { capital, riskPct } = settings();
    const budget = capital * riskPct / 100;
    const byRisk = Math.floor(budget / plan.risk_per_unit);
    const byCap = Math.floor(capital * NOTIONAL_CAP / plan.reference_close);
    const units = Math.max(0, Math.min(byRisk, byCap));
    return { units, notional: units * plan.reference_close, risk: units * plan.risk_per_unit, limit: byCap < byRisk ? "15% position cap" : "risk budget" };
  }

  function watchLine(s) {
    const w = D.watch || {};
    switch (s.id) {
      case "trend_pullback": return w.trend === "up" ? `Uptrend; close is ${w.pct_from_ema20}% from EMA20.` : `Needs close > SMA50 > SMA200 (trend is ${w.trend}).`;
      case "breakout_20": return `${w.pct_to_hi20 > 0 ? `${w.pct_to_hi20}% below` : "At or above"} the 20-session high.`;
      case "rsi2_dip": return w.above_sma200 ? `RSI(2) is ${fmt(w.rsi2, 1)}; fires below 10.` : "Close is below SMA200; setup off.";
      case "golden_reclaim": return `Close is ${w.pct_from_sma50}% from SMA50.`;
      case "trend_rally_short": return w.trend === "down" ? `Downtrend; close is ${w.pct_from_ema20}% from EMA20.` : `Needs close < SMA50 < SMA200 (trend is ${w.trend}).`;
      case "breakdown_20": return `${w.pct_to_lo20 > 0 ? `${w.pct_to_lo20}% above` : "At or below"} the 20-session low.`;
      case "rsi2_spike": return !w.above_sma200 ? `RSI(2) is ${fmt(w.rsi2, 1)}; fires above 90.` : "Close is above SMA200; setup off.";
      case "sma50_loss": return `Close is ${w.pct_from_sma50}% from SMA50.`;
      default: return "";
    }
  }

  function longPlan(p) {
    const z = sizing(p);
    return `<div class="g-kv">
        <div><span>REF. CLOSE</span><strong>₹${fmt(p.reference_close)}</strong></div>
        <div><span>STOP</span><strong class="neg">₹${fmt(p.stop)}</strong></div>
        <div><span>TARGET (2R)</span><strong class="pos">₹${fmt(p.target)}</strong></div>
        <div><span>RISK / UNIT</span><strong>₹${fmt(p.risk_per_unit)} (${fmt(p.risk_pct)}%)</strong></div>
        <div><span>UNITS</span><strong>${z.units.toLocaleString("en-IN")}</strong></div>
        <div><span>NOTIONAL</span><strong>₹${fmt(z.notional, 0)}</strong></div>
      </div>
      <p>Risk ₹${fmt(z.risk, 0)} at the stop; size set by the ${z.limit}. Buy at the next open, recompute the stop distance from your fill, exit after ${D.rules.max_hold} sessions if neither level is hit.</p>`;
  }

  function shortPlan(p) {
    const { capital, riskPct } = settings();
    const budget = capital * riskPct / 100, per10 = mcxPer10g();
    let lots = `<p class="muted">Enter the MCX gold price above to size lots.</p>`;
    if (per10) {
      const perGram = per10 / 10;
      lots = `<table class="g-lots"><thead><tr><th>CONTRACT</th><th>RISK / LOT</th><th>LOTS</th><th>CONTRACT VALUE</th></tr></thead><tbody>${MCX_CONTRACTS.map(([name, g]) => {
        const riskLot = perGram * g * p.risk_pct / 100, n = Math.floor(budget / riskLot);
        return `<tr><td>${name}</td><td>₹${fmt(riskLot, 0)}</td><td>${n ? `<strong>${n}</strong>` : `<span class="muted">0 (too big)</span>`}</td><td>₹${fmt(n * perGram * g, 0)}</td></tr>`;
      }).join("")}</tbody></table>`;
    }
    return `<div class="g-kv">
        <div><span>STOP</span><strong class="neg">+${fmt(p.risk_pct)}%</strong></div>
        <div><span>TARGET (2R)</span><strong class="pos">−${fmt(p.risk_pct * 2)}%</strong></div>
        <div><span>GOLDBEES REF.</span><strong>₹${fmt(p.reference_close)}</strong></div>
      </div>
      ${lots}
      <p>Sell at the next open. Put the stop ${fmt(p.risk_pct)}% above your futures fill and the target ${fmt(p.risk_pct * 2)}% below; exit after ${D.rules.max_hold} sessions. Risk budget ₹${fmt(budget, 0)}. Futures are leveraged: the broker blocks margin (roughly 6–10% of contract value) and losses can exceed it on a gap.</p>`;
  }

  function card(s) {
    const st = s.stats || {};
    let body;
    if (s.active && s.plan) body = s.side === "short" ? shortPlan(s.plan) : longPlan(s.plan);
    else if (s.open_trade) {
      const o = s.open_trade;
      body = `<p>Backtest position still open from ${date(o.signal_date)}: entry ₹${fmt(o.entry)}, stop ₹${fmt(o.stop)}, target ₹${fmt(o.target)}, ${signed(o.open_r)} R now, ${o.sessions_left} sessions left. New signals are ignored while it runs.</p>`;
    } else body = `<p>${esc(watchLine(s))} Last signal ${date(s.last_signal)}.</p>`;
    const activeTag = s.side === "short" ? "SELL NEXT OPEN" : "BUY NEXT OPEN";
    return `<article class="panel g-card ${s.active ? "is-active" : ""}">
        <div class="g-row"><h3><span style="color:${COLORS[s.id]}">${s.side === "short" ? "▼" : "▲"}</span> ${esc(s.name)}</h3>
          <span class="metric-tag ${s.active ? "warning" : "neutral"}">${s.active ? activeTag : s.open_trade ? "IN TRADE (BACKTEST)" : "WAITING"}</span></div>
        <p>${esc(s.rule)}</p>
        ${body}
        <div class="g-row"><span class="metric-tag v-${s.verdict}" title="${esc(s.verdict_reason)}">${VERDICT[s.verdict] || s.verdict}</span>
          <span class="muted" style="font-size:10px">${st.n || 0} trades · mean ${st.mean_r === undefined ? "—" : fmt(st.mean_r)} R · win ${fmt(st.win_rate, 0)}%</span></div>
      </article>`;
  }

  function renderCards() {
    const { capital, riskPct } = settings();
    $("#gCapital").value = capital; $("#gRisk").value = riskPct;
    const per10 = mcxPer10g(); if (per10 && document.activeElement !== $("#gMcx")) $("#gMcx").value = per10;
    const empty = `<div class="empty-state">No setup data yet. The next workflow run builds it.</div>`;
    const of = side => (D.setups || []).filter(s => (s.side || "long") === side);
    $("#gCardsLong").innerHTML = of("long").map(card).join("") || empty;
    $("#gCardsShort").innerHTML = of("short").map(card).join("") || empty;
  }

  function renderChart() {
    const rows = D.chart || [];
    if (rows.length < 2) { $("#gChart").innerHTML = `<div class="empty-state">Chart appears once history is loaded.</div>`; return; }
    const W = 1000, H = 340, padL = 8, padR = 62, padT = 12, padB = 22;
    let lo = Infinity, hi = -Infinity;
    for (const r of rows) for (const v of r.slice(1)) if (v !== null) { lo = Math.min(lo, v); hi = Math.max(hi, v); }
    const span = hi - lo || 1; lo -= span * 0.04; hi += span * 0.04;
    const step = (W - padL - padR) / rows.length;
    const x = i => padL + step * (i + 0.5);
    const y = v => padT + (hi - v) / (hi - lo) * (H - padT - padB);
    const idx = Object.fromEntries(rows.map((r, i) => [r[0], i]));
    let svg = "";
    for (let k = 0; k <= 4; k++) {
      const v = lo + (hi - lo) * k / 4;
      svg += `<line x1="${padL}" x2="${W - padR}" y1="${y(v)}" y2="${y(v)}" stroke="#1d2940"/><text x="${W - padR + 6}" y="${y(v) + 3}" fill="#6f7f9b" font-size="10">${fmt(v)}</text>`;
    }
    rows.forEach((r, i) => {
      if (i % 42 === 0) svg += `<text x="${x(i)}" y="${H - 6}" fill="#6f7f9b" font-size="10" text-anchor="middle">${esc(r[0].slice(0, 7))}</text>`;
      const [, o, h, l, c] = r, up = c >= o, col = up ? "#47e0ac" : "#ff7e8d";
      svg += `<line x1="${x(i)}" x2="${x(i)}" y1="${y(h)}" y2="${y(l)}" stroke="${col}" stroke-width="1"/>`;
      svg += `<rect x="${x(i) - step * 0.35}" width="${Math.max(1, step * 0.7)}" y="${y(Math.max(o, c))}" height="${Math.max(0.8, Math.abs(y(o) - y(c)))}" fill="${col}"/>`;
    });
    [[5, "#f5bd68", "EMA20"], [6, "#7aa7ff", "SMA50"], [7, "#b7a2ff", "SMA200"]].forEach(([k, col]) => {
      const pts = rows.map((r, i) => r[k] === null ? null : `${x(i).toFixed(1)},${y(r[k]).toFixed(1)}`).filter(Boolean);
      if (pts.length > 1) svg += `<polyline points="${pts.join(" ")}" fill="none" stroke="${col}" stroke-width="1.4" opacity=".85"/>`;
    });
    let nl = 0, ns = 0;
    (D.setups || []).forEach(s => {
      const short = s.side === "short", n = short ? ns++ : nl++;
      (s.chart_signals || []).forEach(d => {
        const i = idx[d]; if (i === undefined) return;
        const path = short ? `M${x(i)},${y(rows[i][2]) - 10 - n * 7 + 5} l-4,-6 h8 z` : `M${x(i)},${y(rows[i][3]) + 10 + n * 7 - 5} l-4,6 h8 z`;
        svg += `<path d="${path}" fill="${COLORS[s.id]}"><title>${esc(s.name)} · ${esc(d)}</title></path>`;
      });
    });
    $("#gChart").innerHTML = `<svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="GOLDBEES daily candlestick chart with moving averages and setup markers">${svg}</svg>`;
    $("#gLegend").innerHTML = [["#f5bd68", "EMA20"], ["#7aa7ff", "SMA50"], ["#b7a2ff", "SMA200"]].map(([c, l]) => `<span><i style="background:${c}"></i>${l}</span>`).join("")
      + (D.setups || []).map(s => `<span><span style="color:${COLORS[s.id]}">${s.side === "short" ? "▼" : "▲"}</span> ${esc(s.name)}</span>`).join("");
  }

  function evidenceRow(name, side, st, verdict) {
    const halves = st.first_half_mean_r === undefined ? "—" : `${signed(st.first_half_mean_r)} / ${signed(st.second_half_mean_r)}`;
    return `<tr><td><strong>${name}</strong></td><td><span class="metric-tag side-${side}">${side.toUpperCase()}</span></td><td>${st.n ?? 0}</td><td>${fmt(st.win_rate, 0)}</td><td>${signed(st.mean_r)}</td><td>${signed(st.median_r)}</td>
      <td>${fmt(st.t_stat)}</td><td>${fmt(st.profit_factor)}</td><td>${fmt(st.max_drawdown_r, 1)}</td><td>${fmt(st.avg_hold, 1)}</td><td>${halves}</td><td>${verdict}</td></tr>`;
  }

  function renderEvidence() {
    const R = D.rules || {};
    $("#gEvidenceSub").textContent = `${D.sessions || 0} sessions, ${date(D.first_date)} to ${date(D.latest_date)}. Entry at next open, stop ${R.stop_atr} × ATR beyond the signal close, target ${R.target_r}R, exit after ${R.max_hold} sessions. Round-trip cost ${R.cost_pct}% long, ${R.cost_pct_short ?? R.cost_pct}% short. One trade at a time per setup.`;
    const rows = [];
    const baselines = D.baselines || (D.baseline ? { long: D.baseline } : {});
    for (const side of ["long", "short"]) {
      for (const s of (D.setups || []).filter(x => (x.side || "long") === side))
        rows.push(evidenceRow(esc(s.name), side, s.stats || {}, `<span class="metric-tag v-${s.verdict}" title="${esc(s.verdict_reason)}">${VERDICT[s.verdict] || s.verdict}</span>`));
      if (baselines[side]) rows.push(evidenceRow(`Baseline: ${side} on any session <span class="muted">(same exits)</span>`, side, baselines[side], `<span class="muted">Benchmark</span>`));
    }
    $("#gEvidence").innerHTML = rows.join("") || `<tr><td colspan="12" class="muted">No evidence yet.</td></tr>`;
    const years = [...new Set((D.setups || []).flatMap(s => Object.keys(s.by_year || {})))].sort();
    $("#gYearHead").innerHTML = `<tr><th>SETUP</th>${years.map(y => `<th>${y}</th>`).join("")}</tr>`;
    $("#gYears").innerHTML = (D.setups || []).map(s => `<tr><td><strong>${s.side === "short" ? "▼" : "▲"} ${esc(s.name)}</strong></td>${years.map(y => {
      const v = (s.by_year || {})[y];
      return `<td>${v ? `${signed(v.mean_r)} <span class="muted">(${v.n})</span>` : "—"}</td>`;
    }).join("")}</tr>`).join("");
  }

  function renderTrades() {
    const setups = D.setups || [];
    tradeTab = tradeTab || setups[0]?.id;
    $("#gTradeTabs").innerHTML = setups.map(s => `<button class="tab ${s.id === tradeTab ? "active" : ""}" data-id="${esc(s.id)}">${s.side === "short" ? "▼" : "▲"} ${esc(s.name)}</button>`).join("");
    const s = setups.find(x => x.id === tradeTab);
    $("#gTrades").innerHTML = (s?.recent_trades || []).map(t => `<tr><td>${date(t.signal_date)}</td><td>₹${fmt(t.entry)}</td><td>₹${fmt(t.stop)}</td><td>₹${fmt(t.target)}</td>
      <td>${date(t.exit_date)}</td><td>₹${fmt(t.exit)}</td><td>${esc(t.reason)}</td><td>${signed(t.r)}</td></tr>`).join("") || `<tr><td colspan="8" class="muted">No completed trades.</td></tr>`;
  }

  function renderEtfs() {
    $("#gEtfs").innerHTML = (D.etfs || []).map(e => `<tr><td><strong>${esc(e.symbol)}</strong>${e.symbol === D.instrument ? ` <span class="metric-tag positive">signals</span>` : ""}</td>
      <td>₹${fmt(e.close)}</td><td>${signed(e.change_pct)}</td><td>${fmt(e.avg_turnover_cr)}</td><td>${e.sessions_traded_20}</td></tr>`).join("") || `<tr><td colspan="5" class="muted">No ETF data yet.</td></tr>`;
  }

  function renderNotes() {
    const splits = (D.splits || []).map(s => `${s.date} (1:${s.factor})`).join(", ");
    $("#gNotes").innerHTML = [
      "Data: NSE cash-market bhavcopy, end of day only. Signals use the close; nothing here is intraday.",
      `Signals run on ${esc(D.instrument)} because it has the longest, most liquid history. Its price is back-adjusted for unit splits${splits ? `: ${esc(splits)}` : ""}.`,
      "Gold trades around the clock abroad while NSE is closed, so the ETF often gaps at the open. The backtest fills at the open, including through stops.",
      "If a day's range touches both the stop and the target, the backtest counts the stop: daily bars cannot show which came first.",
      "The baseline rows enter after every session with the same exits, long or short. Gold rose a lot since 2013, so long rules look profitable and short rules look bad by default; a setup only adds something if it beats its own side's baseline.",
      "Short setups need gold below its 200-day average, which was rare in a rising decade, so they have far fewer trades than the long side. Few trades means the verdict stays \"too few trades\" for a long time.",
      "Short trades are tested on GOLDBEES prices as a stand-in for MCX gold futures. Futures add leverage, a premium over spot that shrinks into expiry, and contract rolls; the extra 0.05% short cost covers rolls only roughly.",
      "Rules and parameters were fixed before testing, with no optimisation. One instrument and overlapping market regimes still limit what the evidence can show: a 'supported' verdict is a reason to paper trade, not proof.",
      "Gold ETFs are taxed as non-equity funds and carry an expense ratio and tracking error against the gold price. Neither is in the backtest.",
      "Research only. No orders are placed.",
    ].map(t => `<li>${t}</li>`).join("");
  }

  function render() {
    $("#gAsOf").textContent = D.latest_date ? `· ${date(D.latest_date)}` : "";
    renderNotices(); renderMetrics(); renderCards(); renderChart(); renderEvidence(); renderTrades(); renderEtfs(); renderNotes();
  }

  function bind() {
    $("#mobileMenu").addEventListener("click", () => $("#sidebar").classList.toggle("open"));
    const onSettings = () => {
      const c = Number($("#gCapital").value), r = Number($("#gRisk").value);
      if (c > 0 && r > 0 && r <= 5) { saveSettings(c, r); if (D) renderCards(); }
    };
    $("#gCapital").addEventListener("change", onSettings);
    $("#gRisk").addEventListener("change", onSettings);
    $("#gMcx").addEventListener("change", () => {
      const v = Number($("#gMcx").value);
      try { if (v > 0) localStorage.setItem(MCX_KEY, String(v)); else localStorage.removeItem(MCX_KEY); } catch { /* private mode */ }
      if (D) renderCards();
    });
    $("#gTradeTabs").addEventListener("click", e => { const b = e.target.closest("[data-id]"); if (b) { tradeTab = b.dataset.id; renderTrades(); } });
  }

  bind();
  fetch(DATA_URL, { cache: "no-cache" })
    .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
    .then(j => { D = j; render(); })
    .catch(err => {
      $("#gNotices").innerHTML = notice("warning", "Gold data not published yet", `Could not load ${DATA_URL} (${err.message}). Run the workflow once; the first run starts the gold history backfill.`);
    });
})();
