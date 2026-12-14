"""Pre-registered strategy search for BTC, gold (GOLDBEES) and NSE stocks, with an untouched out-of-sample period.

Written and committed before any result was seen. Nothing in CANDIDATES, the costs or the selection rule may be
changed after looking at the output; a change means a new, separately labelled study.

Design
  * In-sample (IS): start of data .. 2022-12-31. Out-of-sample (OOS): 2023-01-01 .. end of data.
  * Long only. NSE cash equities cannot be held short overnight; the short swing setups were negative on BTC and
    had too few trades on gold.
  * Selection, per market, using IS only: among candidates whose IS Sharpe beats the IS benchmark's Sharpe and that
    have at least 30 IS trades (60 monthly rebalances for cross-sectional rules), pick the highest IS Sharpe.
    If none qualifies, nothing is selected.
  * Verdict on the one selected candidate: it SURVIVES if its OOS Sharpe beats the OOS benchmark's and its OOS
    annual return (CAGR) is positive, after costs (and, for BTC, tax). Every candidate's OOS figures are reported,
    but only the pre-selected one gets a verdict: picking the best OOS row afterwards would be the same mistake again.
  * Benchmarks: buy-and-hold of the asset (BTC, GOLDBEES); for NSE, the NIFTY 50 price index. Dividends are
    excluded on both sides (bhavcopy prices fall on ex-dates too), so the comparison is like for like.

Costs (round trip): BTC 0.40%, GOLDBEES 0.15%, NSE stocks 0.35% (STT 0.1% each side on delivery, stamp duty,
exchange and GST charges, plus slippage). BTC: 31.2% tax on each winning trade, no loss set-off (India VDA rules),
and on buy-and-hold's gain at the end of each period. Equities and gold: tax ignored (losses can be set off).
Idle cash earns 0%, which understates timing strategies by the liquid-fund rate (~6-7% a year in India).

Run: python research/strategy_search.py DATA_ROOT   (DATA_ROOT holds data/archive, data/gold/history.csv,
     data/btc/history.csv, data/etf_symbols.csv). Writes research/strategy_search.{json,md}.
"""
import csv
import datetime as dt
import glob
import gzip
import json
import math
import os
import sys

import numpy as np
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", ".github", "scripts"))
import swing_engine as engine  # noqa: E402

SPLIT_DATE = pd.Timestamp("2023-01-01")
COST = {"BTC": 0.0040, "GOLD": 0.0015, "NSE": 0.0035}
TAX = {"BTC": 0.312}
ANN = {"BTC": 365, "GOLD": 252, "NSE": 252}
SLOTS = 20                     # NSE portfolios: 20 positions of 5% each
UNIVERSE = 200                 # most liquid stocks by 60-day median traded value
MIN_TRADES = 30
MIN_REBAL = 60

CANDIDATES = {
    # time-series rules: signal on the close, trade at the next open
    "donchian_20_10": "Close above the prior 20-day closing high; exit on a close below the prior 10-day closing low.",
    "donchian_55_20": "Close above the prior 55-day closing high; exit on a close below the prior 20-day closing low.",
    "sma_50_200": "Hold while SMA50 > SMA200; exit when SMA50 falls below SMA200.",
    "above_sma200": "Hold while the close is above SMA200; exit on a close below it.",
    "tsmom_12m": "At each month end, hold for the next month if the 252-day return is positive.",
    "rsi2_dip": "RSI(2) below 10 with the close above SMA200; exit on a close above SMA5.",
    "bollinger_dip": "Close below the lower Bollinger band (20, 2) with the close above SMA200; exit on a close above SMA20.",
    # the site's existing long swing setups (gold and BTC only): 2 x ATR stop, 2R target, 20-day limit
    "swing_trend_pullback": "Gold/BTC page setup: pullback to EMA20 in an uptrend.",
    "swing_breakout_20": "Gold/BTC page setup: 20-session closing-high breakout above SMA200.",
    "swing_rsi2_dip": "Gold/BTC page setup: RSI(2) below 10 above SMA200.",
    "swing_golden_reclaim": "Gold/BTC page setup: close back above SMA50 while SMA50 > SMA200.",
    # cross-sectional (NSE only): month-end ranking of the 200 most liquid stocks, top 20 equal weight
    "xs_momentum_12_1": "Top 20 by return from 12 months ago to 1 month ago.",
    "xs_52w_high": "Top 20 by closeness of the close to its 52-week closing high.",
    "xs_low_vol": "Top 20 by lowest 252-day volatility of daily returns.",
}
TS_RULES = ["donchian_20_10", "donchian_55_20", "sma_50_200", "above_sma200", "tsmom_12m", "rsi2_dip", "bollinger_dip"]
SWING = ["swing_trend_pullback", "swing_breakout_20", "swing_rsi2_dip", "swing_golden_reclaim"]
XS = ["xs_momentum_12_1", "xs_52w_high", "xs_low_vol"]


# ---------------------------------------------------------------- signals (work on Series or DataFrames)
def rsi(close, n):
    d = close.diff()
    up = d.clip(lower=0).ewm(alpha=1 / n, adjust=False).mean()
    dn = (-d.clip(upper=0)).ewm(alpha=1 / n, adjust=False).mean()
    return 100 - 100 / (1 + up / dn.replace(0, np.nan))


def month_end_mask(index):
    s = pd.Series(index, index=index)
    return s.dt.to_period("M") != s.shift(-1).dt.to_period("M")


def ts_signals(rule, c):
    """Entry and exit booleans from closes (Series or DataFrame). Positions follow at the next open."""
    sma = lambda n: c.rolling(n, min_periods=n).mean()  # noqa: E731
    if rule.startswith("donchian"):
        n_in, n_out = (20, 10) if rule == "donchian_20_10" else (55, 20)
        hi = c.shift(1).rolling(n_in, min_periods=n_in).max()
        lo = c.shift(1).rolling(n_out, min_periods=n_out).min()
        return c > hi, c < lo
    if rule == "sma_50_200":
        a, b = sma(50), sma(200)
        return a > b, a < b
    if rule == "above_sma200":
        b = sma(200)
        return c > b, c < b
    if rule == "tsmom_12m":
        r = c / c.shift(252) - 1
        me = month_end_mask(c.index).values
        if isinstance(c, pd.DataFrame):
            me = pd.DataFrame(np.broadcast_to(me[:, None], c.shape), index=c.index, columns=c.columns)
        return (r > 0) & me, (r <= 0) & me
    if rule == "rsi2_dip":
        b, s5 = sma(200), sma(5)
        return (rsi(c, 2) < 10) & (c > b), c > s5
    if rule == "bollinger_dip":
        m, sd, b = sma(20), c.rolling(20, min_periods=20).std(), sma(200)
        return (c < m - 2 * sd) & (c > b), c > m
    raise ValueError(rule)


# ---------------------------------------------------------------- trades -> daily returns
def ts_trades(o, c, ent, ext):
    """Walk one asset. Returns (entry_i, entry_px, exit_i, exit_px) with exits at the next open; an open trade is
    closed at the last close."""
    n, out, i = len(c), [], 0
    pos = None
    while i < n - 1:
        if pos is None:
            if ent[i] and not np.isnan(o[i + 1]):
                pos = i + 1
        elif ext[i] and not np.isnan(o[i + 1]):
            out.append((pos, o[pos], i + 1, o[i + 1]))
            pos = None
        i += 1
    if pos is not None:
        out.append((pos, o[pos], n - 1, c[n - 1]))
    return out


def trade_path(c, t, cost, tax):
    """Daily returns of one trade, with costs and tax folded into the exit day so the path compounds to the net."""
    ei, ep, xi, xp = t
    if xi == ei:
        days = [xp / ep - 1]
    else:
        days = [c[ei] / ep - 1] + [c[k] / c[k - 1] - 1 for k in range(ei + 1, xi)] + [xp / c[xi - 1] - 1]
    days = [0.0 if not np.isfinite(d) else d for d in days]
    gross = float(np.prod([1 + d for d in days]) - 1)
    net = (1 + gross) * (1 - cost / 2) / (1 + cost / 2) - 1
    if tax and net > 0:
        net *= 1 - tax
    before = float(np.prod([1 + d for d in days[:-1]])) if len(days) > 1 else 1.0
    days[-1] = (1 + net) / before - 1
    return days, net


def single_asset(name, df, cost, tax, rows_for_swing=None, swing_rules=None):
    o, c = df["open"].values, df["close"].values
    out = {}
    for rule in TS_RULES + (SWING if rows_for_swing else []):
        if rule in TS_RULES:
            ent, ext = ts_signals(rule, df["close"])
            trades = ts_trades(o, c, ent.fillna(False).values, ext.fillna(False).values)
        else:
            setup = rule.replace("swing_", "")
            sig = engine.signal_days(setup, rows_for_swing, swing_rules)
            tr, open_t = engine.run_trades(rows_for_swing, sig, "long", swing_rules)
            trades = [(t["entry_i"], t["entry"], t["exit_i"], t["exit"]) for t in tr]
        ret = np.zeros(len(c))
        nets, entries = [], []
        for t in trades:
            days, net = trade_path(c, t, cost, tax)
            ret[t[0]:t[0] + len(days)] += days
            nets.append(net)
            entries.append(t[0])
        out[rule] = {"ret": ret, "nets": np.array(nets), "entries": np.array(entries, dtype=int)}
    return out


# ---------------------------------------------------------------- statistics
def stats(ret, idx, mask, ann, nets=None, entries=None, rebal=None):
    r = ret[mask]
    n = len(r)
    if n < 20:
        return {"days": n}
    eq = np.cumprod(1 + r)
    years = n / ann
    cagr = eq[-1] ** (1 / years) - 1 if eq[-1] > 0 else -1.0
    sd = r.std(ddof=1)
    out = {"days": int(n), "cagr": round(100 * cagr, 2), "vol": round(100 * sd * math.sqrt(ann), 1),
           "sharpe": round(r.mean() / sd * math.sqrt(ann), 2) if sd > 0 else None,
           "t": round(r.mean() / sd * math.sqrt(n), 2) if sd > 0 else None,
           "max_dd": round(100 * float(np.max(1 - eq / np.maximum.accumulate(eq))), 1),
           "exposure": round(100 * float(np.mean(r != 0)), 1)}
    if nets is not None:
        sel = mask[entries] if len(entries) else np.array([], dtype=bool)
        tn = nets[sel] if len(nets) else nets
        out.update(trades=int(len(tn)), win_rate=round(100 * float(np.mean(tn > 0)), 1) if len(tn) else None,
                   avg_trade=round(100 * float(np.mean(tn)), 2) if len(tn) else None)
    if rebal is not None:
        out["rebalances"] = int(np.sum(rebal[mask]))
    return out


def bh_stats(close, idx, mask, ann, tax=None):
    r = np.nan_to_num(np.r_[0, close[1:] / close[:-1] - 1])
    s = stats(r, idx, mask, ann)
    if tax and s.get("days", 0) >= 20:
        g = np.prod(1 + r[mask]) - 1
        net = g * (1 - tax) if g > 0 else g
        s["cagr_after_tax"] = round(100 * ((1 + net) ** (ann / s["days"]) - 1), 2)
    return s


# ---------------------------------------------------------------- data
def load_simple(path):
    df = pd.read_csv(path, parse_dates=["date"]).set_index("date").sort_index()
    return df[["open", "high", "low", "close"]].astype(float)


def load_gold(root):
    import gold  # gold.py's split and bad-print cleaning, unchanged
    with open(os.path.join(root, "data", "gold", "history.csv")) as f:
        raw = [r for r in csv.DictReader(f) if r["symbol"] == gold.PRIMARY]
    bars = [{"date": r["date"], "symbol": r["symbol"], **{k: float(r[k]) for k in ("open", "high", "low", "close", "volume")}} for r in raw]
    bars.sort(key=lambda b: b["date"])
    adj, _ = gold.split_adjust(bars)
    adj, _ = gold.clean_prints(adj)
    df = pd.DataFrame(adj)
    df["date"] = pd.to_datetime(df["date"])
    return df.set_index("date")[["open", "high", "low", "close", "volume"]], adj


CA_FACTORS = [4 / 3, 1.5, 2, 2.5, 3, 4, 5, 6, 8, 10, 20, 25, 50]


def adjust_panel(o, h, l, c):
    """Back-adjust splits and bonuses: a close-to-close fall of more than 22% within 6% of a common factor."""
    ratio = (c.shift(1) / c).values
    adj = np.ones_like(ratio)
    events = 0
    for j in range(ratio.shape[1]):
        col = ratio[:, j]
        hits = np.where((col > 1 / 0.78) & np.isfinite(col))[0]
        for i in hits:
            f = min(CA_FACTORS, key=lambda x: abs(col[i] / x - 1))
            if abs(col[i] / f - 1) <= 0.06:
                adj[:i, j] /= f
                events += 1
    m = pd.DataFrame(adj, index=c.index, columns=c.columns)
    return o * m, h * m, l * m, c * m, events


def load_nse(root):
    etfs = set()
    p = os.path.join(root, "data", "etf_symbols.csv")
    if os.path.exists(p):
        with open(p) as f:
            etfs = {r[0].strip().upper() for r in csv.reader(f) if r}
    frames = []
    for path in sorted(glob.glob(os.path.join(root, "data", "archive", "*.csv.gz"))):
        with gzip.open(path, "rt") as f:
            frames.append(pd.read_csv(f, usecols=["date", "symbol", "open", "high", "low", "close", "volume", "value"]))
    df = pd.concat(frames, ignore_index=True)
    # Files from 2025-10 on have no traded value; close x volume matches it within 1% where both exist.
    df["value"] = df["value"].fillna(df["close"] * df["volume"])
    df["date"] = pd.to_datetime(df["date"])
    nifty = df[df.symbol == "NIFTY50"].set_index("date")["close"].sort_index()
    nifty = nifty[~nifty.index.duplicated(keep="last")]   # a few dates appear twice in the archive
    bad = df.symbol.str.upper().isin(etfs) | df.symbol.str.contains("NIFTY|BEES|ETF|GOLD|LIQUID|SENSEX", case=False, regex=True)
    df = df[~bad]
    piv = {k: df.pivot_table(index="date", columns="symbol", values=k, aggfunc="last") for k in ("open", "high", "low", "close", "value")}
    idx, cols = piv["close"].index, piv["close"].columns
    piv = {k: v.reindex(index=idx, columns=cols) for k, v in piv.items()}   # some early files lack traded value
    o, h, l, c, events = adjust_panel(piv["open"], piv["high"], piv["low"], piv["close"])
    # an open more than 20% from the previous close (outside any circuit band) is a bad print: use the previous close
    prev = c.shift(1)
    o = o.where(((o / prev - 1).abs() <= 0.20) | prev.isna(), prev)
    liq = piv["value"].fillna(0).rolling(60, min_periods=40).median()
    hist = c.notna().cumsum()
    elig = (hist >= 260) & (c >= 10)
    rank = liq.where(elig).rank(axis=1, ascending=False)
    in_univ = rank <= UNIVERSE
    return {"o": o, "c": c, "rank": rank, "univ": in_univ, "nifty": nifty.reindex(idx).ffill(), "ca_events": events, "idx": idx}


# ---------------------------------------------------------------- NSE portfolios
def nse_ts(rule, N, cost):
    o, c, univ, rank = N["o"], N["c"], N["univ"], N["rank"]
    ent, ext = ts_signals(rule, c)
    ent = ent & univ
    cols = np.where(univ.any().values)[0]
    O, C, E, X, R = o.values, c.values, ent.fillna(False).values, ext.fillna(False).values, rank.values
    cands = []
    for j in cols:
        for t in ts_trades(O[:, j], C[:, j], E[:, j], X[:, j]):
            if t[0] >= 1 and np.isfinite(t[1]):
                cands.append((t[0], R[t[0] - 1, j] if np.isfinite(R[t[0] - 1, j]) else 999, j, t))
    cands.sort(key=lambda x: (x[0], x[1]))
    busy = []  # exit indices of open slots
    n = len(c)
    ret = np.zeros(n)
    held = np.zeros(n)
    nets, entries = [], []
    for ei, _rk, j, t in cands:
        busy = [x for x in busy if x > ei]
        if len(busy) >= SLOTS:
            continue
        days, net = trade_path(C[:, j], t, cost, None)
        ret[ei:ei + len(days)] += np.array(days) / SLOTS
        held[ei:ei + len(days)] += 1
        busy.append(t[2])
        nets.append(net)
        entries.append(ei)
    return {"ret": ret, "nets": np.array(nets), "entries": np.array(entries, dtype=int), "avg_positions": held}


def nse_xs(rule, N, cost):
    c, univ = N["c"], N["univ"]
    r1 = c / c.shift(1) - 1
    if rule == "xs_momentum_12_1":
        score = c.shift(21) / c.shift(252) - 1
        top = lambda s: s.nlargest(SLOTS)  # noqa: E731
    elif rule == "xs_52w_high":
        score = c / c.rolling(252, min_periods=240).max()
        top = lambda s: s.nlargest(SLOTS)  # noqa: E731
    elif rule == "xs_low_vol":
        score = r1.rolling(252, min_periods=240).std()
        top = lambda s: s.nsmallest(SLOTS)  # noqa: E731
    elif rule == "ew_universe":
        score = c * 0 + 1
        top = lambda s: s  # noqa: E731
    else:
        raise ValueError(rule)
    me = month_end_mask(c.index).values
    R = r1.fillna(0).clip(-0.9, 3).values
    n, m = R.shape
    w = np.zeros(m)
    ret = np.zeros(n)
    rebal = np.zeros(n, dtype=bool)
    pending = None
    for i in range(n):
        if pending is not None:                    # trade at the close of the day after the signal
            new = np.zeros(m)
            if len(pending):
                new[pending] = 1 / len(pending)
            ret[i] -= cost / 2 * np.abs(new - w).sum()
            w = new
            rebal[i] = True
            pending = None
            continue
        ret[i] += float(w @ R[i])
        if w.sum() > 0:                            # weights drift with prices
            w = w * (1 + R[i])
            w = w / w.sum()
        if me[i]:
            s = score.iloc[i].where(univ.iloc[i]).dropna()
            pending = np.array([c.columns.get_loc(k) for k in top(s).index], dtype=int) if len(s) >= SLOTS else None
    return {"ret": ret, "rebal": rebal}


# ---------------------------------------------------------------- driver
def select(rows, bench_is):
    elig = []
    for name, r in rows.items():
        s = r["is"]
        enough = (s.get("trades") or 0) >= MIN_TRADES or (s.get("rebalances") or 0) >= MIN_REBAL
        if s.get("sharpe") is not None and bench_is.get("sharpe") is not None and s["sharpe"] > bench_is["sharpe"] and enough:
            elig.append((s["sharpe"], name))
    return max(elig)[1] if elig else None


def verdict(rows, sel, bench_oos):
    if not sel:
        return "nothing selected", "No candidate beat the benchmark's in-sample Sharpe with enough trades."
    s = rows[sel]["oos"]
    ok = s.get("sharpe") is not None and bench_oos.get("sharpe") is not None and s["sharpe"] > bench_oos["sharpe"] and s.get("cagr", -1) > 0
    return ("SURVIVES" if ok else "FAILS"), (f"OOS Sharpe {s.get('sharpe')} vs benchmark {bench_oos.get('sharpe')}, OOS CAGR {s.get('cagr')}%.")


def run_market(name, idx, rows, bench_close, ann, tax=None):
    is_m, oos_m = np.asarray(idx < SPLIT_DATE), np.asarray(idx >= SPLIT_DATE)
    warm = np.zeros(len(idx), dtype=bool)
    warm[min(len(idx) - 1, 260):] = True          # skip the indicator warm-up so all candidates share one window
    is_m &= warm
    res = {}
    for rule, r in rows.items():
        kw = {"nets": r.get("nets"), "entries": r.get("entries"), "rebal": r.get("rebal")}
        if r.get("nets") is None:
            kw.pop("nets"), kw.pop("entries")
        if r.get("rebal") is None:
            kw.pop("rebal")
        res[rule] = {"is": stats(r["ret"], idx, is_m, ann, **kw), "oos": stats(r["ret"], idx, oos_m, ann, **kw)}
        if "avg_positions" in r:
            res[rule]["avg_positions"] = round(float(np.mean(r["avg_positions"][oos_m | is_m])), 1)
    bench = {"is": bh_stats(bench_close, idx, is_m, ann, tax), "oos": bh_stats(bench_close, idx, oos_m, ann, tax)}
    sel = select(res, bench["is"])
    v, why = verdict(res, sel, bench["oos"])
    return {"market": name, "is_period": [str(idx[is_m][0].date()), str(idx[is_m][-1].date())],
            "oos_period": [str(idx[oos_m][0].date()), str(idx[oos_m][-1].date())], "benchmark": bench,
            "candidates": res, "selected": sel, "verdict": v, "verdict_reason": why}


def main(root):
    out = {"generated": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "split": str(SPLIT_DATE.date()),
           "costs": COST, "tax": TAX, "candidates": CANDIDATES, "markets": {}}
    # BTC
    btc = load_simple(os.path.join(root, "data", "btc", "history.csv"))
    btc_rows = engine.indicators([{"date": str(d.date()), **{k: float(v) for k, v in r.items()}, "volume": 0.0} for d, r in btc.iterrows()])
    import btc as btc_mod
    rows = single_asset("BTC", btc, COST["BTC"], TAX["BTC"], btc_rows, btc_mod.RULES)
    out["markets"]["BTC"] = run_market("BTC (Coinbase BTC-USD)", btc.index, rows, btc["close"].values, ANN["BTC"], TAX["BTC"])
    print("BTC done", out["markets"]["BTC"]["selected"], out["markets"]["BTC"]["verdict"], flush=True)
    # Gold
    gdf, gbars = load_gold(root)
    import gold as gold_mod
    grows = engine.indicators(gbars)
    rows = single_asset("GOLD", gdf, COST["GOLD"], None, grows, gold_mod.RULES)
    out["markets"]["GOLD"] = run_market("Gold (GOLDBEES)", gdf.index, rows, gdf["close"].values, ANN["GOLD"])
    print("Gold done", out["markets"]["GOLD"]["selected"], out["markets"]["GOLD"]["verdict"], flush=True)
    # NSE
    N = load_nse(root)
    print("NSE loaded", N["c"].shape, "corporate actions adjusted:", N["ca_events"], flush=True)
    rows = {}
    for rule in TS_RULES:
        rows[rule] = nse_ts(rule, N, COST["NSE"])
        print(" ", rule, flush=True)
    for rule in XS + ["ew_universe"]:
        rows[rule] = nse_xs(rule, N, COST["NSE"])
        print(" ", rule, flush=True)
    ew = rows.pop("ew_universe")
    m = run_market("NSE stocks (200 most liquid)", N["idx"], rows, N["nifty"].values, ANN["NSE"])
    m["equal_weight_universe"] = {"is": stats(ew["ret"], N["idx"], np.asarray(N["idx"] < SPLIT_DATE) & (np.arange(len(N["idx"])) >= 260), ANN["NSE"]),
                                  "oos": stats(ew["ret"], N["idx"], np.asarray(N["idx"] >= SPLIT_DATE), ANN["NSE"])}
    m["corporate_actions_adjusted"] = N["ca_events"]
    out["markets"]["NSE"] = m
    print("NSE done", m["selected"], m["verdict"], flush=True)
    with open(os.path.join(HERE, "strategy_search.json"), "w") as f:
        json.dump(out, f, indent=1, default=str)
    with open(os.path.join(HERE, "strategy_search.md"), "w") as f:
        f.write(report(out))


def report(out):
    md = f"# Pre-registered strategy search\n\nIn-sample up to {out['split']} (exclusive); out-of-sample from it. Long only. Costs {out['costs']}; BTC tax {out['tax']}.\n"
    cols = "| Strategy | IS CAGR % | IS Sharpe | IS max DD % | IS trades | OOS CAGR % | OOS Sharpe | OOS max DD % | OOS trades | Exposure % |\n|---|---|---|---|---|---|---|---|---|---|\n"
    for k, m in out["markets"].items():
        b = m["benchmark"]
        md += f"\n## {m['market']}\n\nIS {m['is_period'][0]} to {m['is_period'][1]}; OOS {m['oos_period'][0]} to {m['oos_period'][1]}.\n\n"
        md += f"**Selected on in-sample data: {m['selected'] or 'none'}. Verdict: {m['verdict']}.** {m['verdict_reason']}\n\n" + cols
        md += (f"| Buy and hold (benchmark) | {b['is'].get('cagr')}{' / ' + str(b['is'].get('cagr_after_tax')) + ' after tax' if 'cagr_after_tax' in b['is'] else ''} | {b['is'].get('sharpe')} | {b['is'].get('max_dd')} | | "
               f"{b['oos'].get('cagr')}{' / ' + str(b['oos'].get('cagr_after_tax')) + ' after tax' if 'cagr_after_tax' in b['oos'] else ''} | {b['oos'].get('sharpe')} | {b['oos'].get('max_dd')} | | 100 |\n")
        if "equal_weight_universe" in m:
            e = m["equal_weight_universe"]
            md += f"| Equal-weight top-200 universe (reference) | {e['is'].get('cagr')} | {e['is'].get('sharpe')} | {e['is'].get('max_dd')} | | {e['oos'].get('cagr')} | {e['oos'].get('sharpe')} | {e['oos'].get('max_dd')} | | |\n"
        for name, r in sorted(m["candidates"].items(), key=lambda x: -(x[1]["is"].get("sharpe") or -9)):
            i, o = r["is"], r["oos"]
            tag = " **(selected)**" if name == m["selected"] else ""
            md += (f"| {name}{tag} | {i.get('cagr')} | {i.get('sharpe')} | {i.get('max_dd')} | {i.get('trades', i.get('rebalances', ''))} | "
                   f"{o.get('cagr')} | {o.get('sharpe')} | {o.get('max_dd')} | {o.get('trades', o.get('rebalances', ''))} | {o.get('exposure')} |\n")
    return md


if __name__ == "__main__":
    main(sys.argv[1])
