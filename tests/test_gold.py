import datetime as dt
import json
import math
import random
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))
import gold  # noqa: E402


def sessions(n, start=dt.date(2015, 1, 1)):
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += dt.timedelta(days=1)
    return out


def make_bars(n=700, drift=0.0004, vol=0.009, seed=7, symbol="GOLDBEES", start_px=2600.0, split_at=None):
    rnd = random.Random(seed)
    px, bars = start_px, []
    for i, d in enumerate(sessions(n)):
        if split_at is not None and i == split_at:
            px /= 100
        o = px * (1 + rnd.gauss(0, vol / 3))
        c = o * (1 + rnd.gauss(drift, vol))
        h = max(o, c) * (1 + abs(rnd.gauss(0, vol / 2)))
        l = min(o, c) * (1 - abs(rnd.gauss(0, vol / 2)))
        bars.append({"date": d, "symbol": symbol, "open": o, "high": h, "low": l, "close": c,
                     "volume": 100000.0, "value": c * 100000})
        px = c
    return bars


class SplitTests(unittest.TestCase):
    def test_detects_and_back_adjusts_1_for_100(self):
        bars = make_bars(300, split_at=150)
        adj, splits = gold.split_adjust(bars)
        self.assertEqual(len(splits), 1)
        self.assertEqual(splits[0]["factor"], 100)
        self.assertEqual(splits[0]["date"], bars[150]["date"])
        ratio = adj[149]["close"] / adj[150]["close"]
        self.assertLess(abs(ratio - 1), 0.1)
        self.assertAlmostEqual(adj[0]["close"], bars[0]["close"] / 100)
        self.assertAlmostEqual(adj[0]["volume"], bars[0]["volume"] * 100)
        self.assertEqual(adj[200]["close"], bars[200]["close"])

    def test_normal_moves_are_not_splits(self):
        _, splits = gold.split_adjust(make_bars(500, vol=0.02))
        self.assertEqual(splits, [])


class CleanPrintTests(unittest.TestCase):
    def bar(self, d, o, h, l, c):
        return {"date": d, "symbol": "GOLDBEES", "open": o, "high": h, "low": l, "close": c, "volume": 1.0}

    def test_freak_open_and_wicks_are_clipped(self):
        bars = [self.bar("2022-04-28", 44.3, 44.5, 44.0, 44.33),
                self.bar("2022-04-29", 52.45, 52.45, 38.6, 44.79)]
        out, changed = gold.clean_prints(bars)
        self.assertEqual(changed, ["2022-04-29"])
        b = out[1]
        self.assertAlmostEqual(b["open"], 44.79 * 1.04)
        self.assertAlmostEqual(b["high"], 44.79 * 1.04)
        self.assertAlmostEqual(b["low"], 44.33 * 0.96)
        self.assertEqual(b["close"], 44.79)
        self.assertLessEqual(b["low"], min(b["open"], b["close"]))
        self.assertGreaterEqual(b["high"], max(b["open"], b["close"]))

    def test_genuine_moves_untouched(self):
        bars = [self.bar("2026-01-29", 140, 141, 139, 140.5),
                self.bar("2026-01-30", 138.7, 142.8, 127.1, 131.12)]  # a real 7% down day
        out, changed = gold.clean_prints(bars)
        self.assertEqual(changed, [])
        self.assertEqual(out, bars)


class IndicatorTests(unittest.TestCase):
    def test_sma_ema_rsi(self):
        v = [float(x) for x in range(1, 31)]
        self.assertIsNone(gold.sma(v, 5)[3])
        self.assertEqual(gold.sma(v, 5)[4], 3.0)
        self.assertEqual(gold.ema(v, 5)[4], 3.0)
        self.assertEqual(gold.rsi(v, 14)[20], 100.0)  # only gains
        down = list(reversed(v))
        self.assertEqual(gold.rsi(down, 2)[5], 0.0)

    def test_hi20_excludes_today(self):
        rows = gold.indicators(make_bars(60))
        r = rows[40]
        self.assertEqual(r["hi20"], max(b["high"] for b in rows[20:40]))


class TradeTests(unittest.TestCase):
    def rows(self, path, atr=1.0):
        """path: list of (open, high, low, close). ATR forced to `atr`."""
        out = []
        for i, (o, h, l, c) in enumerate(path):
            out.append({"date": f"2020-01-{i + 1:02d}", "open": o, "high": h, "low": l, "close": c, "atr": atr})
        return out

    def test_target_hit(self):
        rows = self.rows([(100, 100, 100, 100), (100, 101, 99.5, 100.5), (100.5, 104.5, 100, 104)])
        t = gold.simulate(rows, 0)
        self.assertEqual(t["stop"], 98.0)
        self.assertEqual(t["target"], 104.0)
        self.assertEqual(t["reason"], "target")
        self.assertAlmostEqual(t["r"], 2.0 - 0.0015 * 100 / 2, places=6)

    def test_stop_wins_when_both_touched(self):
        rows = self.rows([(100, 100, 100, 100), (100, 105, 97, 101)] + [(101, 101, 101, 101)] * 25)
        t = gold.simulate(rows, 0)
        self.assertEqual(t["reason"], "stop")
        self.assertEqual(t["exit"], 98.0)

    def test_gap_below_stop_fills_at_open(self):
        rows = self.rows([(100, 100, 100, 100), (100, 100.5, 99.5, 100), (96, 96.5, 95, 96)] + [(96,) * 4] * 25)
        t = gold.simulate(rows, 0)
        self.assertEqual(t["reason"], "stop")
        self.assertEqual(t["exit"], 96)

    def test_gap_through_stop_before_entry_is_skipped(self):
        rows = self.rows([(100, 100, 100, 100), (97, 97, 96, 96.5)])
        self.assertIsNone(gold.simulate(rows, 0))

    def test_time_exit_and_open_trade(self):
        flat = [(100, 100.5, 99.5, 100)] * 30
        t = gold.simulate(self.rows(flat), 0)
        self.assertEqual(t["reason"], "time")
        self.assertEqual(t["exit_i"], gold.RULES["max_hold"])
        t = gold.simulate(self.rows(flat[:10]), 0)
        self.assertTrue(t["open"])

    def test_non_overlapping(self):
        flat = self.rows([(100, 100.5, 99.5, 100)] * 80)
        trades, _ = gold.run_trades(flat, list(range(0, 50)))
        for a, b in zip(trades, trades[1:]):
            self.assertGreaterEqual(b["signal_i"], a["exit_i"])


class ShortTradeTests(unittest.TestCase):
    rows = TradeTests.rows

    def test_short_target_hit(self):
        rows = self.rows([(100, 100, 100, 100), (100, 100.5, 99, 99.5), (99.5, 100, 95.5, 96)])
        t = gold.simulate(rows, 0, "short")
        self.assertEqual(t["stop"], 102.0)
        self.assertEqual(t["target"], 96.0)
        self.assertEqual(t["reason"], "target")
        self.assertAlmostEqual(t["r"], 2.0 - 0.0020 * 100 / 2, places=6)
        self.assertGreater(t["ret_pct"], 0)

    def test_short_stop_wins_when_both_touched(self):
        rows = self.rows([(100, 100, 100, 100), (100, 103, 95, 99)] + [(99,) * 4] * 25)
        t = gold.simulate(rows, 0, "short")
        self.assertEqual(t["reason"], "stop")
        self.assertEqual(t["exit"], 102.0)
        self.assertLess(t["r"], -1)

    def test_short_gap_above_stop_fills_at_open(self):
        rows = self.rows([(100, 100, 100, 100), (100, 100.5, 99.5, 100), (104, 105, 103.5, 104)] + [(104,) * 4] * 25)
        t = gold.simulate(rows, 0, "short")
        self.assertEqual(t["exit"], 104)

    def test_short_gap_through_stop_before_entry_is_skipped(self):
        rows = self.rows([(100, 100, 100, 100), (103, 104, 102.5, 103)])
        self.assertIsNone(gold.simulate(rows, 0, "short"))

    def test_short_time_exit_sign(self):
        rows = self.rows([(100, 100, 100, 100)] + [(100, 100.5, 99.5, 99)] * 25)
        t = gold.simulate(rows, 0, "short")
        self.assertEqual(t["reason"], "time")
        self.assertAlmostEqual(t["r"], (100 - 99) / 2 - 0.002 * 100 / 2, places=6)


class ShortSignalTests(unittest.TestCase):
    def test_short_setups_fire_in_a_falling_market_only(self):
        down = gold.indicators(make_bars(700, drift=-0.002, seed=4))
        up = gold.indicators(make_bars(700, drift=0.002, seed=4))
        short_ids = [s["id"] for s in gold.SETUPS if s["side"] == "short"]
        self.assertEqual(len(short_ids), 4)
        self.assertGreater(sum(len(gold.signal_days(i, down)) for i in short_ids), 10)
        for i in ("breakdown_20", "rsi2_spike", "sma50_loss", "trend_rally_short"):
            self.assertEqual(gold.signal_days(i, up), [], i)


class BuildTests(unittest.TestCase):
    def test_build_ready_and_json_safe(self):
        bars = make_bars(900, split_at=400)
        bars += make_bars(900, symbol="GOLDIETF", start_px=50, seed=3)
        latest = dt.date.fromisoformat(bars[899]["date"])
        out = gold.build(bars, latest, {"backfill_complete": True})
        self.assertEqual(out["status"], "ready")
        self.assertEqual(len(out["splits"]), 1)
        self.assertEqual(len(out["setups"]), len(gold.SETUPS))
        self.assertEqual(set(out["baselines"]), {"long", "short"})
        self.assertEqual(out["baseline"], out["baselines"]["long"])
        self.assertEqual(len(out["chart"]), gold.CHART_SESSIONS)
        self.assertEqual({e["symbol"] for e in out["etfs"]}, {"GOLDBEES", "GOLDIETF"})
        for s in out["setups"]:
            self.assertIn(s["verdict"], {"supported", "weak", "no_edge", "negative", "insufficient"})
            if s["active"]:
                below = s["plan"]["stop"] < s["plan"]["reference_close"]
                self.assertEqual(below, s["side"] == "long")
        json.dumps(out, allow_nan=False)

    def test_stale_suppresses_signals(self):
        bars = make_bars(400)
        out = gold.build(bars, dt.date.fromisoformat(bars[-1]["date"]) + dt.timedelta(days=10), {"backfill_complete": True})
        self.assertEqual(out["status"], "stale")
        self.assertFalse(any(s["active"] for s in out["setups"]))

    def test_short_history(self):
        out = gold.build(make_bars(30), dt.date(2015, 2, 15), {})
        self.assertEqual(out["status"], "insufficient_history")


class VerdictTests(unittest.TestCase):
    def test_rules(self):
        base = {"mean_r": 0.05}
        self.assertEqual(gold.verdict({"n": 10}, base)[0], "insufficient")
        good = {"n": 60, "mean_r": 0.3, "t_stat": 2.5, "first_half_mean_r": 0.2, "second_half_mean_r": 0.4}
        self.assertEqual(gold.verdict(good, base)[0], "supported")
        self.assertEqual(gold.verdict({**good, "t_stat": 1.0}, base)[0], "weak")
        self.assertEqual(gold.verdict({**good, "mean_r": 0.03}, base)[0], "no_edge")
        self.assertEqual(gold.verdict({**good, "mean_r": -0.1}, base)[0], "negative")
        self.assertIn("gold fell", gold.verdict({**good, "mean_r": 0.03}, base, "short")[1])


class UpdateTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.tmp = Path(tempfile.mkdtemp())
        self.saved = (gold.GOLD_DIR, gold.HISTORY_PATH, gold.STATE_PATH, gold.fetch_gold_bars,
                      gold.HISTORY_START, gold.core.load_cached_etf_symbols)
        gold.GOLD_DIR, gold.HISTORY_PATH, gold.STATE_PATH = self.tmp, self.tmp / "h.csv", self.tmp / "s.json"
        gold.HISTORY_START = dt.date(2026, 10, 1)
        gold.core.load_cached_etf_symbols = lambda: {"GOLDBEES"}
        self.calls = []

        def fake(day, etfs):
            self.calls.append(day)
            if day == dt.date(2026, 11, 20):  # a holiday
                return None
            return [{"date": day.isoformat(), "symbol": "GOLDBEES", "open": 100.0, "high": 101.0, "low": 99.0,
                     "close": 100.0, "volume": 10.0, "value": 1000.0}]
        gold.fetch_gold_bars = fake

    def tearDown(self):
        (gold.GOLD_DIR, gold.HISTORY_PATH, gold.STATE_PATH, gold.fetch_gold_bars,
         gold.HISTORY_START, gold.core.load_cached_etf_symbols) = self.saved

    def test_first_run_then_resume(self):
        today = dt.date(2026, 12, 11)
        rows, log = gold.update([], today, budget_s=60)
        dates = sorted(r["date"] for r in rows)
        self.assertEqual(dates[0], "2026-10-01")
        self.assertEqual(dates[-1], "2026-12-11")
        self.assertNotIn("2026-11-20", dates)
        self.assertTrue(gold.load_state()["backfill_complete"])
        self.assertEqual(len(dates), len(set(dates)))
        # Next run only fetches the new session.
        self.calls.clear()
        rows, log = gold.update(rows, dt.date(2026, 12, 14), budget_s=60)
        self.assertEqual(self.calls, [dt.date(2026, 12, 14)])
        self.assertEqual(max(r["date"] for r in rows), "2026-12-14")

    def test_unreadable_file_is_skipped_not_stalled(self):
        bad = dt.date(2026, 10, 20)  # inside the backfill range (first-run forward window starts 2026-11-11)
        ok = gold.fetch_gold_bars

        def fake(day, etfs):
            if day == bad:
                raise RuntimeError("Unable to fetch/parse https://x/cm20OCT2026bhav.csv.zip: No valid EQ-series OHLCV rows found")
            return ok(day, etfs)
        gold.fetch_gold_bars = fake
        rows, log = gold.update([], dt.date(2026, 12, 11), budget_s=60)
        dates = {r["date"] for r in rows}
        self.assertEqual(min(dates), "2026-10-01")        # walked past the bad day
        self.assertNotIn(bad.isoformat(), dates)
        self.assertEqual(gold.load_state()["unreadable_days"], [bad.isoformat()])
        self.assertTrue(gold.load_state()["backfill_complete"])

    def test_network_errors_stop_without_skipping(self):
        def fake(day, etfs):
            if day < dt.date(2026, 11, 1):
                raise RuntimeError("NSE archive returned HTTP 403")
            return [{"date": day.isoformat(), "symbol": "GOLDBEES", "open": 100.0, "high": 101.0, "low": 99.0,
                     "close": 100.0, "volume": 10.0, "value": 1000.0}]
        gold.fetch_gold_bars = fake
        saved_sleep = gold.time.sleep
        gold.time.sleep = lambda s: None
        try:
            gold.update([], dt.date(2026, 12, 11), budget_s=60)
        finally:
            gold.time.sleep = saved_sleep
        st = gold.load_state()
        self.assertEqual(st["backfilled_to"], "2026-11-02")
        self.assertFalse(st["backfill_complete"])
        self.assertNotIn("unreadable_days", st)

    def test_zero_budget_keeps_cursor(self):
        rows, _ = gold.update([], dt.date(2026, 12, 11), budget_s=0)
        self.assertFalse(gold.load_state()["backfill_complete"])
        self.assertEqual(min(r["date"] for r in rows), "2026-11-11")


class SymbolTests(unittest.TestCase):
    def test_gold_symbol_filter(self):
        etfs = {"GOLDBEES", "NEWGOLDETF", "NIFTYBEES", "GOLDBND"}
        self.assertTrue(gold.is_gold_symbol("NEWGOLDETF", etfs))
        self.assertTrue(gold.is_gold_symbol("GOLDSHARE", set()))  # delisted, known
        self.assertFalse(gold.is_gold_symbol("GOLDIAM", etfs))     # a stock, not an ETF
        self.assertFalse(gold.is_gold_symbol("GOLDBND", etfs))
        self.assertFalse(gold.is_gold_symbol("NIFTYBEES", etfs))


if __name__ == "__main__":
    unittest.main()
