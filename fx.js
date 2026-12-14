/* Forex scalping page: double-sweep CRT on 5-minute bars.
   The backtest comes from data/fx/fx.json (.github/scripts/fx.py). Live signals run here, in the browser, on
   Twelve Data 5-minute bars fetched with the visitor's own API key. scan() and simulate() mirror fx.py line for line. */
(function (root) {
  "use strict";
  const MIN5 = 5 * 60 * 1000, HOUR = 60 * 60 * 1000;
  const DEFAULT_RULES = { bar_min: 5, session_utc: [7, 16], sweep_pips: 0.5, stop_buffer_pips: 1.0, min_stop_pips: 4.0,
    min_rr: 1.0, max_hold_bars: 12, min_range_bars: 10 };
  const DEFAULT_PAIRS = [
    ["EURUSD", "EUR/USD", 0.0001, 1.0], ["GBPUSD", "GBP/USD", 0.0001, 1.4], ["USDJPY", "USD/JPY", 0.01, 1.1],
    ["USDCHF", "USD/CHF", 0.0001, 1.6], ["AUDUSD", "AUD/USD", 0.0001, 1.2], ["USDCAD", "USD/CAD", 0.0001, 1.6],
    ["NZDUSD", "NZD/USD", 0.0001, 1.8],
  ].map(([pair, td_symbol, pip, cost_pips]) => ({ pair, td_symbol, pip, cost_pips }));

  // ---------- strategy core (keep in step with fx.py) ----------
  function scan(bars, pip, rules, variant) {
    const sweep = rules.sweep_pips * pip, [loH, hiH] = rules.session_utc;
    const groups = new Map();
    bars.forEach((b, i) => { const h = Math.floor(b.t / HOUR) * HOUR; if (!groups.has(h)) groups.set(h, []); groups.get(h).push(i); });
    const out = [];
    for (const [h, idx] of groups) {
      const prev = groups.get(h - HOUR);
      if (!prev || prev.length < rules.min_range_bars) continue;
      const rh = Math.max(...prev.map(i => bars[i].h)), rl = Math.min(...prev.map(i => bars[i].l));
      let sweptHi = false, sweptLo = false, last = null, ext = null;
      for (const i of idx) {
        const b = bars[i], xHi = b.h > rh + sweep, xLo = b.l < rl - sweep;
        if (xHi && xLo) break;
        if (xHi) { ext = last !== "high" ? b.h : Math.max(ext, b.h); sweptHi = true; last = "high"; }
        else if (xLo) { ext = last !== "low" ? b.l : Math.min(ext, b.l); sweptLo = true; last = "low"; }
        const inside = rl < b.c && b.c < rh;
        let ready;
        if (variant === "double") ready = sweptHi && sweptLo;
        else { if (sweptHi && sweptLo) break; ready = sweptHi || sweptLo; }
        if (ready && inside) {
          const d = new Date(b.t), wd = d.getUTCDay(), hr = d.getUTCHours();
          if (wd >= 1 && wd <= 5 && loH <= hr && hr < hiH) out.push({ i, side: last === "low" ? 1 : -1, rh, rl, ext });
          break;
        }
      }
    }
    return out.sort((a, b) => a.i - b.i);
  }

  function simulate(bars, sig, pip, costPips, rules) {
    const eI = sig.i + 1;
    if (eI >= bars.length || bars[eI].t - bars[sig.i].t > 3 * MIN5) return null;
    const side = sig.side, entry = bars[eI].o;
    const stop = sig.ext - side * rules.stop_buffer_pips * pip;
    const target = side === 1 ? sig.rh : sig.rl;
    const risk = (entry - stop) * side;
    if (risk <= 0) return "entry beyond stop";
    const eps = pip * 1e-6;   // float tolerance, as in fx.py
    if (risk < rules.min_stop_pips * pip - eps) return "stop too tight";
    if ((target - entry) * side < rules.min_rr * risk - eps) return "target too close";
    let exitPx = null, reason = null, j = eI;
    const last = Math.min(bars.length - 1, eI + rules.max_hold_bars - 1);
    while (j <= last) {
      const b = bars[j];
      if (j > eI && b.t - bars[j - 1].t > 3 * MIN5) { exitPx = bars[j - 1].c; reason = "gap"; j -= 1; break; }
      const hitStop = side === 1 ? b.l <= stop : b.h >= stop;
      const hitTgt = side === 1 ? b.h >= target : b.l <= target;
      if (hitStop) { exitPx = side === 1 ? Math.min(b.o, stop) : Math.max(b.o, stop); reason = "stop"; break; }
      if (hitTgt) { exitPx = side === 1 ? Math.max(b.o, target) : Math.min(b.o, target); reason = "target"; break; }
      j += 1;
    }
    if (exitPx === null) {
      if (eI + rules.max_hold_bars - 1 > bars.length - 1) return { open: true, entry_i: eI, entry, stop, target, side, risk };
      j = last; exitPx = bars[j].c; reason = "time";
    }
    const gross = (exitPx - entry) * side / risk, costR = costPips * pip / risk;
    return { signal_i: sig.i, entry_i: eI, exit_i: j, side, entry, stop, target, exit: exitPx, reason, risk,
      risk_pips: risk / pip, rr: (target - entry) * side / risk, gross_r: gross, cost_r: costR, r: gross - costR };
  }

  function run(bars, pip, costPips, rules, variant) {
    const trades = [], skips = {}; let busy = -1, open = null;
    for (const s of scan(bars, pip, rules, variant)) {
      if (s.i <= busy) { skips["trade already open"] = (skips["trade already open"] || 0) + 1; continue; }
      const t = simulate(bars, s, pip, costPips, rules);
      if (t === null) continue;
      if (typeof t === "string") { skips[t] = (skips[t] || 0) + 1; continue; }
      if (t.open) { open = { ...t, signal_i: s.i }; break; }
      trades.push(t); busy = t.exit_i;
    }
    return { trades, skips, open };
  }

  const core = { scan, simulate, run, DEFAULT_RULES, DEFAULT_PAIRS };
  if (typeof module !== "undefined" && module.exports) module.exports = core;
  if (typeof document === "undefined") return;

  // ---------- page ----------
  const DATA_URL = "data/fx/fx.json";
  const KEY_KEY = "edgeFxTwelveDataKeyV1", SET_KEY = "edgeFxSettingsV1", NOTIFY_KEY = "edgeFxNotifyV1";
  const TD_URL = "https://api.twelvedata.com/time_series";
  const VERDICT = { supported: "Edge supported", weak: "Weak evidence", no_edge: "No edge", negative: "Negative", insufficient: "Too few" };
  const $ = s => document.querySelector(s);
  const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const fmt = (v, d = 2) => (v === null || v === undefined || Number.isNaN(v)) ? "—" : Number(v).toLocaleString("en-US", { minimumFractionDigits: d, maximumFractionDigits: d });
  const signed = (v, d = 2) => v === null || v === undefined ? "—" : `<span class="${v > 0 ? "pos" : v < 0 ? "neg" : ""}">${v > 0 ? "+" : ""}${fmt(v, d)}</span>`;
  const px = (v, pip) => v === null || v === undefined ? "—" : Number(v).toFixed(pip >= 0.01 ? 3 : 5);
  const hhmm = t => new Date(t).toISOString().slice(11, 16);
  const ist = t => new Date(t + 5.5 * HOUR).toISOString().slice(11, 16);
  const tsLabel = s => s ? `${s.slice(5, 10)} ${s.slice(11, 16)}` : "—";
  let D = null, LIVE = {}, liveTimer = null, tradesTab = "ALL", lastFetch = null, liveError = null, seen = new Set();

  const rules = () => (D && D.rules) || DEFAULT_RULES;
  const pairs = () => (D && D.pairs && D.pairs.length ? D.pairs : DEFAULT_PAIRS);

  function settings() {
    let s = {};
    try { s = JSON.parse(localStorage.getItem(SET_KEY)) || {}; } catch { /* defaults */ }
    return { account: Number(s.account) > 0 ? Number(s.account) : 10000, riskPct: Number(s.riskPct) > 0 ? Number(s.riskPct) : 0.5 };
  }
  const apiKey = () => { try { return localStorage.getItem(KEY_KEY) || ""; } catch { return ""; } };

  function notice(kind, title, body) {
    return `<div class="notice notice-${kind}"><span class="notice-symbol">${kind === "warning" ? "!" : "i"}</span><div><strong>${esc(title)}</strong><p>${body}</p></div></div>`;
  }

  function inSession(t) {
    const d = new Date(t), wd = d.getUTCDay(), h = d.getUTCHours(), [a, b] = rules().session_utc;
    return wd >= 1 && wd <= 5 && h >= a && h < b;
  }

  // ---------- live ----------
  function parseTd(series) {
    if (!series || series.status === "error" || !Array.isArray(series.values)) return { error: series?.message || "no data" };
    const now = Date.now();
    const bars = series.values.map(v => ({ t: Date.parse(v.datetime.replace(" ", "T") + "Z"), o: +v.open, h: +v.high, l: +v.low, c: +v.close }))
      .filter(b => Number.isFinite(b.t) && b.t % MIN5 === 0 && b.t + MIN5 <= now && [b.o, b.h, b.l, b.c].every(Number.isFinite))
      .sort((a, b) => a.t - b.t);
    return { bars };
  }

  async function fetchLive() {
    const key = apiKey();
    if (!key) return;
    const P = pairs();
    const url = `${TD_URL}?symbol=${encodeURIComponent(P.map(p => p.td_symbol).join(","))}&interval=5min&outputsize=48&timezone=UTC&apikey=${encodeURIComponent(key)}`;
    $("#fxLiveStatus").textContent = "Fetching…";
    try {
      const r = await fetch(url, { cache: "no-store" });
      const j = await r.json();
      if (j.status === "error" || j.code) throw new Error(j.message || `HTTP ${r.status}`);
      LIVE = {};
      for (const p of P) {
        const series = P.length === 1 ? j : j[p.td_symbol];
        LIVE[p.pair] = parseTd(series);
      }
      liveError = null; lastFetch = Date.now();
    } catch (e) { liveError = e.message; }
    renderLive();
  }

  function schedule() {
    clearTimeout(liveTimer);
    if (!apiKey()) return;
    const now = Date.now();
    const next = Math.floor(now / MIN5) * MIN5 + MIN5 + 25 * 1000;   // 25 s after each 5-minute close
    liveTimer = setTimeout(async () => {
      if (inSession(Date.now()) && document.visibilityState === "visible") await fetchLive();
      else renderLive();
      schedule();
    }, next - now);
  }

  function hourState(bars, pip) {
    // Where the current sweep hour stands, for the card's progress line.
    const R = rules(); if (!bars.length) return null;
    const lastT = bars[bars.length - 1].t, h = Math.floor(lastT / HOUR) * HOUR;
    const prev = bars.filter(b => b.t >= h - HOUR && b.t < h), cur = bars.filter(b => b.t >= h);
    if (prev.length < R.min_range_bars) return { h, note: "Range hour incomplete in this feed" };
    const rh = Math.max(...prev.map(b => b.h)), rl = Math.min(...prev.map(b => b.l)), sw = R.sweep_pips * pip;
    let hiAt = null, loAt = null, both = false;
    for (const b of cur) {
      const xh = b.h > rh + sw, xl = b.l < rl - sw;
      if (xh && xl) { both = true; break; }
      if (xh && hiAt === null) hiAt = b.t;
      if (xl && loAt === null) loAt = b.t;
    }
    return { h, rh, rl, hiAt, loAt, ambiguous: both, bars: cur.length };
  }

  function sizing(p, entry, stop) {
    const { account, riskPct } = settings();
    const budget = account * riskPct / 100;
    const quoteUsd = p.pair.endsWith("USD") ? 1 : 1 / entry;   // value in USD of one unit of the quote currency
    const units = budget / (Math.abs(entry - stop) * quoteUsd);
    return { budget, lots: Math.floor(units / 1000) / 100 };
  }

  function liveCard(p) {
    const L = LIVE[p.pair];
    const R = rules();
    if (!L) return `<article class="panel g-card"><div class="g-row"><h3>${p.pair}</h3><span class="metric-tag neutral">NO DATA</span></div></article>`;
    if (L.error) return `<article class="panel g-card"><div class="g-row"><h3>${p.pair}</h3><span class="metric-tag warning">ERROR</span></div><p>${esc(L.error)}</p></article>`;
    const bars = L.bars, last = bars[bars.length - 1];
    if (!last) return `<article class="panel g-card"><div class="g-row"><h3>${p.pair}</h3><span class="metric-tag neutral">NO BARS</span></div></article>`;
    const res = run(bars, p.pip, p.cost_pips, R, "double");
    const sigs = scan(bars, p.pip, R, "double");
    const recent = sigs.filter(s => last.t - bars[s.i].t <= 2 * HOUR);
    const hs = hourState(bars, p.pip);
    let tag = "WAITING", kind = "neutral", body = "";
    const latestSig = recent[recent.length - 1];
    if (latestSig && latestSig.i === bars.length - 1) {
      // Signal on the bar that just closed: entry is the open of the bar now forming.
      const s = latestSig, entryRef = last.c, stop = s.ext - s.side * R.stop_buffer_pips * p.pip, target = s.side === 1 ? s.rh : s.rl;
      const risk = (entryRef - stop) * s.side, rr = (target - entryRef) * s.side / risk, z = risk > 0 ? sizing(p, entryRef, stop) : null;
      const ok = risk >= R.min_stop_pips * p.pip - p.pip * 1e-6 && rr >= R.min_rr - 1e-6;
      tag = ok ? (s.side === 1 ? "BUY NOW" : "SELL NOW") : "SIGNAL, SKIP"; kind = ok ? "warning" : "neutral";
      body = `<div class="g-kv">
          <div><span>ENTRY ≈</span><strong>${px(entryRef, p.pip)}</strong></div>
          <div><span>STOP</span><strong class="neg">${px(stop, p.pip)}</strong></div>
          <div><span>TARGET</span><strong class="pos">${px(target, p.pip)}</strong></div>
          <div><span>RISK</span><strong>${fmt(risk / p.pip, 1)} pips</strong></div>
          <div><span>REWARD : RISK</span><strong>${fmt(rr, 1)}</strong></div>
          <div><span>SIZE</span><strong>${z ? `${fmt(z.lots, 2)} lots` : "—"}</strong></div>
        </div>
        <p>Both sides of the ${hhmm(s.i >= 0 ? Math.floor(bars[s.i].t / HOUR) * HOUR - HOUR : 0)} UTC candle were swept; the ${hhmm(bars[s.i].t)} bar closed back inside. ${s.side === 1 ? "Low" : "High"} swept last, so ${s.side === 1 ? "long" : "short"} to the ${s.side === 1 ? "range high" : "range low"}. ${ok ? `Exit after ${R.max_hold_bars * 5} minutes if neither level is hit. Risk $${fmt(z.budget, 0)}.` : risk <= 0 ? "Price is already beyond the stop: skip." : rr < R.min_rr ? "Target is less than 1R away: skip." : "Stop is under the minimum distance: skip."}</p>`;
    } else if (res.open && last.t - bars[res.open.signal_i].t <= 2 * HOUR) {
      const o = res.open, nowR = (last.c - o.entry) * o.side / o.risk;
      tag = "IN TRADE"; kind = "warning";
      body = `<p>${o.side === 1 ? "Long" : "Short"} from ${hhmm(bars[o.entry_i].t)} UTC at ${px(o.entry, p.pip)}, stop ${px(o.stop, p.pip)}, target ${px(o.target, p.pip)}. ${signed(nowR)} R now, ${o.entry_i + R.max_hold_bars - bars.length} bars left.</p>`;
    } else {
      const done = res.trades.filter(t => last.t - bars[t.signal_i].t <= 2 * HOUR).pop();
      if (done) body += `<p>Last signal ${hhmm(bars[done.signal_i].t)} UTC: ${done.side === 1 ? "long" : "short"}, ${done.reason}, ${signed(done.r)} R after costs.</p>`;
      if (hs && hs.rh !== undefined) {
        const st = hs.ambiguous ? "one bar swept both sides: no trade this hour" :
          hs.hiAt && hs.loAt ? `both sides swept (high ${hhmm(hs.hiAt)}, low ${hhmm(hs.loAt)}); waiting for a close inside` :
          hs.hiAt ? `high swept at ${hhmm(hs.hiAt)}; low not yet` : hs.loAt ? `low swept at ${hhmm(hs.loAt)}; high not yet` : "neither side swept yet";
        if (hs.hiAt && hs.loAt && !hs.ambiguous) { tag = "BOTH SWEPT"; kind = "warning"; }
        else if (hs.hiAt || hs.loAt) tag = "ONE SIDE SWEPT";
        body += `<p>Range ${hhmm(hs.h - HOUR)} UTC candle: ${px(hs.rl, p.pip)} – ${px(hs.rh, p.pip)} (${fmt((hs.rh - hs.rl) / p.pip, 1)} pips). This hour: ${st}.</p>`;
      } else if (hs) body += `<p>${esc(hs.note)}.</p>`;
    }
    const sig = latestSig ? `${p.pair}-${bars[latestSig.i].t}` : null;
    if (sig && latestSig.i === bars.length - 1 && !seen.has(sig)) { seen.add(sig); notify(p.pair, latestSig.side); }
    return `<article class="panel g-card ${kind === "warning" ? "is-active" : ""}">
        <div class="g-row"><h3>${p.pair} <span class="muted" style="font-weight:500">${px(last.c, p.pip)}</span></h3><span class="metric-tag ${kind}">${tag}</span></div>
        ${body}
        <div class="g-row"><span class="muted" style="font-size:10px">Last bar ${hhmm(last.t)} UTC (${ist(last.t)} IST)</span><span class="muted" style="font-size:10px">cost ${fmt(p.cost_pips, 1)} pips</span></div>
      </article>`;
  }

  function notify(pair, side) {
    try {
      if (localStorage.getItem(NOTIFY_KEY) === "1" && "Notification" in window && Notification.permission === "granted")
        new Notification(`${pair}: double-sweep CRT ${side === 1 ? "long" : "short"}`, { body: "Signal on the 5-minute bar that just closed." });
    } catch { /* notifications unavailable */ }
  }

  function renderLive() {
    const key = apiKey(), now = Date.now();
    $("#fxKey").value = key ? "••••••••" + key.slice(-4) : "";
    $("#fxNotify").checked = (() => { try { return localStorage.getItem(NOTIFY_KEY) === "1"; } catch { return false; } })();
    const [a, b] = rules().session_utc;
    const sess = inSession(now) ? `In session (${a}:00–${b}:00 UTC). Refreshes 25 s after every 5-minute close.`
      : `Outside the signal window (${a}:00–${b}:00 UTC, ${ist(a * HOUR)}–${ist(b * HOUR)} IST, Monday–Friday). Automatic refresh is paused; use Refresh to look anyway.`;
    if (!key) {
      $("#fxLiveStatus").textContent = "No API key";
      $("#fxLive").innerHTML = `<div class="empty-state">Live signals need a free Twelve Data API key (twelvedata.com → sign up → API key). It is stored only in this browser and sent only to Twelve Data. The backtest below works without it.</div>`;
      return;
    }
    $("#fxLiveStatus").textContent = liveError ? `Error: ${liveError}` : lastFetch ? `Updated ${hhmm(lastFetch)} UTC. ${sess}` : sess;
    $("#fxLive").innerHTML = Object.keys(LIVE).length ? pairs().map(liveCard).join("") : `<div class="empty-state">Press Refresh to load the last four hours of 5-minute bars.</div>`;
  }

  // ---------- backtest ----------
  function renderNotices() {
    const parts = [notice("warning", "Check the law before trading these pairs from India",
      "Under FEMA, Indian residents may trade forex only on recognised Indian exchanges (NSE, BSE, MSE) through a SEBI-registered broker. Of these seven pairs, only EUR-USD, GBP-USD and USD-JPY are listed there, as futures and options; since 2024 the RBI also expects an underlying currency exposure. Online forex/CFD brokers that accept Indian residents are on the RBI's Alert List, and funding them breaks FEMA. This page is research on price behaviour, not a route to trade.")];
    if (D) {
      if (D.status === "stale") parts.push(notice("warning", "Backtest data is stale", "The newest stored bar is more than four days old. The live scanner is unaffected."));
      if (D.status === "no_data") parts.push(notice("warning", "No history yet", "The daily workflow downloads 60 days of 5-minute bars on its first run."));
      for (const w of D.warnings || []) parts.push(notice("info", "Data note", esc(w)));
    }
    $("#fxNotices").innerHTML = parts.join("");
  }

  function metric(label, icon, value, foot, tag, tagKind) {
    return `<article class="metric-card"><div class="metric-top"><span>${label}</span><span class="metric-icon amber">${icon}</span></div><div class="metric-value">${value}</div><div class="metric-foot"><span class="metric-muted">${foot}</span><span class="metric-tag ${tagKind}">${tag}</span></div></article>`;
  }

  function renderMetrics() {
    const S = D.summary || {}, d = S.double?.stats || {}, s1 = S.single?.stats || {};
    const vk = { supported: "positive", weak: "warning", negative: "warning" };
    $("#fxMetrics").innerHTML = [
      metric("DOUBLE SWEEP · ALL PAIRS", "⇅", `${signed(d.mean_r)} R`, `${d.n || 0} trades · win ${fmt(d.win_rate, 0)}%`, VERDICT[S.double?.verdict] || "—", vk[S.double?.verdict] || "neutral"),
      metric("BEFORE COSTS", "±", `${signed(d.gross_mean_r)} R`, `costs take ${fmt(d.avg_cost_r)} R a trade`, "Spread + commission", "neutral"),
      metric("SINGLE SWEEP (COMPARISON)", "↕", `${signed(s1.mean_r)} R`, `${s1.n || 0} trades · win ${fmt(s1.win_rate, 0)}%`, VERDICT[S.single?.verdict] || "—", vk[S.single?.verdict] || "neutral"),
      metric("HISTORY", "⌚", `${Math.max(0, ...(D.pairs || []).map(p => p.days || 0))} days`, `latest ${tsLabel(D.latest_bar_utc)} UTC`, "5-min bars", "neutral"),
    ].join("");
  }

  function evRow(name, st, v, why, extra) {
    const halves = st.first_half_mean_r === undefined || st.first_half_mean_r === null ? "—" : `${signed(st.first_half_mean_r)} / ${signed(st.second_half_mean_r)}`;
    return `<tr><td><strong>${name}</strong></td><td>${st.n ?? 0}</td><td>${fmt(st.win_rate, 0)}</td><td>${fmt(st.target_rate, 0)}</td><td>${signed(st.mean_r)}</td><td>${fmt(st.t_stat)}</td>
      <td>${fmt(st.profit_factor)}</td><td>${fmt(st.max_drawdown_r, 1)}</td><td>${extra}</td><td>${halves}</td><td>${v ? `<span class="metric-tag v-${v}" title="${esc(why)}">${VERDICT[v] || v}</span>` : ""}</td></tr>`;
  }

  function renderEvidence() {
    const R = rules(), S = D.summary || {};
    $("#fxEvidenceSub").textContent = `Range = previous H1 candle; signal = first 5-minute close back inside after both sides were swept by more than ${R.sweep_pips} pip, between ${R.session_utc[0]}:00 and ${R.session_utc[1]}:00 UTC. Entry next bar open, stop ${R.stop_buffer_pips} pip beyond the last sweep, target the far side of the range, exit after ${R.max_hold_bars} bars (${R.max_hold_bars * 5} min). Skipped if the stop is under ${R.min_stop_pips} pips or the target under ${R.min_rr}R. R is after each pair's round-trip cost.`;
    const rows = [];
    for (const p of D.pairs || []) {
      const x = p.double; if (!x) { rows.push(`<tr><td><strong>${p.pair}</strong></td><td colspan="10" class="muted">No data</td></tr>`); continue; }
      const st = x.stats;
      rows.push(evRow(p.pair, st, x.verdict, x.verdict_reason, st.n ? `${fmt(st.avg_risk_pips, 1)} pips · ${fmt(st.avg_cost_r)} R` : "—"));
    }
    if (S.double) rows.push(evRow("All pairs · double sweep", S.double.stats, S.double.verdict, S.double.verdict_reason, `${fmt(S.double.stats.avg_cost_r)} R cost`));
    if (S.single) rows.push(evRow(`All pairs · single sweep <span class="muted">(comparison)</span>`, S.single.stats, S.single.verdict, S.single.verdict_reason, `${fmt(S.single.stats.avg_cost_r)} R cost`));
    $("#fxEvidence").innerHTML = rows.join("") || `<tr><td colspan="11" class="muted">No evidence yet.</td></tr>`;

    const sess = S.double?.by_session || {}, sess1 = S.single?.by_session || {};
    const names = [...new Set([...Object.keys(sess), ...Object.keys(sess1)])];
    $("#fxSessions").innerHTML = names.map(n => `<tr><td><strong>${esc(n)}</strong></td><td>${sess[n]?.n ?? 0}</td><td>${signed(sess[n]?.mean_r)}</td><td>${fmt(sess[n]?.win_rate, 0)}</td><td>${sess1[n]?.n ?? 0}</td><td>${signed(sess1[n]?.mean_r)}</td><td>${fmt(sess1[n]?.win_rate, 0)}</td></tr>`).join("")
      || `<tr><td colspan="7" class="muted">No trades yet.</td></tr>`;

    const skipRows = (D.pairs || []).filter(p => p.double).map(p => {
      const s = p.double.skips || {};
      return `<tr><td>${p.pair}</td><td>${s["stop too tight"] || 0}</td><td>${s["target too close"] || 0}</td><td>${s["entry beyond stop"] || 0}</td><td>${s["trade already open"] || 0}</td></tr>`;
    });
    $("#fxSkips").innerHTML = skipRows.join("") || `<tr><td colspan="5" class="muted">—</td></tr>`;
  }

  function renderTrades() {
    const P = (D.pairs || []).filter(p => p.double);
    $("#fxTradeTabs").innerHTML = ["ALL", ...P.map(p => p.pair)].map(k => `<button class="tab ${k === tradesTab ? "active" : ""}" data-id="${k}">${k === "ALL" ? "All pairs" : k}</button>`).join("");
    let list = tradesTab === "ALL" ? P.flatMap(p => p.double.recent || []) : (P.find(p => p.pair === tradesTab)?.double.recent || []);
    list = list.slice().sort((a, b) => b.signal.localeCompare(a.signal)).slice(0, 15);
    const pipOf = pair => (P.find(p => p.pair === pair) || {}).pip || 0.0001;
    $("#fxTrades").innerHTML = list.map(t => `<tr><td>${tsLabel(t.signal)}</td><td>${t.pair}</td><td><span class="metric-tag side-${t.side}">${t.side.toUpperCase()}</span></td>
      <td>${px(t.entry, pipOf(t.pair))}</td><td>${px(t.stop, pipOf(t.pair))}</td><td>${px(t.target, pipOf(t.pair))}</td><td>${fmt(t.risk_pips, 1)}</td><td>${fmt(t.rr, 1)}</td>
      <td>${tsLabel(t.exit_time)}</td><td>${esc(t.reason)}</td><td>${signed(t.r)}</td></tr>`).join("") || `<tr><td colspan="11" class="muted">No completed trades.</td></tr>`;
  }

  function renderNotes() {
    const R = rules();
    $("#fxNotes").innerHTML = [
      "Double-sweep CRT as coded here: the previous one-hour candle is the range. During the next hour, price has to trade beyond both its high and its low; the first 5-minute close back inside the range after that is the signal, against whichever side was swept last, aiming for the other side of the range.",
      "Community versions differ (which timeframe sets the range, whether the second sweep must come in the same hour, entries on a lower-timeframe structure break). These rules were fixed before testing and are not tuned to the data; change them and you need new evidence.",
      "Backtest data: Yahoo Finance 5-minute bars, about 60 days per download, stored and extended by every daily run. Live data: Twelve Data. Both are aggregated quotes, not your broker's feed. A sweep of a pip or two can exist on one feed and not on another, so live signals will not match your chart exactly.",
      `Costs are round-trip pips per pair (${pairs().map(p => `${p.pair} ${p.cost_pips}`).join(", ")}): a typical raw-spread account's spread plus commission at liquid hours. With stops of a few pips, costs are a large share of each R; the "before costs" figure shows how much.`,
      "If one 5-minute bar touches both stop and target, the backtest counts the stop. Gaps through a level fill at the bar's open. Slippage beyond that is not modelled, and it is real on news releases.",
      `Signals only fire ${R.session_utc[0]}:00–${R.session_utc[1]}:00 UTC (${ist(R.session_utc[0] * HOUR)}–${ist(R.session_utc[1] * HOUR)} IST), Monday to Friday: London and the London/New York overlap, when spreads are tightest. The window does not shift for daylight saving.`,
      "Twelve Data's free plan allows 8 requests a minute and 800 a day; each refresh uses one credit per pair (7). Refreshing every 5 minutes through the 9-hour window uses about 760 credits.",
      "Sizing assumes a USD account: lots = risk ÷ (stop distance × pip value), with 1 lot = 100,000 units of the base currency.",
      "Research only. No orders are placed.",
    ].map(t => `<li>${t}</li>`).join("");
  }

  function renderSettings() {
    const s = settings();
    $("#fxAccount").value = s.account; $("#fxRisk").value = s.riskPct;
  }

  function render() {
    renderNotices(); renderSettings(); renderNotes();
    if (D) { renderMetrics(); renderEvidence(); renderTrades(); }
    renderLive();
  }

  function bind() {
    $("#mobileMenu").addEventListener("click", () => $("#sidebar").classList.toggle("open"));
    $("#fxKeySave").addEventListener("click", () => {
      const v = $("#fxKey").value.trim();
      try { if (v && !v.startsWith("••")) localStorage.setItem(KEY_KEY, v); else if (!v) localStorage.removeItem(KEY_KEY); } catch { /* private mode */ }
      LIVE = {}; renderLive(); if (apiKey()) { fetchLive(); schedule(); }
    });
    $("#fxKeyClear").addEventListener("click", () => { try { localStorage.removeItem(KEY_KEY); } catch { /* */ } LIVE = {}; clearTimeout(liveTimer); renderLive(); });
    $("#fxRefresh").addEventListener("click", () => fetchLive());
    $("#fxNotify").addEventListener("change", async e => {
      let on = e.target.checked;
      if (on && "Notification" in window && Notification.permission !== "granted") on = (await Notification.requestPermission()) === "granted";
      try { localStorage.setItem(NOTIFY_KEY, on ? "1" : "0"); } catch { /* */ }
      e.target.checked = on;
    });
    const onSet = () => {
      const a = Number($("#fxAccount").value), r = Number($("#fxRisk").value);
      if (a > 0 && r > 0 && r <= 5) { try { localStorage.setItem(SET_KEY, JSON.stringify({ account: a, riskPct: r })); } catch { /* */ } renderLive(); }
    };
    $("#fxAccount").addEventListener("change", onSet); $("#fxRisk").addEventListener("change", onSet);
    $("#fxTradeTabs").addEventListener("click", e => { const b = e.target.closest("[data-id]"); if (b) { tradesTab = b.dataset.id; renderTrades(); } });
    document.addEventListener("visibilitychange", () => { if (document.visibilityState === "visible" && apiKey() && inSession(Date.now()) && (!lastFetch || Date.now() - lastFetch > MIN5)) fetchLive(); });
  }

  bind();
  render();
  fetch(DATA_URL, { cache: "no-cache" })
    .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
    .then(j => { D = j; render(); if (apiKey()) { fetchLive(); schedule(); } })
    .catch(err => {
      $("#fxNotices").insertAdjacentHTML("beforeend", notice("warning", "Backtest data not published yet", `Could not load ${DATA_URL} (${esc(err.message)}). The workflow builds it on its next run.`));
      if (apiKey()) { fetchLive(); schedule(); }
    });
})(this);
