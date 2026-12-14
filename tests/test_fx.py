import datetime as dt
import json
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / ".github" / "scripts"))
import fx  # noqa: E402

PIP = 0.0001
R = dict(fx.RULES)


def bar(t, o, h, l, c):
    return {"t": t, "o": o, "h": h, "l": l, "c": c}


def range_hour(start, hi=1.1010, lo=1.1000):
    """12 bars inside [lo, hi] that touch both ends."""
    out = []
    for k in range(12):
        t = start + dt.timedelta(minutes=5 * k)
        h = hi if k == 3 else hi - 0.0003
        l = lo if k == 8 else lo + 0.0003
        out.append(bar(t, 1.1005, h, l, 1.1005))
    return out


def flat(t, n, px=1.1005):
    return [bar(t + dt.timedelta(minutes=5 * k), px, px + 0.0001, px - 0.0001, px) for k in range(n)]


T0 = dt.datetime(2026, 12, 14, 9, 0)  # Monday 09:00 UTC, inside the session window


def double_sweep_bars(t0=T0):
    bars = range_hour(t0)
    h = t0 + dt.timedelta(hours=1)
    m = lambda k: h + dt.timedelta(minutes=5 * k)  # noqa: E731
    bars += [
        bar(m(0), 1.1008, 1.1012, 1.1006, 1.1008),   # sweeps the high (1.1012 > 1.1010 + 0.5 pip), closes inside
        bar(m(1), 1.1008, 1.1009, 1.0997, 1.0999),   # sweeps the low, closes below the range
        bar(m(2), 1.0999, 1.1003, 1.0998, 1.1002),   # first close back inside after both sweeps -> long
        bar(m(3), 1.1003, 1.1006, 1.1001, 1.1005),   # entry bar: open 1.1003
        bar(m(4), 1.1005, 1.1011, 1.1004, 1.1010),   # reaches the range high (target)
    ]
    bars += flat(m(5), 12)
    return bars


class ScanTests(unittest.TestCase):
    def test_double_sweep_long_and_trade(self):
        bars = double_sweep_bars()
        sigs = fx.scan(bars, PIP, R, "double")
        self.assertEqual(len(sigs), 1)
        s = sigs[0]
        self.assertEqual((s["side"], s["i"]), (1, 14))
        self.assertAlmostEqual(s["ext"], 1.0997)
        t = fx.simulate(bars, s, PIP, 1.0, R)
        self.assertEqual(t["reason"], "target")
        self.assertAlmostEqual(t["entry"], 1.1003)
        self.assertAlmostEqual(t["stop"], 1.0996)
        self.assertAlmostEqual(t["risk_pips"], 7.0)
        self.assertAlmostEqual(t["gross_r"], 1.0)
        self.assertAlmostEqual(t["r"], 1.0 - 1.0 / 7.0)

    def test_single_sweep_fires_on_first_reclaim(self):
        bars = double_sweep_bars()
        sigs = fx.scan(bars, PIP, R, "single")
        self.assertEqual(len(sigs), 1)
        self.assertEqual((sigs[0]["i"], sigs[0]["side"]), (12, -1))  # first bar swept the high and closed inside

    def test_bar_sweeping_both_sides_voids_the_hour(self):
        bars = range_hour(T0)
        h = T0 + dt.timedelta(hours=1)
        bars += [bar(h, 1.1005, 1.1015, 1.0995, 1.1005)] + flat(h + dt.timedelta(minutes=5), 15)
        self.assertEqual(fx.scan(bars, PIP, R, "double"), [])
        self.assertEqual(fx.scan(bars, PIP, R, "single"), [])

    def test_outside_session_and_weekend_ignored(self):
        night = dt.datetime(2026, 12, 14, 2, 0)
        self.assertEqual(fx.scan(double_sweep_bars(night), PIP, R, "double"), [])
        saturday = dt.datetime(2026, 12, 12, 9, 0)
        self.assertEqual(fx.scan(double_sweep_bars(saturday), PIP, R, "double"), [])

    def test_sweep_needs_more_than_threshold(self):
        bars = double_sweep_bars()
        bars[12]["h"] = 1.10104  # only 0.4 pip beyond the high
        bars[16]["h"] = 1.1009   # and no later bar takes the high either
        self.assertEqual(fx.scan(bars, PIP, R, "double"), [])

    def test_incomplete_range_hour_skipped(self):
        bars = double_sweep_bars()
        del bars[2:5]  # range hour keeps 9 of 12 bars
        self.assertEqual(fx.scan(bars, PIP, R, "double"), [])


class SimulateTests(unittest.TestCase):
    def test_stop_wins_when_bar_touches_both(self):
        bars = double_sweep_bars()
        bars[16] = bar(bars[16]["t"], 1.1005, 1.1011, 1.0990, 1.1000)
        t = fx.simulate(bars, fx.scan(bars, PIP, R, "double")[0], PIP, 0.0, R)
        self.assertEqual(t["reason"], "stop")
        self.assertAlmostEqual(t["r"], -1.0)

    def test_gap_through_stop_fills_at_open(self):
        bars = double_sweep_bars()
        bars[16] = bar(bars[16]["t"], 1.0990, 1.0992, 1.0985, 1.0988)
        t = fx.simulate(bars, fx.scan(bars, PIP, R, "double")[0], PIP, 0.0, R)
        self.assertEqual(t["reason"], "stop")
        self.assertAlmostEqual(t["exit"], 1.0990)
        self.assertAlmostEqual(t["r"], (1.0990 - 1.1003) / 0.0007)

    def test_time_exit(self):
        bars = double_sweep_bars()
        bars[16] = bar(bars[16]["t"], 1.1005, 1.1006, 1.1004, 1.1005)
        t = fx.simulate(bars, fx.scan(bars, PIP, R, "double")[0], PIP, 0.0, R)
        self.assertEqual(t["reason"], "time")
        self.assertEqual(t["exit_i"] - t["entry_i"], R["max_hold_bars"] - 1)

    def test_tight_stop_and_close_target_skipped(self):
        bars = double_sweep_bars()
        tight = dict(R, min_stop_pips=8.0)
        self.assertEqual(fx.simulate(bars, fx.scan(bars, PIP, tight, "double")[0], PIP, 1.0, tight), "stop too tight")
        far = dict(R, min_rr=1.5)
        self.assertEqual(fx.simulate(bars, fx.scan(bars, PIP, far, "double")[0], PIP, 1.0, far), "target too close")

    def test_open_trade_at_end_of_data(self):
        bars = double_sweep_bars()[:17]
        bars[16] = bar(bars[16]["t"], 1.1005, 1.1006, 1.1004, 1.1005)
        trades, _, open_t = fx.run(bars, PIP, 1.0, R, "double")
        self.assertEqual(trades, [])
        self.assertEqual(open_t["side"], 1)


def random_bars(seed, days=6, px=1.1000, pip=PIP):
    rnd = random.Random(seed)
    t = dt.datetime(2026, 11, 2, 0, 0)
    out = []
    for _ in range(days * 288):
        if t.weekday() < 5 and rnd.random() > 0.01:  # a few missing bars
            o = px
            c = round(o + rnd.gauss(0, 2.2) * pip, 5)
            h = round(max(o, c) + abs(rnd.gauss(0, 1.5)) * pip, 5)
            l = round(min(o, c) - abs(rnd.gauss(0, 1.5)) * pip, 5)
            out.append(bar(t, o, h, l, c))
            px = c
        t += dt.timedelta(minutes=5)
    return out


class StorageAndBuildTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self._dir, self._out = fx.FX_DIR, fx.OUT
        fx.FX_DIR = self.tmp
        fx.OUT = str(Path(self.tmp) / "fx.json")

    def tearDown(self):
        fx.FX_DIR, fx.OUT = self._dir, self._out
        shutil.rmtree(self.tmp)

    def test_round_trip(self):
        bars = random_bars(3, days=1)
        fx.write("EURUSD", bars)
        back = fx.load("EURUSD")
        self.assertEqual(len(back), len(bars))
        self.assertEqual(back[5]["t"], bars[5]["t"])
        self.assertAlmostEqual(back[5]["c"], bars[5]["c"])

    def test_parse_yahoo_drops_nulls_and_forming_bar(self):
        base = int(dt.datetime(2026, 12, 14, 9, 0, tzinfo=dt.timezone.utc).timestamp())
        j = {"chart": {"result": [{"timestamp": [base, base + 300, base + 600],
                                   "indicators": {"quote": [{"open": [1.1, None, 1.1], "high": [1.101, 1.1, 1.101],
                                                             "low": [1.099, 1.1, 1.099], "close": [1.1005, 1.1, 1.1]}]}}]}}
        now = dt.datetime(2026, 12, 14, 9, 13)
        got = fx.parse_yahoo(j, now)
        self.assertEqual([b["t"] for b in got], [dt.datetime(2026, 12, 14, 9, 0)])

    def test_update_merges_and_build(self):
        bars = random_bars(5, days=5)
        stamp = lambda b: int(b["t"].replace(tzinfo=dt.timezone.utc).timestamp())  # noqa: E731
        payload = {"chart": {"result": [{"timestamp": [stamp(b) for b in bars],
                                         "indicators": {"quote": [{k: [b[s] for b in bars] for k, s in
                                                                   (("open", "o"), ("high", "h"), ("low", "l"), ("close", "c"))}]}}]}}
        now = bars[-1]["t"] + dt.timedelta(hours=1)

        def fetch(url):
            if "GBPUSD" in url:
                raise OSError("blocked")
            return payload
        errors = fx.update(now=now, fetch=fetch)
        self.assertIn("GBPUSD", errors)
        self.assertEqual(len(fx.load("EURUSD")), len(bars))
        d = fx.build(now=now, errors=errors)
        self.assertEqual(d["status"], "ready")
        eur = next(p for p in d["pairs"] if p["pair"] == "EURUSD")
        self.assertEqual(eur["status"], "ready")
        self.assertIn("double", eur)
        gbp = next(p for p in d["pairs"] if p["pair"] == "GBPUSD")
        self.assertEqual(gbp["status"], "no_data")
        self.assertTrue(any("GBPUSD" in w for w in d["warnings"]))
        json.loads(Path(fx.OUT).read_text())
        stale = fx.build(now=now + dt.timedelta(days=6))
        self.assertEqual(stale["status"], "stale")


@unittest.skipUnless(shutil.which("node"), "node not installed")
class ParityTests(unittest.TestCase):
    """fx.js runs the same rules live in the browser; both must produce identical trades."""

    def test_python_and_js_agree(self):
        for seed, pip, px in ((11, PIP, 1.1000), (12, 0.01, 150.0)):
            bars = random_bars(seed, days=10, px=px, pip=pip)
            for variant in ("double", "single"):
                py, skips, _ = fx.run(bars, pip, 1.2, R, variant)
                js_in = [{"t": int(b["t"].replace(tzinfo=dt.timezone.utc).timestamp() * 1000), **{k: b[k] for k in "ohlc"}} for b in bars]
                script = ("const c=require(process.argv[1]);let d='';process.stdin.on('data',x=>d+=x).on('end',()=>{"
                          "const a=JSON.parse(d);const r=c.run(a.bars,a.pip,1.2,a.rules,a.variant);"
                          "console.log(JSON.stringify({t:r.trades.map(t=>[t.signal_i,t.side,t.reason,t.r]),s:r.skips}));});")
                res = subprocess.run(["node", "-e", script, str(ROOT / "fx.js")], capture_output=True, text=True, check=True,
                                     input=json.dumps({"bars": js_in, "pip": pip, "rules": R, "variant": variant}))
                js = json.loads(res.stdout)
                self.assertGreater(len(py), 0, f"seed {seed} {variant}: no trades to compare")
                self.assertEqual([[t["signal_i"], t["side"], t["reason"]] for t in py], [x[:3] for x in js["t"]])
                for a, b in zip(py, js["t"]):
                    self.assertAlmostEqual(a["r"], b[3], places=9)
                self.assertEqual(skips, js["s"])


if __name__ == "__main__":
    unittest.main()
