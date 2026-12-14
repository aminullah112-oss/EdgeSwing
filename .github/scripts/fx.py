"""Forex scalping page: double-sweep CRT (candle range theory) on 5-minute bars of the seven major pairs.

Rule (identical to fx.js, which runs it live in the browser):
  * Range candle: the previous complete H1 candle (built from 5-minute bars). Its high and low are the range.
  * Sweep hour: the next H1 candle. Walking its 5-minute bars, a bar "sweeps" a side when it trades more than
    `sweep_pips` beyond that edge. A bar that sweeps both sides makes the hour ambiguous and it is skipped.
  * Double sweep: once BOTH sides have been swept inside the sweep hour, the first 5-minute bar that closes back
    inside the range is the signal. Direction: against the side swept last (low swept last -> long).
  * Single sweep (comparison): the first close back inside after only one side has been swept: fade that side.
  * Entry at the next bar's open. Stop `stop_buffer_pips` beyond the extreme of the last sweep. Target: the
    opposite end of the range. Skipped when the stop is under `min_stop_pips` or the target is under `min_rr` x risk.
  * Exit at stop or target, or at the close of the `max_hold_bars`-th bar. A bar touching both counts as the stop.
    Each trade pays the pair's round-trip cost in pips. Signals only between `session_utc` hours, Monday-Friday.
    One trade at a time per pair and variant.

Data: Yahoo Finance 5-minute bars (last 60 days per request), merged into data/fx/<PAIR>.csv so history grows
past Yahoo's window with each daily run.
CLI: `python fx.py` downloads and builds; `python fx.py build` builds from stored history only.
"""
import csv
import datetime as dt
import json
import math
import os
import statistics
import sys
import time
import urllib.request

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
FX_DIR = os.path.join(ROOT, "data", "fx")
OUT = os.path.join(FX_DIR, "fx.json")

# symbol, Yahoo ticker, Twelve Data symbol, pip size, all-in round-trip cost in pips (typical retail ECN:
# raw spread plus commission at liquid hours; outside them spreads widen)
PAIRS = [
    ("EURUSD", "EURUSD=X", "EUR/USD", 0.0001, 1.0),
    ("GBPUSD", "GBPUSD=X", "GBP/USD", 0.0001, 1.4),
    ("USDJPY", "JPY=X", "USD/JPY", 0.01, 1.1),
    ("USDCHF", "CHF=X", "USD/CHF", 0.0001, 1.6),
    ("AUDUSD", "AUDUSD=X", "AUD/USD", 0.0001, 1.2),
    ("USDCAD", "CAD=X", "USD/CAD", 0.0001, 1.6),
    ("NZDUSD", "NZDUSD=X", "NZD/USD", 0.0001, 1.8),
]
YAHOO_URLS = ["https://query1.finance.yahoo.com/v8/finance/chart/{t}?interval=5m&range=60d",
              "https://query2.finance.yahoo.com/v8/finance/chart/{t}?interval=5m&range=60d"]

RULES = {
    "bar_min": 5,
    "session_utc": [7, 16],      # London open to the end of the London/New York overlap
    "sweep_pips": 0.5,
    "stop_buffer_pips": 1.0,
    "min_stop_pips": 4.0,
    "min_rr": 1.0,
    "max_hold_bars": 12,         # one hour
    "min_range_bars": 10,        # the range hour needs 10 of its 12 bars
}
MAX_STALE_DAYS = 4               # weekends close the market for two days
MIN_TRADES = 30
RECENT = 12
BAR = dt.timedelta(minutes=5)
HOUR = dt.timedelta(hours=1)


# ---------- storage ----------
def path_for(sym):
    return os.path.join(FX_DIR, f"{sym}.csv")


def parse_ts(s):
    return dt.datetime.strptime(s, "%Y-%m-%dT%H:%M")


def fmt_ts(t):
    return t.strftime("%Y-%m-%dT%H:%M")


def load(sym):
    p = path_for(sym)
    if not os.path.exists(p):
        return []
    with open(p, newline="") as f:
        return [{"t": parse_ts(r["t"]), "o": float(r["o"]), "h": float(r["h"]), "l": float(r["l"]), "c": float(r["c"])}
                for r in csv.DictReader(f)]


def write(sym, bars):
    """Prices are stored to a tenth of a pip (5 decimals, 3 for JPY pairs), which keeps the CSVs small."""
    pip = next((p[3] for p in PAIRS if p[0] == sym), 0.0001)
    dec = 3 if pip >= 0.01 else 5
    os.makedirs(FX_DIR, exist_ok=True)
    tmp = path_for(sym) + ".tmp"
    with open(tmp, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["t", "o", "h", "l", "c"])
        for b in bars:
            w.writerow([fmt_ts(b["t"]), *(f"{b[k]:.{dec}f}" for k in "ohlc")])
    os.replace(tmp, path_for(sym))


def valid(b):
    return all(isinstance(b[k], float) and math.isfinite(b[k]) and b[k] > 0 for k in "ohlc") and \
        b["l"] <= min(b["o"], b["c"]) and b["h"] >= max(b["o"], b["c"])


# ---------- download ----------
def get_json(url, tries=3):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (research script)", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except Exception as e:  # noqa: BLE001 - network errors of any kind are retried, then reported
            last = e
            time.sleep(2 * (i + 1))
    raise last


def parse_yahoo(j, now):
    """Yahoo chart JSON -> complete 5-minute bars (UTC, naive). Drops nulls and the bar still forming."""
    res = (j.get("chart") or {}).get("result") or []
    if not res:
        raise ValueError("no chart result")
    r = res[0]
    ts = r.get("timestamp") or []
    q = (r.get("indicators") or {}).get("quote") or [{}]
    q = q[0]
    out = []
    for i, t in enumerate(ts):
        try:
            b = {"t": dt.datetime.fromtimestamp(t, dt.timezone.utc).replace(tzinfo=None),
                 "o": q["open"][i], "h": q["high"][i], "l": q["low"][i], "c": q["close"][i]}
        except (KeyError, IndexError):
            continue
        if any(b[k] is None for k in "ohlc"):
            continue
        b.update({k: float(b[k]) for k in "ohlc"})
        b["t"] = b["t"].replace(second=0, microsecond=0)
        if b["t"].minute % 5 or b["t"] + BAR > now:
            continue
        if valid(b):
            out.append(b)
    return out


def merge(old, new):
    by = {b["t"]: b for b in old}
    for b in new:
        by[b["t"]] = b
    return [by[k] for k in sorted(by)]


def update(now=None, fetch=None):
    now = now or dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    fetch = fetch or get_json
    errors = {}
    for sym, yt, *_ in PAIRS:
        got = None
        for u in YAHOO_URLS:
            try:
                got = parse_yahoo(fetch(u.format(t=yt)), now)
                break
            except Exception as e:  # noqa: BLE001
                errors[sym] = f"{type(e).__name__}: {e}"[:160]
        if got is not None:
            errors.pop(sym, None)
            write(sym, merge(load(sym), got))
        time.sleep(0.5 if fetch is get_json else 0)
    return errors


# ---------- strategy (mirrored in fx.js) ----------
def hour_of(t):
    return t.replace(minute=0)


def scan(bars, pip, rules, variant="double"):
    """Return signals: dicts with index of the signal bar, side (+1 long / -1 short), range and sweep extreme."""
    sweep = rules["sweep_pips"] * pip
    lo_h, hi_h = rules["session_utc"]
    groups = {}
    for i, b in enumerate(bars):
        groups.setdefault(hour_of(b["t"]), []).append(i)
    out = []
    for h, idx in groups.items():
        prev = groups.get(h - HOUR)
        if not prev or len(prev) < rules["min_range_bars"]:
            continue
        rh = max(bars[i]["h"] for i in prev)
        rl = min(bars[i]["l"] for i in prev)
        swept_hi = swept_lo = False
        last = None
        ext = None
        for i in idx:
            b = bars[i]
            x_hi, x_lo = b["h"] > rh + sweep, b["l"] < rl - sweep
            if x_hi and x_lo:
                break
            if x_hi:
                ext = b["h"] if last != "high" else max(ext, b["h"])
                swept_hi, last = True, "high"
            elif x_lo:
                ext = b["l"] if last != "low" else min(ext, b["l"])
                swept_lo, last = True, "low"
            inside = rl < b["c"] < rh
            if variant == "double":
                ready = swept_hi and swept_lo
            else:
                if swept_hi and swept_lo:
                    break
                ready = swept_hi or swept_lo
            if ready and inside:
                t = b["t"]
                if t.weekday() < 5 and lo_h <= t.hour < hi_h:
                    out.append({"i": i, "side": 1 if last == "low" else -1, "rh": rh, "rl": rl, "ext": ext})
                break
    out.sort(key=lambda s: s["i"])
    return out


def simulate(bars, sig, pip, cost_pips, rules):
    """Trade one signal. Returns a trade dict, a skip reason string, or None when the entry bar is missing."""
    e_i = sig["i"] + 1
    if e_i >= len(bars) or bars[e_i]["t"] - bars[sig["i"]]["t"] > 3 * BAR:
        return None
    side = sig["side"]
    entry = bars[e_i]["o"]
    stop = sig["ext"] - side * rules["stop_buffer_pips"] * pip
    target = sig["rh"] if side == 1 else sig["rl"]
    risk = (entry - stop) * side
    if risk <= 0:
        return "entry beyond stop"
    eps = pip * 1e-6   # float tolerance, so a level exactly at the limit counts as meeting it
    if risk < rules["min_stop_pips"] * pip - eps:
        return "stop too tight"
    if (target - entry) * side < rules["min_rr"] * risk - eps:
        return "target too close"
    exit_px = reason = None
    j = e_i
    last = min(len(bars) - 1, e_i + rules["max_hold_bars"] - 1)
    while j <= last:
        b = bars[j]
        if j > e_i and b["t"] - bars[j - 1]["t"] > 3 * BAR:   # data gap: close at the last known price
            exit_px, reason, j = bars[j - 1]["c"], "gap", j - 1
            break
        hit_stop = b["l"] <= stop if side == 1 else b["h"] >= stop
        hit_tgt = b["h"] >= target if side == 1 else b["l"] <= target
        if hit_stop:
            exit_px = min(b["o"], stop) if side == 1 else max(b["o"], stop)
            reason = "stop"
            break
        if hit_tgt:
            exit_px = max(b["o"], target) if side == 1 else min(b["o"], target)
            reason = "target"
            break
        j += 1
    if exit_px is None:
        if e_i + rules["max_hold_bars"] - 1 > len(bars) - 1:
            return {"open": True, "entry_i": e_i, "entry": entry, "stop": stop, "target": target, "side": side}
        j = last
        exit_px, reason = bars[j]["c"], "time"
    gross = (exit_px - entry) * side / risk
    cost_r = cost_pips * pip / risk
    return {"signal_i": sig["i"], "entry_i": e_i, "exit_i": j, "side": side, "entry": entry, "stop": stop,
            "target": target, "exit": exit_px, "reason": reason, "risk_pips": risk / pip,
            "rr": (target - entry) * side / risk, "gross_r": gross, "cost_r": cost_r, "r": gross - cost_r}


def run(bars, pip, cost_pips, rules, variant):
    trades, skips, busy_until, open_trade = [], {}, -1, None
    for s in scan(bars, pip, rules, variant):
        if s["i"] <= busy_until:
            skips["trade already open"] = skips.get("trade already open", 0) + 1
            continue
        t = simulate(bars, s, pip, cost_pips, rules)
        if t is None:
            continue
        if isinstance(t, str):
            skips[t] = skips.get(t, 0) + 1
            continue
        if t.get("open"):
            open_trade = {**t, "signal_i": s["i"]}
            break
        trades.append(t)
        busy_until = t["exit_i"]
    return trades, skips, open_trade


def session_of(t):
    return "London" if t.hour < 12 else "London/NY overlap"


def stats(rs):
    n = len(rs)
    if not n:
        return {"n": 0}
    m = statistics.fmean(rs)
    sd = statistics.stdev(rs) if n > 1 else 0.0
    wins = [r for r in rs if r > 0]
    losses = [-r for r in rs if r < 0]
    eq = peak = dd = 0.0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = max(dd, peak - eq)
    half = n // 2
    return {"n": n, "win_rate": round(100 * len(wins) / n, 1), "mean_r": round(m, 3),
            "median_r": round(statistics.median(rs), 3), "t_stat": round(m / (sd / math.sqrt(n)), 2) if sd > 0 else None,
            "profit_factor": round(sum(wins) / sum(losses), 2) if losses else None, "total_r": round(sum(rs), 2),
            "max_drawdown_r": round(dd, 2),
            "first_half_mean_r": round(statistics.fmean(rs[:half]), 3) if half else None,
            "second_half_mean_r": round(statistics.fmean(rs[half:]), 3) if n - half else None}


def verdict(st):
    n = st.get("n", 0)
    if n < MIN_TRADES:
        return "insufficient", f"{n} trades; needs {MIN_TRADES}."
    m, t = st["mean_r"], st.get("t_stat") or 0
    if m > 0 and t >= 2 and (st["first_half_mean_r"] or 0) > 0 and (st["second_half_mean_r"] or 0) > 0:
        return "supported", f"Mean {m:+.2f}R after costs, t = {t:.2f}, positive in both halves."
    if m < 0 and t <= -2:
        return "negative", f"Mean {m:+.2f}R after costs, t = {t:.2f}."
    if m > 0:
        return "weak", f"Mean {m:+.2f}R after costs but t = {t:.2f} or one half is negative."
    return "no_edge", f"Mean {m:+.2f}R after costs, t = {t:.2f}."


def r6(v):
    return None if v is None else round(v, 6)


def trade_out(bars, t, sym):
    return {"pair": sym, "signal": fmt_ts(bars[t["signal_i"]]["t"]), "side": "long" if t["side"] == 1 else "short",
            "entry": r6(t["entry"]), "stop": r6(t["stop"]), "target": r6(t["target"]), "exit": r6(t["exit"]),
            "exit_time": fmt_ts(bars[t["exit_i"]]["t"]), "reason": t["reason"], "risk_pips": round(t["risk_pips"], 1),
            "rr": round(t["rr"], 2), "cost_r": round(t["cost_r"], 3), "r": round(t["r"], 3)}


def build(now=None, errors=None):
    now = now or dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    errors = errors or {}
    out_pairs, warnings = [], []
    pooled = {"double": [], "single": []}
    by_session = {"double": {}, "single": {}}
    latest = None
    for sym, _yt, td, pip, cost in PAIRS:
        bars = load(sym)
        entry = {"pair": sym, "td_symbol": td, "pip": pip, "cost_pips": cost, "bars": len(bars)}
        if sym in errors:
            warnings.append(f"{sym}: download failed ({errors[sym]}); using stored history.")
        if not bars:
            entry["status"] = "no_data"
            out_pairs.append(entry)
            continue
        last_t = bars[-1]["t"]
        latest = max(latest, last_t) if latest else last_t
        entry.update({"first": fmt_ts(bars[0]["t"]), "last": fmt_ts(last_t), "last_close": bars[-1]["c"],
                      "days": len({b["t"].date() for b in bars})})
        for variant in ("double", "single"):
            trades, skips, open_t = run(bars, pip, cost, RULES, variant)
            for t in trades:
                t["_t"] = bars[t["signal_i"]]["t"]
                by_session[variant].setdefault(session_of(t["_t"]), []).append(t)
            pooled[variant].extend(trades)
            st = stats([t["r"] for t in trades])
            if trades:
                st["avg_risk_pips"] = round(statistics.fmean(t["risk_pips"] for t in trades), 1)
                st["avg_cost_r"] = round(statistics.fmean(t["cost_r"] for t in trades), 3)
                st["avg_rr"] = round(statistics.fmean(t["rr"] for t in trades), 2)
                st["target_rate"] = round(100 * sum(t["reason"] == "target" for t in trades) / len(trades), 1)
            v, why = verdict(st)
            entry[variant] = {"stats": st, "verdict": v, "verdict_reason": why, "skips": skips,
                              "recent": [trade_out(bars, t, sym) for t in trades[-RECENT:]][::-1]}
        entry["status"] = "ready"
        out_pairs.append(entry)
    if latest is None:
        status = "no_data"
    elif (now - latest).days > MAX_STALE_DAYS:
        status = "stale"
        warnings.append(f"Latest 5-minute bar is {fmt_ts(latest)} UTC, more than {MAX_STALE_DAYS} days old.")
    else:
        status = "ready"
    summary = {}
    for variant, ts in pooled.items():
        ts.sort(key=lambda t: t["_t"])
        st = stats([t["r"] for t in ts])
        if ts:
            st["avg_cost_r"] = round(statistics.fmean(t["cost_r"] for t in ts), 3)
            st["gross_mean_r"] = round(statistics.fmean(t["gross_r"] for t in ts), 3)
            st["target_rate"] = round(100 * sum(t["reason"] == "target" for t in ts) / len(ts), 1)
        v, why = verdict(st)
        summary[variant] = {"stats": st, "verdict": v, "verdict_reason": why,
                            "by_session": {k: stats([t["r"] for t in sorted(x, key=lambda t: t["_t"])])
                                           for k, x in sorted(by_session[variant].items())}}
    data = {"generated_at_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "status": status, "latest_bar_utc": fmt_ts(latest) if latest else None, "rules": RULES,
            "source": "Yahoo Finance 5-minute bars", "summary": summary, "pairs": out_pairs, "warnings": warnings}
    os.makedirs(FX_DIR, exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, separators=(",", ":"))
    os.replace(tmp, OUT)
    return data


def main(argv):
    errors = {} if (len(argv) > 1 and argv[1] == "build") else update()
    d = build(errors=errors)
    s = d["summary"]["double"]["stats"]
    print(f"fx: {d['status']}, latest {d['latest_bar_utc']}, double sweep {s.get('n', 0)} trades, mean {s.get('mean_r')}R")
    if errors:
        print("fx download errors:", errors)


if __name__ == "__main__":
    main(sys.argv)
