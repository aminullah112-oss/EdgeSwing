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
import os
import sys
import time
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import swing_engine as engine  # noqa: E402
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

SETUPS = engine.SETUPS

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


# Engine functions bound to gold's rules (kept under their old names for callers and tests).
sma, ema, rsi, indicators, raw_signal, stats, verdict, r2, watch_notes = (
    engine.sma, engine.ema, engine.rsi, engine.indicators, engine.raw_signal, engine.stats, engine.verdict,
    engine.r2, engine.watch_notes)


def signal_days(setup: str, rows: list[dict[str, Any]]) -> list[int]:
    return engine.signal_days(setup, rows, RULES)


def simulate(rows: list[dict[str, Any]], i: int, side: str = "long") -> dict[str, Any] | None:
    return engine.simulate(rows, i, side, RULES)


def run_trades(rows: list[dict[str, Any]], signals: list[int], side: str = "long"):
    return engine.run_trades(rows, signals, side, RULES)


def plan_for(rows: list[dict[str, Any]], i: int, side: str = "long") -> dict[str, Any]:
    return engine.plan_for(rows, i, side, RULES)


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

    ev = engine.evaluate(rows, status, RULES, SETUPS, CHART_SESSIONS)
    out["baselines"], out["setups"] = ev["baselines"], ev["setups"]
    out["baseline"] = out["baselines"]["long"]

    out["watch"] = watch_notes(rows)
    out["chart"] = engine.chart_rows(rows, CHART_SESSIONS)
    out["etfs"] = etf_table(raw, latest)
    out.update(status=status, latest_date=latest, first_date=rows[0]["date"], sessions=len(rows), splits=splits,
               clipped_prints=len(clipped),
               last_close=r2(rows[-1]["close"]), returns=engine.trailing_returns(rows, {"1w": 5, "1m": 21, "3m": 63, "1y": 252}))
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
