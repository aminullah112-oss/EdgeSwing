import datetime as dt
import json
import random
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))
import btc  # noqa: E402
import swing_engine as engine  # noqa: E402


def ts(day: str) -> int:
    return int(dt.datetime.fromisoformat(day).replace(tzinfo=dt.timezone.utc).timestamp())


def make_days(n, start=dt.date(2020, 1, 1), drift=0.001, vol=0.03, seed=1, px=10000.0):
    rnd = random.Random(seed)
    out = []
    for i in range(n):
        d = (start + dt.timedelta(days=i)).isoformat()
        o = px
        c = o * (1 + rnd.gauss(drift, vol))
        h = max(o, c) * (1 + abs(rnd.gauss(0, vol / 2)))
        l = min(o, c) * (1 - abs(rnd.gauss(0, vol / 2)))
        out.append({"date": d, "open": o, "high": h, "low": l, "close": c, "volume": 1000.0})
        px = c
    return out


class ParserTests(unittest.TestCase):
    def test_coinbase_order_and_fields(self):
        payload = [[ts("2024-01-02"), 44000, 45900, 44200, 45500, 12.5],
                   [ts("2024-01-01"), 42000, 44200, 42300, 44100, 10.0]]
        rows = btc.parse_coinbase(payload)
        self.assertEqual(rows[1], {"date": "2024-01-01", "open": 42300.0, "high": 44200.0, "low": 42000.0,
                                   "close": 44100.0, "volume": 10.0})
        self.assertTrue(all(btc.valid(r) for r in rows))

    def test_coinbase_error_object_rejected(self):
        with self.assertRaises(ValueError):
            btc.parse_coinbase({"message": "rate limited"})

    def test_kraken(self):
        payload = {"error": [], "result": {"XXBTZUSD": [[ts("2024-01-01"), "42300", "44200", "42000", "44100", "43000", "10.5", 999]],
                                           "last": 1}}
        r = btc.parse_kraken(payload)[0]
        self.assertEqual((r["date"], r["open"], r["high"], r["low"], r["close"], r["volume"]),
                         ("2024-01-01", 42300.0, 44200.0, 42000.0, 44100.0, 10.5))
        with self.assertRaises(ValueError):
            btc.parse_kraken({"error": ["EGeneral:Too many requests"]})


class MergeTests(unittest.TestCase):
    def test_drops_todays_incomplete_candle_and_revises(self):
        old = make_days(3)
        revised = dict(old[-1], close=old[-1]["close"] * 1.001, high=max(old[-1]["high"], old[-1]["close"] * 1.001))
        today_bar = dict(old[0], date="2020-01-04")
        rows = btc.merge(old, [revised, today_bar], dt.date(2020, 1, 4))
        self.assertEqual([r["date"] for r in rows], ["2020-01-01", "2020-01-02", "2020-01-03"])
        self.assertEqual(rows[-1]["close"], revised["close"])

    def test_invalid_bars_rejected(self):
        bad = {"date": "2020-01-02", "open": 100, "high": 90, "low": 80, "close": 95, "volume": 1}
        self.assertEqual(btc.merge([], [bad], dt.date(2020, 1, 5)), [])


class UpdateTests(unittest.TestCase):
    def setUp(self):
        self.saved = (btc.fetch_coinbase, btc.fetch_kraken)

    def tearDown(self):
        btc.fetch_coinbase, btc.fetch_kraken = self.saved

    def test_incremental_start_and_fallback(self):
        rows = make_days(400)
        calls = []

        def cb(start, end):
            calls.append((start, end))
            raise RuntimeError("HTTP 503")
        btc.fetch_coinbase = cb
        btc.fetch_kraken = lambda: [dict(rows[-1], date="2021-02-05")]
        today = dt.date(2021, 2, 6)
        out, log = btc.update(rows, today)
        self.assertEqual(calls[0][0], dt.date.fromisoformat(rows[-1]["date"]) - dt.timedelta(days=btc.REFETCH_DAYS))
        self.assertEqual(log["source"], "Kraken (fallback)")
        self.assertEqual(out[-1]["date"], "2021-02-05")

    def test_first_run_starts_at_history_start(self):
        seen = []
        btc.fetch_coinbase = lambda s, e: seen.append(s) or []
        btc.update([], dt.date(2026, 12, 12))
        self.assertEqual(seen, [btc.HISTORY_START])


class BuildTests(unittest.TestCase):
    def test_ready_build(self):
        rows = make_days(1200)
        today = dt.date.fromisoformat(rows[-1]["date"]) + dt.timedelta(days=1)
        out = btc.build(rows, today, {"errors": []})
        self.assertEqual(out["status"], "ready")
        self.assertEqual(len(out["setups"]), 8)
        self.assertEqual(len(out["chart"]), btc.CHART_SESSIONS)
        for s in out["setups"]:
            if s["stats"]["n"]:
                self.assertIn("after_tax_mean_r", s["stats"])
                self.assertLessEqual(s["stats"]["after_tax_mean_r"], s["stats"]["mean_r"] + 1e-9)
        self.assertIn("after_tax_mean_r", out["baselines"]["long"])
        json.dumps(out, allow_nan=False)

    def test_stale_and_gaps(self):
        rows = make_days(400)
        del rows[100]
        out = btc.build(rows, dt.date.fromisoformat(rows[-1]["date"]) + dt.timedelta(days=5), {})
        self.assertEqual(out["status"], "stale")
        self.assertFalse(any(s["active"] for s in out["setups"]))
        self.assertTrue(any("no candle" in w for w in out["warnings"]))

    def test_history_roundtrip(self):
        saved = (btc.BTC_DIR, btc.HISTORY_PATH)
        tmp = Path(tempfile.mkdtemp())
        btc.BTC_DIR, btc.HISTORY_PATH = tmp, tmp / "h.csv"
        try:
            rows = make_days(5)
            btc.write_history(rows)
            back = btc.load_history()
            self.assertEqual([r["date"] for r in back], [r["date"] for r in rows])
            self.assertAlmostEqual(back[2]["close"], rows[2]["close"], places=2)
        finally:
            btc.BTC_DIR, btc.HISTORY_PATH = saved


class EngineTaxTests(unittest.TestCase):
    def test_after_tax_no_loss_setoff(self):
        rows = [{"date": f"2020-01-{i + 1:02d}"} for i in range(10)]
        trades = [{"r": 2.0, "entry_i": 1, "hold": 3, "reason": "target", "ret_pct": 4.0},
                  {"r": -1.0, "entry_i": 2, "hold": 3, "reason": "stop", "ret_pct": -2.0}]
        st = engine.stats(trades, rows, tax_gain_rate=0.312)
        self.assertAlmostEqual(st["mean_r"], 0.5)
        self.assertAlmostEqual(st["after_tax_mean_r"], (2.0 * 0.688 - 1.0) / 2)
        self.assertNotIn("after_tax_mean_r", engine.stats(trades, rows))


if __name__ == "__main__":
    unittest.main()
