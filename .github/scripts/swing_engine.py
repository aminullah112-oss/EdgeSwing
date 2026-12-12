#!/usr/bin/env python3
"""Shared swing-trading engine for the gold and BTC research pages.

Indicators, the eight setups (four long, four short mirror images), the trade simulator, the
statistics and the verdict rules live here, so every instrument is judged by identical rules.
Instrument scripts (gold.py, btc.py) own data loading, cleaning, freshness and their page JSON;
they pass their own `rules` dict (stop, target, hold, costs, optional tax) into these functions.
"""
from __future__ import annotations

import math
from statistics import mean, median, pstdev
from typing import Any

SETUPS = [
    {"id": "trend_pullback", "name": "Trend pullback to EMA20",
     "rule": "Close > SMA50 > SMA200, the day's low touched EMA20 (within 0.3%) and the close held above it, RSI(14) 40-60.",
     "idea": "Buy a dip inside an established uptrend instead of chasing strength."},
    {"id": "breakout_20", "name": "20-session breakout",
     "rule": "Close above the prior 20-session high, close > SMA200, first close above that high in 5 sessions.",
     "idea": "Donchian-style trend entry; trend following has the longest record in commodities and crypto."},
    {"id": "rsi2_dip", "name": "RSI(2) dip in uptrend",
     "rule": "RSI(2) below 10 while the close is above SMA200.",
     "idea": "Short-term mean reversion: buy a 2-3 day sell-off when the long trend is up."},
    {"id": "golden_reclaim", "name": "SMA50 reclaim",
     "rule": "Close crosses back above SMA50 while SMA50 > SMA200.",
     "idea": "Re-entry after a correction that broke the medium trend but not the long one."},
    # Short side: mirror images of the four long setups.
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


def signal_days(setup: str, rows: list[dict[str, Any]], rules: dict[str, Any]) -> list[int]:
    """Fresh signals only: the raw condition was false for the previous `cooldown` sessions."""
    raw = [raw_signal(setup, rows, i) for i in range(len(rows))]
    cd = rules["cooldown"]
    return [i for i, on in enumerate(raw) if on and not any(raw[max(0, i - cd):i])]


# ----------------------------------------------------------------------------- backtest

def cost_pct(side: str, rules: dict[str, Any]) -> float:
    return rules.get("cost_pct_short", rules["cost_pct"]) if side == "short" else rules["cost_pct"]


def simulate(rows: list[dict[str, Any]], i: int, side: str, rules: dict[str, Any]) -> dict[str, Any] | None:
    """One trade from a signal at the close of rows[i]. None if it cannot be taken.
    A short is the mirror image: stop above, target below, profit when price falls."""
    if i + 1 >= len(rows) or not rows[i]["atr"]:
        return None
    d = -1 if side == "short" else 1
    stop = rows[i]["close"] - d * rules["stop_atr"] * rows[i]["atr"]
    entry = rows[i + 1]["open"]
    if d * (entry - stop) <= 0:
        return None  # gapped through the stop before entry: no trade
    risk = abs(entry - stop)
    target = entry + d * rules["target_r"] * risk
    last = min(len(rows) - 1, i + rules["max_hold"])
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
        if last < i + rules["max_hold"]:
            return {"open": True, "signal_i": i, "entry": entry, "stop": stop, "target": target, "side": side}
        exit_px, exit_i, reason = rows[last]["close"], last, "time"
    cost = cost_pct(side, rules)
    return {"signal_i": i, "entry_i": i + 1, "exit_i": exit_i, "entry": entry, "stop": stop, "target": target,
            "exit": exit_px, "reason": reason, "side": side,
            "r": d * (exit_px - entry) / risk - cost / 100 * entry / risk,
            "ret_pct": d * (exit_px / entry - 1) * 100 - cost, "hold": exit_i - i}


def run_trades(rows: list[dict[str, Any]], signals: list[int], side: str, rules: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Sequential, non-overlapping trades: a new signal is ignored while a trade is open, so
    every trade is an independent capital commitment and the t-statistic is not inflated."""
    trades, busy_until, open_trade = [], -1, None
    for i in signals:
        if i <= busy_until:
            continue
        t = simulate(rows, i, side, rules)
        if t is None:
            continue
        if t.get("open"):
            open_trade = t
            break
        trades.append(t)
        busy_until = t["exit_i"]
    return trades, open_trade


def stats(trades: list[dict[str, Any]], rows: list[dict[str, Any]], tax_gain_rate: float | None = None) -> dict[str, Any]:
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
        # Where gains are taxed but losses cannot be set off (India's VDA rules for crypto), the
        # after-tax expectancy is what matters: each win shrinks, each loss stays whole.
        **({"after_tax_mean_r": mean(r * (1 - tax_gain_rate) if r > 0 else r for r in rs)}
           if tax_gain_rate is not None else {}),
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


def plan_for(rows: list[dict[str, Any]], i: int, side: str, rules: dict[str, Any]) -> dict[str, Any]:
    r = rows[i]
    d = -1 if side == "short" else 1
    risk = rules["stop_atr"] * r["atr"]
    return {"side": side, "reference_close": r2(r["close"]), "stop": r2(r["close"] - d * risk),
            "target": r2(r["close"] + d * rules["target_r"] * risk),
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


def evaluate(rows: list[dict[str, Any]], status: str, rules: dict[str, Any], setups: list[dict[str, Any]] | None = None,
             chart_sessions: int = 260) -> dict[str, Any]:
    """Backtest every setup and both baselines on indicator rows; flag setups that fire on the last bar."""
    setups = setups or SETUPS
    tax = rules.get("tax_gain_rate")
    eligible = [i for i in range(len(rows)) if rows[i]["atr"] and rows[i]["sma200"]]
    baselines = {side: stats(run_trades(rows, eligible, side, rules)[0], rows, tax) for side in ("long", "short")}
    out: dict[str, Any] = {
        "baselines": {side: {k: r2(v, 3) if isinstance(v, float) else v for k, v in b.items() if k != "by_year"}
                      for side, b in baselines.items()},
        "setups": [],
    }
    last_i = len(rows) - 1
    for spec in setups:
        side = spec["side"]
        d = -1 if side == "short" else 1
        sigs = signal_days(spec["id"], rows, rules)
        trades, open_trade = run_trades(rows, sigs, side, rules)
        st = stats(trades, rows, tax)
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
                         "sessions_left": rules["max_hold"] - (last_i - j), "open_r": r2(d * (cur - open_trade["entry"]) / risk)}
        out["setups"].append({
            **spec, "active": active, "plan": plan_for(rows, last_i, side, rules) if active else None,
            "open_trade": open_info,
            "last_signal": rows[sigs[-1]]["date"] if sigs else None, "signals_total": len(sigs),
            "stats": {k: (r2(v, 3) if isinstance(v, float) else v) for k, v in st.items() if k != "by_year"},
            "by_year": {y: {"n": yd["n"], "mean_r": r2(yd["mean_r"], 3)} for y, yd in st.get("by_year", {}).items()},
            "verdict": v, "verdict_reason": why, "recent_trades": recent,
            "chart_signals": [rows[i]["date"] for i in sigs if i > last_i - chart_sessions],
        })
    return out


def chart_rows(rows: list[dict[str, Any]], n: int = 260) -> list[list[Any]]:
    return [[r["date"], r2(r["open"]), r2(r["high"]), r2(r["low"]), r2(r["close"]),
             r2(r["ema20"]), r2(r["sma50"]), r2(r["sma200"])] for r in rows[-n:]]


def trailing_returns(rows: list[dict[str, Any]], periods: dict[str, int]) -> dict[str, float | None]:
    closes = [r["close"] for r in rows]
    return {k: r2((closes[-1] / closes[-1 - n] - 1) * 100) if len(closes) > n else None for k, n in periods.items()}
