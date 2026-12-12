#!/usr/bin/env python3
"""BTC swing-trading research page: data, setups and backtest evidence.

Daily BTC-USD candles come from Coinbase Exchange's public API (no key; US-hosted, so it works
from GitHub's runners, which Binance's API refuses). Kraken's public OHLC endpoint is the
fallback for recent days. Candles close at 00:00 UTC; the current, incomplete day is dropped.

    data/btc/history.csv   daily candles from 2015-07-20 (Coinbase's first full day)
    data/btc/btc.json      published page data (signals, evidence, chart)

Setups, trade simulation and verdicts come from swing_engine (the same rules as the gold page).
Differences from gold: costs reflect Indian crypto exchanges, and the evidence adds an after-tax
expectancy because India taxes crypto (VDA) gains at 30% plus 4% cess and does not let losses
offset gains.

Usage:
    python btc.py            # update + build
    python btc.py build      # build only, from stored history (no downloads)
Research only: no orders, no exchange connection.
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parent))
import swing_engine as engine  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
BTC_DIR = ROOT / "data" / "btc"
HISTORY_PATH = BTC_DIR / "history.csv"
OUTPUT_PATH = BTC_DIR / "btc.json"
COLUMNS = ("date", "open", "high", "low", "close", "volume")

COINBASE_URL = "https://api.exchange.coinbase.com/products/BTC-USD/candles"
KRAKEN_URL = "https://api.kraken.com/0/public/OHLC?pair=XBTUSD&interval=1440"
HISTORY_START = dt.date(2015, 7, 20)
COINBASE_MAX = 300          # candles per request
REFETCH_DAYS = 3            # re-download the last few stored days in case the exchange revised them
USER_AGENT = "edge-research-btc/1.0 (+https://github.com/aminullah112-oss/EdgeSwing)"
TIMEOUT = 20

# Same structure as gold, fixed before testing. BTC moves 3-4% a day, so a 2 x ATR stop is wide
# in percentage terms; the hold stays 20 days so results compare with gold.
RULES = {
    "entry": "next day's open (00:00 UTC) after the signal close",
    "stop_atr": 2.0,
    "target_r": 2.0,
    "max_hold": 20,
    "cost_pct": 0.40,          # round trip on an Indian exchange: ~0.2% fee per side incl. GST, plus spread
    "cost_pct_short": 0.40,    # futures fees are lower, but funding payments (not modelled) can cost more
    "cooldown": 5,
    "tax_gain_rate": 0.312,    # India VDA: 30% + 4% cess on gains; losses cannot be set off
}
MIN_SESSIONS_READY = 250
MAX_STALE_DAYS = 2
CHART_SESSIONS = 365


# ----------------------------------------------------------------------------- storage

def valid(bar: dict[str, Any]) -> bool:
    try:
        o, h, l, c, v = (float(bar[k]) for k in ("open", "high", "low", "close", "volume"))
    except (TypeError, ValueError, KeyError):
        return False
    return min(o, h, l, c) > 0 and h >= max(o, c) and l <= min(o, c) and v >= 0


def load_history() -> list[dict[str, Any]]:
    if not HISTORY_PATH.exists():
        return []
    with open(HISTORY_PATH, newline="", encoding="utf-8") as fh:
        rows = [{"date": r["date"], **{k: float(r[k]) for k in COLUMNS[1:]}} for r in csv.DictReader(fh)]
    return [r for r in rows if valid(r)]


def write_history(rows: list[dict[str, Any]]) -> None:
    BTC_DIR.mkdir(parents=True, exist_ok=True)
    tmp = HISTORY_PATH.with_suffix(".tmp")
    with open(tmp, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh, lineterminator="\n")
        w.writerow(COLUMNS)
        for r in sorted(rows, key=lambda x: x["date"]):
            w.writerow([r["date"], f"{r['open']:.2f}", f"{r['high']:.2f}", f"{r['low']:.2f}", f"{r['close']:.2f}",
                        f"{r['volume']:.4f}"])
    tmp.replace(HISTORY_PATH)


# ----------------------------------------------------------------------------- sources

def get_json(url: str) -> Any:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 500, 502, 503, 504) and attempt < 2:
                time.sleep(2.0 * (attempt + 1))
                continue
            raise RuntimeError(f"HTTP {exc.code} for {url}") from exc
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            if attempt < 2:
                time.sleep(1.0 * (attempt + 1))
                continue
            raise RuntimeError(f"Unable to fetch {url}: {exc}") from exc
    raise RuntimeError(f"Unable to fetch {url}")


def utc_date(ts: float) -> str:
    return dt.datetime.fromtimestamp(int(ts), dt.timezone.utc).date().isoformat()


def parse_coinbase(payload: Any) -> list[dict[str, Any]]:
    """Coinbase rows are [time, low, high, open, close, volume], newest first."""
    if not isinstance(payload, list):
        raise ValueError(f"Unexpected Coinbase response: {str(payload)[:200]}")
    out = []
    for row in payload:
        t, low, high, open_, close, vol = row[:6]
        out.append({"date": utc_date(t), "open": float(open_), "high": float(high), "low": float(low),
                    "close": float(close), "volume": float(vol)})
    return out


def parse_kraken(payload: Any) -> list[dict[str, Any]]:
    """Kraken rows are [time, open, high, low, close, vwap, volume, count] as strings."""
    if payload.get("error"):
        raise ValueError(f"Kraken error: {payload['error']}")
    result = payload["result"]
    key = next(k for k in result if k != "last")
    return [{"date": utc_date(r[0]), "open": float(r[1]), "high": float(r[2]), "low": float(r[3]),
             "close": float(r[4]), "volume": float(r[6])} for r in result[key]]


def fetch_coinbase(start: dt.date, end: dt.date) -> list[dict[str, Any]]:
    """Daily candles for [start, end] in 300-day requests."""
    out: list[dict[str, Any]] = []
    chunk = start
    while chunk <= end:
        chunk_end = min(end, chunk + dt.timedelta(days=COINBASE_MAX - 1))
        query = urllib.parse.urlencode({"granularity": 86400, "start": f"{chunk.isoformat()}T00:00:00Z",
                                        "end": f"{chunk_end.isoformat()}T23:59:59Z"})
        out.extend(parse_coinbase(get_json(f"{COINBASE_URL}?{query}")))
        chunk = chunk_end + dt.timedelta(days=1)
        time.sleep(0.4)  # Coinbase public limit is ~10 requests/s; stay far below it
    return out


def fetch_kraken() -> list[dict[str, Any]]:
    return parse_kraken(get_json(KRAKEN_URL))


def merge(old: list[dict[str, Any]], new: list[dict[str, Any]], today: dt.date) -> list[dict[str, Any]]:
    """Newer rows replace older ones for the same date; today's incomplete candle is dropped."""
    by_date = {r["date"]: r for r in old}
    for r in new:
        if r["date"] < today.isoformat() and valid(r):
            by_date[r["date"]] = r
    return sorted(by_date.values(), key=lambda r: r["date"])


def update(rows: list[dict[str, Any]], today: dt.date) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    start = (dt.date.fromisoformat(rows[-1]["date"]) - dt.timedelta(days=REFETCH_DAYS)) if rows else HISTORY_START
    log: dict[str, Any] = {"source": None, "fetched": 0, "errors": []}
    try:
        new = fetch_coinbase(start, today)
        log["source"] = "Coinbase Exchange"
    except Exception as exc:
        log["errors"].append(f"Coinbase: {exc}")
        new = []
        if rows and (today - start).days < 700:  # Kraken only serves the last 720 days
            try:
                new = fetch_kraken()
                log["source"] = "Kraken (fallback)"
            except Exception as exc2:
                log["errors"].append(f"Kraken: {exc2}")
    log["fetched"] = len(new)
    return merge(rows, new, today), log


# ----------------------------------------------------------------------------- build

def missing_days(rows: list[dict[str, Any]]) -> list[str]:
    have = {r["date"] for r in rows}
    d, end, out = dt.date.fromisoformat(rows[0]["date"]), dt.date.fromisoformat(rows[-1]["date"]), []
    while d <= end:
        if d.isoformat() not in have:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def build(rows: list[dict[str, Any]], today: dt.date, ingest_log: dict[str, Any] | None = None) -> dict[str, Any]:
    warnings: list[str] = []
    out: dict[str, Any] = {
        "generated_at_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
        "instrument": "BTC-USD", "instrument_name": "Bitcoin (Coinbase BTC-USD, daily UTC candles)", "currency": "USD",
        "rules": RULES, "setups": [], "chart": [], "warnings": warnings, "ingest": ingest_log or {},
    }
    for e in (ingest_log or {}).get("errors", []):
        warnings.append(f"Data source problem this run: {e}")
    if len(rows) < 60:
        out.update(status="insufficient_history", sessions=len(rows), latest_date=rows[-1]["date"] if rows else None)
        warnings.append(f"Only {len(rows)} daily candles stored; the next successful run downloads the full history.")
        return out
    gaps = missing_days(rows)
    if gaps:
        warnings.append(f"{len(gaps)} calendar day(s) have no candle (e.g. {', '.join(gaps[:3])}); "
                        "indicators treat the series as continuous across them.")
    ind = engine.indicators(rows)
    latest = ind[-1]["date"]
    age = (today - dt.date.fromisoformat(latest)).days
    status = ("insufficient_history" if len(ind) < MIN_SESSIONS_READY else
              "stale" if age > MAX_STALE_DAYS or age < 1 else "ready")
    if status == "stale":
        warnings.append(f"Latest complete candle is {latest}, {age} days old. Active signals are suppressed.")
    ev = engine.evaluate(ind, status, RULES, engine.SETUPS, CHART_SESSIONS)
    out.update(ev)
    out["watch"] = engine.watch_notes(ind)
    out["chart"] = engine.chart_rows(ind, CHART_SESSIONS)
    out.update(status=status, latest_date=latest, first_date=ind[0]["date"], sessions=len(ind),
               last_close=engine.r2(ind[-1]["close"]),
               returns=engine.trailing_returns(ind, {"1w": 7, "1m": 30, "3m": 90, "1y": 365}))
    return out


def main(argv: list[str]) -> int:
    today = dt.datetime.now(dt.timezone.utc).date()
    rows = load_history()
    log = None
    if not (len(argv) > 1 and argv[1] == "build"):
        rows, log = update(rows, today)
        if rows:
            write_history(rows)
    result = build(rows, today, log)
    BTC_DIR.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(json.dumps(result, separators=(",", ":"), allow_nan=False) + "\n", encoding="utf-8")
    active = [s["id"] for s in result["setups"] if s["active"]]
    print(f"btc: status={result['status']} sessions={result.get('sessions')} latest={result.get('latest_date')} "
          f"active={active or 'none'} log={log}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
