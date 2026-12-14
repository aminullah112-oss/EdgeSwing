"""Multi-year backtest of the forex page's double-sweep CRT rule on Dukascopy 1-minute bars.

Yahoo keeps only ~60 days of 5-minute bars, too little to judge a pattern that fires about once a week per pair.
Dukascopy publishes free historical 1-minute candles per day:
  https://datafeed.dukascopy.com/datafeed/{PAIR}/{YYYY}/{MM0}/{DD}/BID_candles_min_1.bi5
(MM0 is the zero-based month), LZMA-compressed, 24-byte big-endian records:
  int32 seconds from 00:00 UTC, int32 open, int32 close, int32 low, int32 high (in points), float32 volume.
The script rebuilds 5-minute bars from them and runs fx.run() unchanged: same rules, same costs.

Usage: python fx_backtest_dukascopy.py START END OUTDIR [PAIR]   (dates YYYY-MM-DD; writes OUTDIR/fx_crt_backtest.{json,md};\n       with PAIR and FX_CACHE_DIR set, only downloads that pair into the cache)
"""
import concurrent.futures as cf
import datetime as dt
import gzip
import json
import lzma
import os
import statistics
import struct
import sys
import time
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(__file__))
import fx  # noqa: E402

URL = "https://datafeed.dukascopy.com/datafeed/{pair}/{y}/{m:02d}/{d:02d}/BID_candles_min_1.bi5"
POINT = {"USDJPY": 0.001}  # price scale; all other majors 0.00001


def fetch_day(pair, day, tries=3):
    url = URL.format(pair=pair, y=day.year, m=day.month - 1, d=day.day)
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (research script)"})
            with urllib.request.urlopen(req, timeout=20) as r:
                raw = r.read()
            return lzma.decompress(raw) if raw else b""
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return b""
            err = e
        except Exception as e:  # noqa: BLE001
            err = e
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{pair} {day}: {err}")


STATS = {"records": 0, "invalid": 0}


def parse_day(pair, day, blob):
    """Documented order is open, close, low, high. Records that fail the OHLC check are counted, not kept."""
    scale = POINT.get(pair, 0.00001)
    base = dt.datetime(day.year, day.month, day.day)
    out = []
    for off in range(0, len(blob) - 23, 24):
        t, o, c, lo, hi, _v = struct.unpack(">5if", blob[off:off + 24])
        b = {"t": base + dt.timedelta(seconds=t), "o": o * scale, "h": hi * scale, "l": lo * scale, "c": c * scale}
        STATS["records"] += 1
        if b["l"] <= min(b["o"], b["c"]) and b["h"] >= max(b["o"], b["c"]) and b["l"] > 0:
            out.append(b)
        else:
            STATS["invalid"] += 1
    return out


def to_m5(m1):
    out, cur = [], None
    for b in m1:
        t = b["t"].replace(minute=b["t"].minute - b["t"].minute % 5, second=0)
        if cur and cur["t"] == t:
            cur["h"] = max(cur["h"], b["h"])
            cur["l"] = min(cur["l"], b["l"])
            cur["c"] = b["c"]
        else:
            if cur:
                out.append(cur)
            cur = {"t": t, "o": b["o"], "h": b["h"], "l": b["l"], "c": b["c"]}
    if cur:
        out.append(cur)
    return out


FXCM_URL = "https://candledata.fxcorporate.com/m1/{pair}/{y}/{w}.csv.gz"


def fetch_fxcm_week(pair, y, w, tries=3):
    url = FXCM_URL.format(pair=pair, y=y, w=w)
    err = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (research script)"})
            with urllib.request.urlopen(req, timeout=30) as r:
                raw = r.read()
            return gzip.decompress(raw).decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):
                return ""
            err = e
        except Exception as e:  # noqa: BLE001
            err = e
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{pair} {y}-W{w}: {err}")


def parse_fxcm(text, start, end):
    """FXCM m1 CSV: DateTime (MM/DD/YYYY HH:MM:SS.fff, UTC), BidOpen, BidHigh, BidLow, BidClose, AskOpen, ...
    Returns bid bars (like Dukascopy) plus the mean bid/ask spread at each bar's close, for the report."""
    out, spreads = [], []
    lines = text.splitlines()
    if not lines:
        return out, spreads
    head = [h.strip().lower() for h in lines[0].lstrip("\ufeff").split(",")]
    ix = {h: i for i, h in enumerate(head)}
    need = ("datetime", "bidopen", "bidhigh", "bidlow", "bidclose")
    if not all(n in ix for n in need):
        raise ValueError(f"unexpected FXCM header: {head}")
    for ln in lines[1:]:
        c = ln.split(",")
        try:
            t = dt.datetime.strptime(c[ix["datetime"]][:19], "%m/%d/%Y %H:%M:%S")
            b = {"t": t, "o": float(c[ix["bidopen"]]), "h": float(c[ix["bidhigh"]]), "l": float(c[ix["bidlow"]]), "c": float(c[ix["bidclose"]])}
        except (ValueError, IndexError):
            continue
        if not (start <= t.date() <= end):
            continue
        STATS["records"] += 1
        if b["l"] <= min(b["o"], b["c"]) and b["h"] >= max(b["o"], b["c"]) and b["l"] > 0:
            out.append(b)
            if "askclose" in ix:
                try:
                    spreads.append(float(c[ix["askclose"]]) - b["c"])
                except ValueError:
                    pass
        else:
            STATS["invalid"] += 1
    return out, spreads


def download_fxcm(pair, start, end, workers=4):
    weeks = [(y, w) for y in range(start.year, end.year + 1) for w in range(1, 54)]
    texts, failed = {}, []
    t0 = time.time()
    with cf.ThreadPoolExecutor(workers) as ex:
        futs = {ex.submit(fetch_fxcm_week, pair, y, w): (y, w) for y, w in weeks}
        for k, f in enumerate(cf.as_completed(futs), 1):
            try:
                texts[futs[f]] = f.result()
            except Exception as e:  # noqa: BLE001
                failed.append(str(e)[:120])
            if k % 40 == 0:
                print(f"  {pair}: {k}/{len(weeks)} weeks, {len(failed)} failed, {time.time() - t0:.0f}s", flush=True)
    m1, spreads = [], []
    for key in sorted(texts):
        b, sp = parse_fxcm(texts[key], start, end)
        m1.extend(b)
        spreads.extend(sp)
    m1.sort(key=lambda b: b["t"])
    dedup = []
    for b in m1:
        if not dedup or b["t"] != dedup[-1]["t"]:
            dedup.append(b)
    SPREADS[pair] = statistics.median(spreads) if spreads else None
    return to_m5(dedup), len(dedup), failed


SPREADS = {}
SOURCE = {"name": "Dukascopy BID 1-minute candles -> 5-minute bars"}


def probe():
    """Pick the data source that answers from this machine: Dukascopy first, FXCM's public candle files second."""
    want = os.environ.get("FX_SOURCE", "auto")
    tests = []
    if want in ("auto", "dukascopy"):
        t0 = time.time()
        try:
            n = len(fetch_day("EURUSD", dt.date(2025, 3, 4), tries=1))
            tests.append(("dukascopy", n > 0, f"{n} bytes in {time.time() - t0:.1f}s"))
        except Exception as e:  # noqa: BLE001
            tests.append(("dukascopy", False, f"{type(e).__name__}: {e} after {time.time() - t0:.1f}s"))
    if want in ("auto", "fxcm"):
        t0 = time.time()
        try:
            n = len(fetch_fxcm_week("EURUSD", 2025, 10, tries=1))
            tests.append(("fxcm", n > 0, f"{n} chars in {time.time() - t0:.1f}s"))
        except Exception as e:  # noqa: BLE001
            tests.append(("fxcm", False, f"{type(e).__name__}: {e} after {time.time() - t0:.1f}s"))
    for name, ok, info in tests:
        print(f"probe {name}: {'OK' if ok else 'FAILED'} ({info})", flush=True)
    for name, ok, _ in tests:
        if ok:
            return name
    raise SystemExit("No data source reachable from this machine.")


CACHE = os.environ.get("FX_CACHE_DIR", "")


def load_pair(pair, start, end, workers=8):
    """Downloads once; with FX_CACHE_DIR set, the 5-minute bars are kept there so a rerun skips the download."""
    cpath = os.path.join(CACHE, f"{pair}_{start}_{end}.json.gz") if CACHE else ""
    if cpath and os.path.exists(cpath):
        with gzip.open(cpath, "rt") as f:
            c = json.load(f)
        SOURCE.setdefault("cached", {})[pair] = c.get("source", "dukascopy")
        if c.get("spread") is not None:
            SPREADS[pair] = c["spread"]
        return [{"t": fx.parse_ts(b[0]), "o": b[1], "h": b[2], "l": b[3], "c": b[4]} for b in c["bars"]], c["m1"], []
    if os.environ.get("FX_OFFLINE"):
        return [], 0, ["not in cache"]
    if SOURCE.get("use") == "fxcm":
        bars, n1, failed = download_fxcm(pair, start, end)
    else:
        bars, n1, failed = _download(pair, start, end, workers)
    if cpath and bars and len(failed) <= 20:   # a few missing files only thin the sample
        os.makedirs(CACHE, exist_ok=True)
        with gzip.open(cpath, "wt") as f:
            json.dump({"m1": n1, "source": SOURCE.get("use", "dukascopy"), "spread": SPREADS.get(pair), "bars": [[fx.fmt_ts(b["t"]), b["o"], b["h"], b["l"], b["c"]] for b in bars]}, f)
    return bars, n1, failed


def _download(pair, start, end, workers):
    days = [start + dt.timedelta(days=k) for k in range((end - start).days + 1)]
    days = [d for d in days if d.weekday() != 5]  # Saturday never trades
    blobs, failed = {}, []
    t0 = time.time()
    with cf.ThreadPoolExecutor(workers) as ex:
        futs = {ex.submit(fetch_day, pair, d): d for d in days}
        for k, f in enumerate(cf.as_completed(futs), 1):
            d = futs[f]
            try:
                blobs[d] = f.result()
            except Exception as e:  # noqa: BLE001
                failed.append(str(e)[:120])
            if k % 100 == 0:
                print(f"  {pair}: {k}/{len(days)} days, {len(failed)} failed, {time.time() - t0:.0f}s", flush=True)
            if k >= 40 and len(failed) == k:
                for g in futs:
                    g.cancel()
                raise RuntimeError(f"{pair}: first {k} downloads all failed, e.g. {failed[0]}")
    m1 = []
    for d in sorted(blobs):
        m1.extend(parse_day(pair, d, blobs[d]))
    # Dukascopy pads quiet minutes with flat bars; a flat 5-minute bar is still a valid (if dull) bar.
    return to_m5(m1), len(m1), failed


def summarise(trades):
    st = fx.stats([t["r"] for t in trades])
    if trades:
        st["gross_mean_r"] = round(statistics.fmean(t["gross_r"] for t in trades), 3)
        g = [t["gross_r"] for t in trades]
        st["gross_t"] = round(statistics.fmean(g) / (statistics.stdev(g) / len(g) ** 0.5), 2) if len(g) > 1 and statistics.stdev(g) > 0 else None
        st["avg_cost_r"] = round(statistics.fmean(t["cost_r"] for t in trades), 3)
        st["avg_risk_pips"] = round(statistics.fmean(t["risk_pips"] for t in trades), 1)
        st["avg_rr"] = round(statistics.fmean(t["rr"] for t in trades), 2)
        st["target_rate"] = round(100 * sum(t["reason"] == "target" for t in trades) / len(trades), 1)
        st["exits"] = {k: sum(t["reason"] == k for t in trades) for k in ("target", "stop", "time", "gap")}
    st["verdict"], st["verdict_reason"] = fx.verdict(st)
    return st


def group(trades, key):
    g = {}
    for t in trades:
        g.setdefault(key(t), []).append(t)
    return {k: summarise(sorted(v, key=lambda t: t["_t"])) for k, v in sorted(g.items())}


VARIANTS = [  # robustness checks, not a search for the best setting: the page keeps fx.RULES
    ("Page rules", {}),
    ("Hold 24 bars (2 h)", {"max_hold_bars": 24}),
    ("Min stop 2 pips", {"min_stop_pips": 2.0}),
    ("Min stop 8 pips", {"min_stop_pips": 8.0}),
    ("Sweep threshold 0", {"sweep_pips": 0.0}),
    ("All hours (00-24 UTC)", {"session_utc": [0, 24]}),
]


def main(start_s, end_s, outdir, only=None):
    """only=PAIR: download that pair into FX_CACHE_DIR and stop (one parallel CI job per pair).
    Otherwise analyse all pairs, loading cached bars where present."""
    start, end = dt.date.fromisoformat(start_s), dt.date.fromisoformat(end_s)
    data, meta = {}, {}
    if only:
        SOURCE["use"] = probe()
    for sym, _y, _td, pip, cost in fx.PAIRS:
        if only and sym != only:
            continue
        t0 = time.time()
        bars, n1, failed = load_pair(sym, start, end)
        data[sym] = bars
        meta[sym] = {"m1_bars": n1, "m5_bars": len(bars), "failed_days": len(failed), "failed_sample": failed[:3],
                     "first": fx.fmt_ts(bars[0]["t"]) if bars else None, "last": fx.fmt_ts(bars[-1]["t"]) if bars else None,
                     "seconds": round(time.time() - t0)}
        meta[sym]["invalid_records"] = STATS["invalid"]
        meta[sym]["source"] = SOURCE.get("use") or SOURCE.get("cached", {}).get(sym)
        if SPREADS.get(sym) is not None:
            meta[sym]["median_spread_pips"] = round(SPREADS[sym] / pip, 2)
        print(sym, meta[sym], flush=True)
        if STATS["records"] and STATS["invalid"] > 0.05 * STATS["records"]:
            raise SystemExit(f"{sym}: {STATS['invalid']} of {STATS['records']} records fail the OHLC check; field order is wrong")
        STATS.update(records=0, invalid=0)
    if only:
        return
    missing = [p[0] for p in fx.PAIRS if not data.get(p[0])]
    if missing:
        print("No bars for:", missing, flush=True)
    if len(missing) == len(fx.PAIRS):
        raise SystemExit("No pair has data; nothing to analyse (and no report is written).")

    names = {"dukascopy": "Dukascopy", "fxcm": "FXCM public candle files"}
    used = sorted({names.get(m.get("source"), str(m.get("source"))) for m in meta.values() if m.get("m5_bars")})
    res = {"period": [start_s, end_s], "source": f"{', '.join(used) or 'none'}: BID 1-minute candles -> 5-minute bars",
           "rules": fx.RULES, "costs_pips": {p[0]: p[4] for p in fx.PAIRS}, "data": meta, "variants": {}}
    for vname, over in VARIANTS:
        rules = {**fx.RULES, **over}
        block = {}
        for variant in ("double", "single"):
            all_t, per_pair = [], {}
            for sym, _y, _td, pip, cost in fx.PAIRS:
                bars = data.get(sym, [])
                trades, skips, _ = fx.run(bars, pip, cost, rules, variant)
                for t in trades:
                    t["_t"] = bars[t["signal_i"]]["t"]
                    t["pair"] = sym
                per_pair[sym] = {**summarise(trades), "skips": skips}
                all_t.extend(trades)
            all_t.sort(key=lambda t: t["_t"])
            entry = {"all": summarise(all_t), "pairs": per_pair}
            if vname == "Page rules":
                entry["by_year"] = group(all_t, lambda t: str(t["_t"].year))
                entry["by_session"] = group(all_t, lambda t: fx.session_of(t["_t"]))
                entry["by_side"] = group(all_t, lambda t: "long" if t["side"] == 1 else "short")
                entry["by_hour"] = group(all_t, lambda t: f"{t['_t'].hour:02d}")
                for mult in (0.5, 1.5, 2.0):
                    rs = [t["gross_r"] - mult * t["cost_r"] for t in all_t]
                    entry.setdefault("cost_sensitivity", {})[f"{mult}x"] = fx.stats(rs)
                weeks = max(1, (end - start).days / 7)
                entry["trades_per_week"] = round(len(all_t) / weeks, 2)
            block[variant] = entry
        res["variants"][vname] = block
        a = block["double"]["all"]
        print(f"{vname}: double n={a.get('n')} mean={a.get('mean_r')} gross={a.get('gross_mean_r')} t={a.get('t_stat')}", flush=True)

    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "fx_crt_backtest.json"), "w") as f:
        json.dump(res, f, indent=1, default=str)
    with open(os.path.join(outdir, "fx_crt_backtest.md"), "w") as f:
        f.write(report(res))


def row(name, s):
    if not s.get("n"):
        return f"| {name} | 0 | | | | | | | |\n"
    return (f"| {name} | {s['n']} | {s['win_rate']} | {s.get('gross_mean_r')} | {s['mean_r']} | {s.get('t_stat')} | "
            f"{s.get('profit_factor')} | {s.get('first_half_mean_r')} / {s.get('second_half_mean_r')} | {s['verdict']} |\n")


def report(res):
    hdr = "| | Trades | Win % | Mean R before costs | Mean R after costs | t | PF | 1st / 2nd half | Verdict |\n|---|---|---|---|---|---|---|---|---|\n"
    pr = res["variants"]["Page rules"]
    md = f"# Double-sweep CRT backtest, {res['period'][0]} to {res['period'][1]}\n\nSource: {res['source']}.\n\n"
    md += "## All pairs, page rules\n\n" + hdr
    md += row("Double sweep", pr["double"]["all"]) + row("Single sweep", pr["single"]["all"])
    md += f"\nDouble-sweep trades per week, all pairs: {pr['double']['trades_per_week']}\n\n## By pair (double sweep)\n\n" + hdr
    for k, s in pr["double"]["pairs"].items():
        md += row(k, s)
    for title, key in (("By year", "by_year"), ("By session", "by_session"), ("By side", "by_side"), ("By signal hour (UTC)", "by_hour")):
        md += f"\n## {title} (double sweep)\n\n" + hdr + "".join(row(k, s) for k, s in pr["double"][key].items())
    md += "\n## Cost sensitivity (double sweep)\n\n| Cost multiple | Mean R | t |\n|---|---|---|\n"
    for k, s in pr["double"]["cost_sensitivity"].items():
        md += f"| {k} | {s.get('mean_r')} | {s.get('t_stat')} |\n"
    md += "\n## Robustness variants (double sweep, all pairs)\n\n" + hdr
    for v, b in res["variants"].items():
        md += row(v, b["double"]["all"])
    md += "\n## Data\n\n" + "".join(f"- {k}: {v['m5_bars']} 5-min bars, {v['first']} to {v['last']}, source {v.get('source')}, failed files {v['failed_days']}"
                                     + (f", median bid/ask spread {v['median_spread_pips']} pips" if v.get('median_spread_pips') is not None else "") + "\n"
                                     for k, v in res["data"].items())
    return md


if __name__ == "__main__":
    main(*sys.argv[1:5])
