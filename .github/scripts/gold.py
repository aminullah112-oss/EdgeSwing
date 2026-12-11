#!/usr/bin/env python3
"""Gold swing-trading research page: data, setups and backtest evidence.

Gold is traded on NSE through gold ETFs (EQ series in the cash-market bhavcopy). The main
pipeline drops every ETF from data/history.csv, so this script keeps its own small store:

    data/gold/history.csv   raw (unadjusted) daily bars for gold ETFs, from January 2013
    data/gold/state.json    backfill cursor (earliest date already checked)
    data/gold/gold.json     published page data (signals, evidence, chart, ETF liquidity)

Signals and the backtest run on GOLDBEES (Nippon India ETF Gold BeES), the oldest and most
liquid gold ETF. Its 1:100 unit split is detected from the price series and back-adjusted.

Short setups mirror the long ones. A gold ETF cannot be held short overnight in the cash
market, so short signals are meant for MCX gold futures; GOLDBEES serves as the price proxy
(both track the domestic gold price) and the short side carries a higher cost assumption.

Each run:
  1. downloads bhavcopies for sessions after the latest stored date (normally one file);
  2. spends up to GOLD_BACKFILL_SECONDS (default 900) walking backwards towards 2013-01-01,
     so the first few runs build the long history without blowing the workflow timeout;
  3. rebuilds gold.json.

Usage:
    python gold.py            # update + build
    python gold.py build      # build only, from stored history (no downloads)
Research only: no orders, no broker connection.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import math
import os
import sys
import time
from pathlib import Path
from statistics import mean, median, pstdev
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import update_nse_data as core  # noqa: E402

GOLD_DIR = core.DATA_DIR / "gold"
HISTORY_PATH = GOLD_DIR / "history.csv"
STATE_PATH = GOLD_DIR / "state.json"
OUTPUT_PATH = GOLD_DIR / "gold.json"

PRIMARY = "GOLDBEES"
HISTORY_START = dt.date(2013, 1, 1)
# Gold ETFs that traded on NSE but may no longer be in the current ETF list.
KNOWN_GOLD_ETFS = {
    "GOLDBEES", "GOLDSHARE", "KOTAKGOLD", "RELGOLD", "SBIGETS", "SETFGOLD", "HDFCMFGETF",
    "HDFCGOLD", "AXISGOLD", "GOLDIETF", "BSLGOLDETF", "IDBIGOLD", "CRMFGETF", "QGOLDHALF",
    "IVZINGOLD", "LICMFGOLD", "UNIONGOLD", "GOLD1", "GOLDCASE", "GOLD360", "TATAGOLD",
    "GOLDETF", "MOGOLD", "SBIGOLD", "EGOLD", "HSBCGOLD", "GROWWGOLD", "GOLDADD",
}
NOT_GOLD_ETFS = {"GOLDBND"}  # name contains GOLD but is not a physical-gold ETF

# Trade rules, fixed before testing (no parameter search). Gold moves about a third as much
# as a typical stock per day, so the max hold is 20 sessions instead of the scanner's 10.
RULES = {
    "entry": "next session open after the signal close",
    "stop_atr": 2.0,          # stop = signal close -/+ 2 x ATR(14) for long/short
    "target_r": 2.0,          # target = entry +/- 2R
    "max_hold": 20,           # sessions, exit at that session's close
    "cost_pct": 0.15,         # long round trip (ETF): brokerage, exchange fees, GST and slippage
    "cost_pct_short": 0.20,   # short round trip (MCX futures): adds a possible contract roll and basis noise
    "cooldown": 5,            # a setup must be absent for 5 sessions to fire again
}
MIN_SESSIONS_READY = 250
MAX_STALE_DAYS = 4
CHART_SESSIONS = 260
COMMON_SPLITS = (2, 4, 5, 10, 20, 25, 50, 100)
# Bad-print band: open/high/low more than this far beyond both the previous and the current close
# are clipped. Gold ETF prints include freak trades 10-25% away from the close (thin pre-open
# auction, fat-finger orders) that no one could have traded size at.
PRINT_BAND = 0.04

SETUPS = [
    {"id": "trend_pullback", "name": "Trend pullback to EMA20",
     "rule": "Close > SMA50 > SMA200, the day's low touched EMA20 (within 0.3%) and the close held above it, RSI(14) 40-60.",
     "idea": "Buy a dip inside an established uptrend instead of chasing strength."},
    {"id": "breakout_20", "name": "20-session breakout",
     "rule": "Close above the prior 20-session high, close > SMA200, first close above that high in 5 sessions.",
     "idea": "Donchian-style trend entry; commodities have the longest record for time-series momentum."},
    {"id": "rsi2_dip", "name": "RSI(2) dip in uptrend",
     "rule": "RSI(2) below 10 while the close is above SMA200.",
     "idea": "Short-term mean reversion: buy a 2-3 day sell-off when the long trend is up."},
    {"id": "golden_reclaim", "name": "SMA50 reclaim",
     "rule": "Close crosses back above SMA50 while SMA50 > SMA200.",
     "idea": "Re-entry after a correction that broke the medium trend but not the long one."},
    # Short side: mirror images of the four long setups. Trade via MCX gold futures.
    {"id": "trend_rally_short", "side": "short", "name": "Downtrend rally to EMA20",
     "rule": "Close < SMA50 < SMA200, the day's high touched EMA20 (within 0.3%) and the close stayed below it, RSI(14) 40-60.",
     "idea": "Sell a bounce inside an established downtrend."},
    {"id": "breakdown_20", "side": "short", "name": "20-session breakdown",
     "rule": "Close below the prior 20-session low, close < SMA200, first close below that low in 5 sessions.",
     "idea": "Donchian-style trend entry on the short side."},
    {"id": "rsi2_spike", "side": "short", "name": "RSI(2) spike in downtrend",
     "rule": "RSI(2) above 90 while the close is below SMA200.",
     "idea": "Short-term mean reversion: sell a 2-3 day rally when the long trend is down."},
    {"id": "sma50_loss", "side": "short", "name": "SMA50 loss",
     "rule": "Close crosses back below SMA50 while SMA50 < SMA200.",
     "idea": "Re-entry short after a rally that broke the medium downtrend but not the long one."},
]
for _s in SETUPS:
    _s.setdefault("side", "long")


# ----------------------------------------------------------------------------- storage

def is_gold_symbol(symbol: str, etf_list: set[str]) -> bool:
    if symbol in NOT_GOLD_ETFS:
        return False
    return symbol in KNOWN_GOLD_ETFS or (symbol in etf_list and "GOLD" in symbol)


def load_history() -> list[dict[str, Any]]:
    if not HISTORY_PATH.exists():
        return []
    rows = []
    with open(HISTORY_PATH, newline="", encoding="utf-8") as fh:
        for r in csv.DictReader(fh):
            bar = {"date": r["date"], "symbol": r["symbol"]}
            for k in ("open", "high", "low", "close", "volume"):
                bar[k] = core.num(r[k])
            if core.valid_bar(bar):
                bar["value"] = core.checked_value(core.num(r.get("value")), bar)
                rows.append(bar)
    return rows


def write_history(rows: list[dict[str, Any]]) -> None:
    GOLD_DIR.mkdir(parents=True, exist_ok=True)
    tmp = HISTORY_PATH.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.DictWriter(fh, fieldnames=core.HISTORY_COLUMNS, lineterminator="\n")
        w.writeheader()
        for r in sorted(rows, key=lambda x: (x["date"], x["symbol"])):
            w.writerow({"date": r["date"], "symbol": r["symbol"], "open": f"{r['open']:.2f}",
                        "high": f"{r['high']:.2f}", "low": f"{r['low']:.2f}", "close": f"{r['close']:.2f}",
                        "volume": f"{r['volume']:.0f}", "value": f"{r['value']:.0f}" if r.get("value") else ""})
    tmp.replace(HISTORY_PATH)


def load_state() -> dict[str, Any]:
    try:
        return json.loads(STATE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save_state(state: dict[str, Any]) -> None:
    GOLD_DIR.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(state, indent=2, sort_keys=True) + "\n", encoding="utf-8")


# Errors that mean the file arrived but its content is unusable. Retrying cannot fix these, so the
# backfill records the day and moves on. Anything else (HTTP status, timeout, connection) is treated
# as NSE being unavailable and stops the backfill for this run.
UNREADABLE_MARKERS = ("No valid EQ-series", "Unrecognized NSE", "Series column missing", "contained no CSV",
                      "not a ZIP", "has no header", "BadZipFile", "File is not a zip")


def is_unreadable(exc: Exception) -> bool:
    return any(m in str(exc) for m in UNREADABLE_MARKERS)


def fetch_gold_bars(day: dt.date, etf_list: set[str]) -> list[dict[str, Any]] | None:
    """Gold ETF rows for one session, [] if the session had none, None for a non-trading day."""
    import archive_nse  # local import: only needed when downloading
    bars = archive_nse.fetch_day(day)
    if bars is None:
        return None
    return [b for b in bars if is_gold_symbol(b["symbol"], etf_list)]


def update(rows: list[dict[str, Any]], today: dt.date, budget_s: float) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    etf_list = core.load_cached_etf_symbols()
    state = load_state()
    stored = {(r["date"], r["symbol"]) for r in rows}
    log: dict[str, Any] = {"forward_sessions": 0, "backfill_sessions": 0, "errors": []}
    new: list[dict[str, Any]] = []

    dates = sorted({r["date"] for r in rows})
    # Forward: everything after the latest stored session (or the last 30 days on a first run).
    start = dt.date.fromisoformat(dates[-1]) + dt.timedelta(days=1) if dates else today - dt.timedelta(days=30)
    for day in core.daterange(start, today):
        try:
            bars = fetch_gold_bars(day, etf_list)
        except Exception as exc:  # NSE hiccup: keep what we have, retry next run
            log["errors"].append(f"{day}: {exc}")
            continue
        if bars:
            log["forward_sessions"] += 1
            new.extend(b for b in bars if (b["date"], b["symbol"]) not in stored)
    # Backward: walk from the earliest date already checked towards HISTORY_START.
    cursor_s = state.get("backfilled_to") or (dates[0] if dates else start.isoformat())
    cursor = dt.date.fromisoformat(cursor_s)
    deadline = time.monotonic() + budget_s
    consecutive_errors = 0
    day = cursor - dt.timedelta(days=1)
    while day >= HISTORY_START and time.monotonic() < deadline:
        if day.weekday() >= 5:
            day -= dt.timedelta(days=1)
            continue
        try:
            bars = fetch_gold_bars(day, etf_list)
            consecutive_errors = 0
        except Exception as exc:
            consecutive_errors += 1
            log["errors"].append(f"{day}: {exc}")
            if is_unreadable(exc) and consecutive_errors >= 2:
                # Same unusable file twice: skip the day instead of stalling the backfill on it forever.
                skipped = state.setdefault("unreadable_days", [])
                if day.isoformat() not in skipped:
                    skipped.append(day.isoformat())
                consecutive_errors = 0
                cursor = day
                day -= dt.timedelta(days=1)
                continue
            if consecutive_errors >= 5:
                break  # NSE is blocking us; resume from this day next run
            time.sleep(2.0 * consecutive_errors)
            continue  # retry the same day
        if bars:
            log["backfill_sessions"] += 1
            new.extend(b for b in bars if (b["date"], b["symbol"]) not in stored)
        cursor = day
        day -= dt.timedelta(days=1)
        time.sleep(0.1)
    state["backfilled_to"] = cursor.isoformat()
    state["backfill_complete"] = cursor <= HISTORY_START + dt.timedelta(days=7)
    save_state(state)
    log["backfilled_to"] = state["backfilled_to"]
    log["unreadable_days"] = state.get("unreadable_days", [])
    log["errors"] = log["errors"][:20]
    return core.merge_rows(rows, new), log


# ----------------------------------------------------------------------------- series

def split_adjust(bars: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Back-adjust unit splits. Gold never moves 40% in a day, so a ratio near a common split
    factor between consecutive closes is a split, not a price move."""
    out = [dict(b) for b in bars]
    splits = []
    for i in range(1, len(out)):
        ratio = bars[i - 1]["close"] / bars[i]["close"]
        if ratio < 1.6:
            continue
        factor = min(COMMON_SPLITS, key=lambda f: abs(ratio / f - 1))
        if abs(ratio / factor - 1) > 0.15:
            continue
        splits.append({"date": bars[i]["date"], "factor": factor, "close_before": bars[i - 1]["close"],
                       "close_after": bars[i]["close"]})
        for j in range(i):
            for k in ("open", "high", "low", "close"):
                out[j][k] = out[j][k] / factor
            out[j]["volume"] = out[j]["volume"] * factor
    return out, splits


def clean_prints(bars: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """Clip open/high/low to [lo, hi] = min/max(previous close, close) widened by PRINT_BAND.
    Closes are kept. Returns the cleaned bars and the dates that were changed."""
    out, changed = [], []
    for i, b in enumerate(bars):
        prev = bars[i - 1]["close"] if i else b["close"]
        lo = min(prev, b["close"]) * (1 - PRINT_BAND)
        hi = max(prev, b["close"]) * (1 + PRINT_BAND)
        o = min(max(b["open"], lo), hi)
        h = min(max(b["high"], o, b["close"]), hi)
        l = max(min(b["low"], o, b["close"]), lo)
        if (o, h, l) != (b["open"], b["high"], b["low"]):
            changed.append(b["date"])
        out.append({**b, "open": o, "high": h, "low": l})
    return out, changed


def sma(values: list[float], n: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    s = 0.0
    for i, v in enumerate(values):
        s += v
        if i >= n:
            s -= values[i - n]
        if i >= n - 1:
            out[i] = s / n
    return out


def ema(values: list[float], n: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    k = 2 / (n + 1)
    prev = None
    for i, v in enumerate(values):
        if i == n - 1:
            prev = sum(values[:n]) / n
        elif i >= n:
            prev = v * k + prev * (1 - k)
        out[i] = prev
    return out


def rsi(values: list[float], n: int) -> list[float | None]:
    """Wilder RSI."""
    out: list[float | None] = [None] * len(values)
    if len(values) <= n:
        return out
    gains = [max(values[i] - values[i - 1], 0.0) for i in range(1, len(values))]
    losses = [max(values[i - 1] - values[i], 0.0) for i in range(1, len(values))]
    g, l = sum(gains[:n]) / n, sum(losses[:n]) / n

    def val(g: float, l: float) -> float:
        return 100.0 if l == 0 else 100 - 100 / (1 + g / l)
    out[n] = val(g, l)
    for i in range(n + 1, len(values)):
        g = (g * (n - 1) + gains[i - 1]) / n
        l = (l * (n - 1) + losses[i - 1]) / n
        out[i] = val(g, l)
    return out


def indicators(bars: list[dict[str, Any]]) -> list[dict[str, Any]]:
    c = [b["close"] for b in bars]
    tr = [bars[0]["high"] - bars[0]["low"]] + [
        max(bars[i]["high"], c[i - 1]) - min(bars[i]["low"], c[i - 1]) for i in range(1, len(bars))]
    s20, s50, s200, e20 = sma(c, 20), sma(c, 50), sma(c, 200), ema(c, 20)
    r14, r2, atr = rsi(c, 14), rsi(c, 2), sma(tr, 14)
    out = []
    for i, b in enumerate(bars):
        prior = bars[max(0, i - 20):i]
        out.append({**b, "sma20": s20[i], "sma50": s50[i], "sma200": s200[i], "ema20": e20[i],
                    "rsi14": r14[i], "rsi2": r2[i], "atr": atr[i],
                    "hi20": max(p["high"] for p in prior) if len(prior) == 20 else None,
                    "lo20": min(p["low"] for p in prior) if len(prior) == 20 else None,
                    "sma200_up": s200[i] is not None and i >= 20 and s200[i - 20] is not None and s200[i] > s200[i - 20]})
    return out


def raw_signal(setup: str, rows: list[dict[str, Any]], i: int) -> bool:
    r = rows[i]
    if None in (r["sma50"], r["sma200"], r["ema20"], r["rsi14"], r["rsi2"], r["atr"], r["hi20"], r["lo20"]) or i == 0:
        return False
    p = rows[i - 1]
    c = r["close"]
    if setup == "trend_pullback":
        return (c > r["sma50"] > r["sma200"] and r["low"] <= r["ema20"] * 1.003 and c > r["ema20"]
                and 40 <= r["rsi14"] <= 60)
    if setup == "breakout_20":
        return c > r["hi20"] and c > r["sma200"]
    if setup == "rsi2_dip":
        return r["rsi2"] < 10 and c > r["sma200"]
    if setup == "golden_reclaim":
        return p["sma50"] is not None and p["close"] <= p["sma50"] and c > r["sma50"] and r["sma50"] > r["sma200"]
    if setup == "trend_rally_short":
        return (c < r["sma50"] < r["sma200"] and r["high"] >= r["ema20"] * 0.997 and c < r["ema20"]
                and 40 <= r["rsi14"] <= 60)
    if setup == "breakdown_20":
        return c < r["lo20"] and c < r["sma200"]
    if setup == "rsi2_spike":
        return r["rsi2"] > 90 and c < r["sma200"]
    if setup == "sma50_loss":
        return p["sma50"] is not None and p["close"] >= p["sma50"] and c < r["sma50"] and r["sma50"] < r["sma200"]
    raise ValueError(setup)


def signal_days(setup: str, rows: list[dict[str, Any]]) -> list[int]:
    """Fresh signals only: the raw condition was false for the previous `cooldown` sessions."""
    raw = [raw_signal(setup, rows, i) for i in range(len(rows))]
    cd = RULES["cooldown"]
    return [i for i, on in enumerate(raw) if on and not any(raw[max(0, i - cd):i])]


# ----------------------------------------------------------------------------- backtest

def cost_pct(side: str) -> float:
    return RULES["cost_pct_short"] if side == "short" else RULES["cost_pct"]


def simulate(rows: list[dict[str, Any]], i: int, side: str = "long") -> dict[str, Any] | None:
    """One trade from a signal at the close of rows[i]. None if it cannot be taken.
    A short is the mirror image: stop above, target below, profit when price falls."""
    if i + 1 >= len(rows) or not rows[i]["atr"]:
        return None
    d = -1 if side == "short" else 1
    stop = rows[i]["close"] - d * RULES["stop_atr"] * rows[i]["atr"]
    entry = rows[i + 1]["open"]
    if d * (entry - stop) <= 0:
        return None  # gapped through the stop before entry: no trade
    risk = abs(entry - stop)
    target = entry + d * RULES["target_r"] * risk
    last = min(len(rows) - 1, i + RULES["max_hold"])
    exit_px, exit_i, reason = None, None, None
    for j in range(i + 1, last + 1):
        b = rows[j]
        adverse, favourable = (b["low"], b["high"]) if d == 1 else (b["high"], b["low"])
        if d * (adverse - stop) <= 0:  # stop first if both touched: daily bars cannot tell the order
            exit_px = min(b["open"], stop) if d == 1 else max(b["open"], stop)  # a gap through fills at the open
            exit_i, reason = j, "stop"
            break
        if d * (favourable - target) >= 0:
            exit_px = max(b["open"], target) if d == 1 else min(b["open"], target)
            exit_i, reason = j, "target"
            break
    if exit_px is None:
        if last < i + RULES["max_hold"]:
            return {"open": True, "signal_i": i, "entry": entry, "stop": stop, "target": target, "side": side}
        exit_px, exit_i, reason = rows[last]["close"], last, "time"
    cost = cost_pct(side)
    return {"signal_i": i, "entry_i": i + 1, "exit_i": exit_i, "entry": entry, "stop": stop, "target": target,
            "exit": exit_px, "reason": reason, "side": side,
            "r": d * (exit_px - entry) / risk - cost / 100 * entry / risk,
            "ret_pct": d * (exit_px / entry - 1) * 100 - cost, "hold": exit_i - i}


def run_trades(rows: list[dict[str, Any]], signals: list[int], side: str = "long") -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Sequential, non-overlapping trades: a new signal is ignored while a trade is open, so
    every trade is an independent capital commitment and the t-statistic is not inflated."""
    trades, busy_until, open_trade = [], -1, None
    for i in signals:
        if i <= busy_until:
            continue
        t = simulate(rows, i, side)
        if t is None:
            continue
        if t.get("open"):
            open_trade = t
            break
        trades.append(t)
        busy_until = t["exit_i"]
    return trades, open_trade


def stats(trades: list[dict[str, Any]], rows: list[dict[str, Any]]) -> dict[str, Any]:
    rs = [t["r"] for t in trades]
    n = len(rs)
    if not n:
        return {"n": 0}
    sd = pstdev(rs) if n > 1 else 0.0
    wins = [r for r in rs if r > 0]
    losses = [-r for r in rs if r <= 0]
    eq, peak, mdd = 0.0, 0.0, 0.0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        mdd = max(mdd, peak - eq)
    by_year: dict[str, list[float]] = {}
    for t in trades:
        by_year.setdefault(rows[t["entry_i"]]["date"][:4], []).append(t["r"])
    half = n // 2
    return {
        "n": n, "win_rate": len(wins) / n * 100, "mean_r": mean(rs), "median_r": median(rs),
        "t_stat": mean(rs) / (sd / math.sqrt(n)) if sd > 0 and n > 1 else None,
        "profit_factor": sum(wins) / sum(losses) if losses and sum(losses) > 0 else None,
        "total_r": sum(rs), "max_drawdown_r": mdd, "avg_hold": mean(t["hold"] for t in trades),
        "mean_ret_pct": mean(t["ret_pct"] for t in trades),
        "exits": {k: sum(1 for t in trades if t["reason"] == k) for k in ("target", "stop", "time")},
        "first_half_mean_r": mean(rs[:half]) if half else None,
        "second_half_mean_r": mean(rs[half:]) if n - half else None,
        "by_year": {y: {"n": len(v), "mean_r": mean(v)} for y, v in sorted(by_year.items())},
    }


def verdict(s: dict[str, Any], baseline: dict[str, Any], side: str = "long") -> tuple[str, str]:
    n = s.get("n", 0)
    if n < 30:
        return "insufficient", f"Only {n} trades; at least 30 are needed before reading anything into the result."
    base = baseline.get("mean_r") or 0.0
    t = s.get("t_stat") or 0.0
    halves = (s.get("first_half_mean_r") or 0) > 0 and (s.get("second_half_mean_r") or 0) > 0
    if s["mean_r"] > 0 and t >= 2 and s["mean_r"] > base and halves:
        return "supported", "Positive after costs, t >= 2, beats the every-session baseline and positive in both halves of the sample."
    if s["mean_r"] > 0 and s["mean_r"] > base:
        return "weak", "Positive and above the baseline, but not statistically convincing or not stable across both halves."
    if s["mean_r"] > 0:
        why = "gold rose" if side == "long" else "gold fell"
        return "no_edge", f"Positive only because {why}: it does not beat entering {side} on any session with the same exits."
    return "negative", "Loses money after costs under these trade rules."


# ----------------------------------------------------------------------------- build

def r2(x: Any, d: int = 2) -> Any:
    return None if x is None else round(x, d)


def plan_for(rows: list[dict[str, Any]], i: int, side: str = "long") -> dict[str, Any]:
    r = rows[i]
    d = -1 if side == "short" else 1
    risk = RULES["stop_atr"] * r["atr"]
    return {"side": side, "reference_close": r2(r["close"]), "stop": r2(r["close"] - d * risk),
            "target": r2(r["close"] + d * RULES["target_r"] * risk),
            "risk_per_unit": r2(risk), "risk_pct": r2(risk / r["close"] * 100),
            "note": "Entry is the next session's open; recompute stop distance from the actual fill."}


def watch_notes(rows: list[dict[str, Any]]) -> dict[str, Any]:
    r = rows[-1]
    trend = ("up" if r["close"] > r["sma50"] > r["sma200"] else
             "down" if r["close"] < r["sma50"] < r["sma200"] else "mixed")
    return {
        "trend": trend,
        "above_sma200": r["close"] > r["sma200"],
        "pct_to_hi20": r2((r["hi20"] / r["close"] - 1) * 100),
        "pct_to_lo20": r2((1 - r["lo20"] / r["close"]) * 100),
        "pct_from_ema20": r2((r["close"] / r["ema20"] - 1) * 100),
        "pct_from_sma50": r2((r["close"] / r["sma50"] - 1) * 100),
        "pct_from_sma200": r2((r["close"] / r["sma200"] - 1) * 100),
        "rsi14": r2(r["rsi14"], 1), "rsi2": r2(r["rsi2"], 1),
        "atr_pct": r2(r["atr"] / r["close"] * 100),
    }


def etf_table(raw: list[dict[str, Any]], latest: str) -> list[dict[str, Any]]:
    by: dict[str, list[dict[str, Any]]] = {}
    for b in raw:
        by.setdefault(b["symbol"], []).append(b)
    dates = sorted({b["date"] for b in raw})[-20:]
    out = []
    for sym, bars in by.items():
        bars.sort(key=lambda b: b["date"])
        if bars[-1]["date"] != latest:
            continue
        recent = [b for b in bars if b["date"] in set(dates)]
        turnover = [b["value"] if b.get("value") else b["close"] * b["volume"] for b in recent]
        prev = bars[-2]["close"] if len(bars) > 1 else None
        out.append({"symbol": sym, "close": r2(bars[-1]["close"]),
                    "change_pct": r2((bars[-1]["close"] / prev - 1) * 100) if prev else None,
                    "avg_turnover_cr": r2(sum(turnover) / len(dates) / 1e7),
                    "sessions_traded_20": len(recent)})
    out.sort(key=lambda x: -(x["avg_turnover_cr"] or 0))
    return out


def build(raw: list[dict[str, Any]], today: dt.date, ingest_log: dict[str, Any] | None = None) -> dict[str, Any]:
    warnings: list[str] = []
    primary_raw = sorted((b for b in raw if b["symbol"] == PRIMARY), key=lambda b: b["date"])
    out: dict[str, Any] = {
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "instrument": PRIMARY, "instrument_name": "Nippon India ETF Gold BeES",
        "rules": RULES, "setups": [], "etfs": [], "chart": [], "warnings": warnings,
        "ingest": ingest_log or {},
    }
    if len(primary_raw) < 60:
        out.update(status="insufficient_history", sessions=len(primary_raw),
                   latest_date=primary_raw[-1]["date"] if primary_raw else None)
        warnings.append(f"Only {len(primary_raw)} {PRIMARY} sessions stored; the backfill adds history on each run.")
        return out
    adj, splits = split_adjust(primary_raw)
    adj, clipped = clean_prints(adj)
    rows = indicators(adj)
    latest = rows[-1]["date"]
    age = (today - dt.date.fromisoformat(latest)).days
    status = ("insufficient_history" if len(rows) < MIN_SESSIONS_READY else
              "stale" if age > MAX_STALE_DAYS or age < 0 else "ready")
    if status == "stale":
        warnings.append(f"Latest {PRIMARY} bar is {latest}, {age} days old. Active signals are suppressed.")
    if status == "insufficient_history":
        warnings.append(f"{len(rows)} sessions stored; {MIN_SESSIONS_READY} are needed for SMA200-based setups.")
    if clipped:
        warnings.append(f"{len(clipped)} {PRIMARY} bar(s) had an open, high or low more than {PRINT_BAND:.0%} beyond both the "
                        f"previous and the current close (freak prints, e.g. {', '.join(clipped[-3:])}); those values were "
                        "clipped to that band before indicators and the backtest.")
    for s in splits:
        warnings.append(f"{PRIMARY} 1:{s['factor']} unit split detected on {s['date']} "
                        f"({s['close_before']:.2f} -> {s['close_after']:.2f}); earlier prices divided by {s['factor']}.")

    # Baselines: same exits, entering after every session close (sequentially, when flat), per side.
    eligible = [i for i in range(len(rows)) if rows[i]["atr"] and rows[i]["sma200"]]
    baselines = {side: stats(run_trades(rows, eligible, side)[0], rows) for side in ("long", "short")}
    out["baselines"] = {side: {k: r2(v, 3) if isinstance(v, float) else v for k, v in b.items() if k != "by_year"}
                        for side, b in baselines.items()}
    out["baseline"] = out["baselines"]["long"]

    last_i = len(rows) - 1
    for spec in SETUPS:
        side = spec["side"]
        d = -1 if side == "short" else 1
        sigs = signal_days(spec["id"], rows)
        trades, open_trade = run_trades(rows, sigs, side)
        st = stats(trades, rows)
        v, why = verdict(st, baselines[side], side)
        active = status == "ready" and bool(sigs) and sigs[-1] == last_i
        recent = [{"signal_date": rows[t["signal_i"]]["date"], "entry": r2(t["entry"]), "stop": r2(t["stop"]),
                   "target": r2(t["target"]), "exit_date": rows[t["exit_i"]]["date"], "exit": r2(t["exit"]),
                   "reason": t["reason"], "r": r2(t["r"])} for t in trades[-8:]][::-1]
        open_info = None
        if open_trade:
            j = open_trade["signal_i"]
            cur = rows[-1]["close"]
            risk = abs(open_trade["entry"] - open_trade["stop"])
            open_info = {"signal_date": rows[j]["date"], "entry": r2(open_trade["entry"]), "stop": r2(open_trade["stop"]),
                         "target": r2(open_trade["target"]), "sessions_held": last_i - j,
                         "sessions_left": RULES["max_hold"] - (last_i - j), "open_r": r2(d * (cur - open_trade["entry"]) / risk)}
        out["setups"].append({
            **spec, "active": active, "plan": plan_for(rows, last_i, side) if active else None,
            "open_trade": open_info,
            "last_signal": rows[sigs[-1]]["date"] if sigs else None, "signals_total": len(sigs),
            "stats": {k: (r2(v, 3) if isinstance(v, float) else v) for k, v in st.items() if k != "by_year"},
            "by_year": {y: {"n": d["n"], "mean_r": r2(d["mean_r"], 3)} for y, d in st.get("by_year", {}).items()},
            "verdict": v, "verdict_reason": why, "recent_trades": recent,
            "chart_signals": [rows[i]["date"] for i in sigs if i > last_i - CHART_SESSIONS],
        })

    out["watch"] = watch_notes(rows)
    out["chart"] = [[r["date"], r2(r["open"]), r2(r["high"]), r2(r["low"]), r2(r["close"]),
                     r2(r["ema20"]), r2(r["sma50"]), r2(r["sma200"])] for r in rows[-CHART_SESSIONS:]]
    out["etfs"] = etf_table(raw, latest)
    closes = [r["close"] for r in rows]
    def ret(n: int) -> float | None:
        return r2((closes[-1] / closes[-1 - n] - 1) * 100) if len(closes) > n else None
    out.update(status=status, latest_date=latest, first_date=rows[0]["date"], sessions=len(rows), splits=splits,
               clipped_prints=len(clipped),
               last_close=r2(rows[-1]["close"]), returns={"1w": ret(5), "1m": ret(21), "3m": ret(63), "1y": ret(252)})
    unreadable = (ingest_log or {}).get("unreadable_days", load_state().get("unreadable_days", []))
    if unreadable:
        warnings.append(f"{len(unreadable)} NSE bhavcopy file(s) could not be parsed and were skipped: "
                        f"{', '.join(sorted(unreadable)[:5])}{' ...' if len(unreadable) > 5 else ''}.")
    if not (ingest_log or {}).get("backfill_complete", load_state().get("backfill_complete")):
        warnings.append(f"History back to {rows[0]['date']} so far; the backfill towards {HISTORY_START} continues on later runs. "
                        "Evidence will change as older years arrive.")
    return out


def main(argv: list[str]) -> int:
    today = core.nse_today()
    raw = load_history()
    log = None
    if not (len(argv) > 1 and argv[1] == "build"):
        budget = float(os.environ.get("GOLD_BACKFILL_SECONDS", "900"))
        raw, log = update(raw, today, budget)
        log["backfill_complete"] = load_state().get("backfill_complete", False)
        write_history(raw)
    result = build(raw, today, log)
    GOLD_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(result, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
    active = [s["id"] for s in result["setups"] if s["active"]]
    print(f"gold: status={result['status']} sessions={result.get('sessions')} latest={result.get('latest_date')} "
          f"active={active or 'none'} log={log}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
