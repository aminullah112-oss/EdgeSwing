> **For an existing live EDGE NSE / EdgeSwing repository:** this release archive is a selective upgrade overlay, not a fresh repository image. Extract it at the repository root and replace only the files included in the archive. It intentionally omits `data/history.csv`, `data/latest_screen.json`, `data/last_run.json`, and `data/etf_symbols.csv` so your live 260-session history, current screen and ETF cache are preserved. After committing the code files, the workflow runs on source changes and publishes the new proposal dashboard/EOD snapshot. If it does not trigger, open **Actions → Refresh EDGE NSE research screen → Run workflow**.

# EDGE NSE — Automated EOD Research Screener

A static GitHub Pages front end plus a scheduled Python ingestion and screening pipeline. The website has no build step and no browser-side external market-data calls. A GitHub Actions workflow fetches end-of-day files, validates and normalizes them, computes indicators, screens candidates, and commits the latest results for GitHub Pages to serve.

**Research only:** this project does not connect to a broker, place orders, provide intraday/live prices, or guarantee returns. The initial website demo is synthetic until the first successful Actions run.

## What is automated

1. **Historical bootstrap:** on the first run (or when stored history has fewer than 205 equity sessions), the workflow tries to backfill up to 260 recent NSE sessions.
2. **Scheduled update:** the workflow runs Monday–Friday at **21:17 IST** (15:47 UTC), with a retry at **01:17 IST** (19:47 UTC). GitHub schedules in UTC and can start runs late; an NSE archive may also be published late, which the retry covers.
3. **Official cash-equity source:** downloads NSE CM-UDiFF Common Bhavcopy ZIP files and retains EQ-series rows only. Common non-EQ series are excluded.
4. **ETF exclusion:** refreshes the official NSE "Securities available for trading in ETF" CSV and removes those symbols from stored history before screening. A committed cache/curated fallback is used if NSE's ETF-list endpoint is temporarily unavailable; the run warning identifies fallback use. This prevents liquid, gold and index ETFs from being mistaken for individual company stocks.
5. **Benchmark:** separately attempts to obtain NIFTY 50 historical index OHLC through NSE's historical index endpoint. If unavailable, relative-strength signals are disabled; breakout and pullback can still be evaluated.
6. **Validation:** verifies the expected schema, parseable dates/numbers, positive OHLC prices, valid high/low envelopes and nonnegative volume. Invalid source files are rejected rather than partially accepted.
7. **History store:** deduplicates by `(date, symbol)` and retains a rolling 320-session CSV. `data/history.csv` is the normalized source history; `data/last_run.json` records ingestion statistics and warnings.
8. **Screening:** computes SMA20/50/200, EMA20, Wilder RSI(14), simple-average ATR(14), 20-session volume/turnover averages and 60-session return. It applies the rules below and publishes `data/latest_screen.json`.
9. **Website:** the Overview and Stock scanner fetch the published JSON from the same GitHub Pages origin. The Data & research panel shows the history length, benchmark date and warnings. Manual CSV uploads are still available.

## Market explorer

Five additional views (sidebar → **Market explorer**) turn the same stored NSE history into a general stock-analysis tool, without any paid data subscription:

- **Markets:** NIFTY 50, advance/decline, % of stocks above SMA50/SMA200, new 52-week highs/lows, a breadth chart, and movers (gainers, losers, volume shockers, 52W highs/lows, gap ups) filterable by size bucket and liquidity.
- **Stock analysis:** search any NSE EQ stock (topbar search or `#stock/SYMBOL` links). Daily candlestick chart with SMA20/50/200, 1D–1Y returns vs NIFTY 50, 52-week range, RSI, MACD, ATR, volume, event flags, industry peers, and a one-click hand-off to the risk calculator (entry = close + 0.25%, stop = close − 2×ATR, target = 2R).
- **Scans:** 24 prebuilt scans (52W high/low, 20-session breakout on volume, golden/death cross, MACD crossovers, RSI zones, volume shockers, gaps, engulfing, NR7, inside day, relative strength vs NIFTY) plus a custom condition builder saved in the browser.
- **Sectors:** median 1D/1W/1M/3M/1Y returns, % above SMA50 and advance/decline per NSE industry.
- **Watchlist:** browser-local list with CSV export.

`.github/scripts/build_market_data.py` builds `data/market/` (snapshot, breadth history and one chart file per stock) from `data/history.csv` during the workflow. That output is not committed. Company names, industries and large/mid/small/micro buckets come from NSE's Nifty 100, Midcap 150, Smallcap 250 and Microcap 250 constituent CSVs, cached in `data/index_constituents.csv`; other listings show as "Unclassified". The build step is non-blocking, so a failure never stops the screener from deploying.

Limits: end-of-day data only (no intraday), unadjusted prices (returns and 52-week ranges spanning a flagged ≥40% one-day move are left blank), no shareholding, delivery % or F&O data, and about 13 months of history.

### Conviction scoring, market regime and backtest evidence

Most scan libraries, StockEdge's ~510 included, are single conditions (one indicator crossing one level). `.github/scripts/conviction.py` instead scores every stock 0–7 on independent confirmations:

- uptrend (close > SMA50 > SMA200, SMA200 rising)
- beating NIFTY 50 over 55 sessions
- RSI 50–70 with MACD above signal
- close above 20-session VWAP
- ADX(14) ≥ 20
- within 15% of the 52-week high
- up-day volume above down-day volume

**High-conviction scans** combine the score with a trigger and need ₹5 cr average turnover: conviction leaders, high-conviction breakout, pullback and VWAP reclaim.

**Market regime gate:** NIFTY 50 above its 50-session SMA.

**What the evidence says (Oct 2021 – Nov 2026, 2,503 stocks including delisted ones, 726 regime-on sessions): no scan, and none of the screener setups, shows an edge.**

- Under the proposal trade rules with costs, every scan averaged roughly −0.06R to +0.01R per trade. The screener breakout was reliably negative (t ≈ −2.4).
- On 10-session forward returns, the scans matched the average stock (+0.41% mean with the regime on).
- Only 2023 was positive across scans.
- An earlier four-month sample (Jul–Nov 2026) suggested an edge for high-conviction breakouts. Five years did not confirm it, which is a textbook case of a short sample overstating results.

The regime gate still separated average returns a little (+0.41% vs +0.14% over 10 sessions), but not enough to make the setups profitable. The verdicts recompute daily. Until one is "supported", treat signals as research and paper-trading candidates only.

**Evidence:** every high-conviction scan and every existing screener setup is replayed over stored history, and the explorer's Scans page and the Stock scanner's regime banner publish the results. The method:

- new entries only
- entry at the next session's open, exit at the close after 5 or 10 sessions
- results compared with the average eligible stock on the same dates
- split-affected stocks excluded

A scan is labelled "edge supported" only with at least 30 regime-on signals, a positive median and a win over the average stock.

Limits:
- one market cycle of data
- survivorship bias
- signals cluster on few dates, so effective sample sizes are small
- older sessions use a typical-price VWAP approximation

Treat verdicts as directional evidence, and re-check them as history accumulates. The verdicts recompute on every run.

### Momentum portfolio

The **Momentum portfolio** page (`.github/scripts/momentum.py`) is the one strategy here with long-run evidence. The rules:

- Rebalance on the last trading session of each month, and buy at the next session's open.
- Universe: 20-session average turnover of at least ₹5 cr, close of at least ₹20, a year of history, traded on at least 90% of sessions.
- Hold the top 30 by score, equal weight, with 0.125% cost per side.

Two scores are tracked. **NSE-style** (primary) is the mean z-score of the 6- and 12-month return divided by 1-year volatility, the NIFTY Momentum index method. **12-1** is the return from 12 months to 1 month ago. 12-1 was specified first. NSE-style was made primary after the full test because it was significant in both halves of the sample, with smaller drawdowns.

Backtest from Feb 2014 to Nov 2026 (154 rebalances, delisted stocks included):

| Strategy | CAGR | Max drawdown | Edge vs equal-weight universe |
|---|---|---|---|
| NSE-style top 30 | 30.2% | −37% | +12.4%/yr, t = 3.45 |
| 12-1 top 30 | 26.0% | −44% | +9.8%/yr, t = 2.63 |
| Equal-weight universe | 16.0% | −50% | — |
| NIFTY 50 price index | 11.9% | −29% | — |

The edge holds across rebalance timing (t = 2.5–3.6 for 5, 10 and 15 sessions after month-end). NSE-style is significant in both halves.

**Paper log:** from the 30 Nov 2026 close, both portfolios are frozen each month to `data/momentum/portfolios/<strategy>/YYYY-MM.json` and never recomputed. The page reports their realised returns as an out-of-sample record.

**Caveats:** drawdowns of 35–45% and losing years (2016, 2018, 2025). Short-term capital gains tax (20%) applies to most gains. Dividends are excluded, and delisted holdings are assumed sold at their last price.

### Gold swing page

`gold.html` (sidebar → **Gold, crypto, forex → Gold swing**) applies four long swing setups to NSE gold ETFs and four short setups meant for MCX gold futures, and publishes backtest evidence next to each one. `.github/scripts/gold.py` builds it.

- **Data:** gold ETFs are EQ-series rows in the same NSE bhavcopy, but the main pipeline excludes ETFs. `gold.py` keeps its own store in `data/gold/history.csv`. Each run fetches new sessions, then spends up to `GOLD_BACKFILL_SECONDS` (900) walking back towards January 2013, so the long history builds over the first few runs. `data/gold/state.json` holds the backfill cursor.
- **Instrument:** signals and the backtest use GOLDBEES, the oldest and most liquid gold ETF. Unit splits are detected from the close series (a ratio near 2, 5, 10 ... 100 between consecutive closes) and back-adjusted. A liquidity table lists every gold ETF by 20-session turnover.
- **Bad prints:** GOLDBEES prints include freak opens and wicks 10-25% from the close. Before indicators and the backtest, open, high and low are clipped to within 4% beyond the previous and current close (about 4% of bars, mostly 2021-22). The page reports how many bars were clipped.
- **Long setups:** trend pullback to EMA20, 20-session breakout, RSI(2) dip above SMA200, and SMA50 reclaim.
- **Short setups:** the mirror images: rally to EMA20 in a downtrend, 20-session breakdown, RSI(2) spike below SMA200, and SMA50 loss. A gold ETF can't be held short overnight in the cash market, so these are for MCX gold futures; GOLDBEES is the price proxy. The page sizes them per MCX lot (Petal 1 g, Guinea 8 g, Mini 100 g, Gold 1 kg) from an MCX price you enter. Expect few short trades: they need gold below its SMA200.
- A setup must be off for 5 sessions to fire again.
- **Trade rules:** enter at the next open, stop 2 × ATR(14) beyond the signal close, target 2R, exit after 20 sessions. Round-trip cost 0.15% long and 0.20% short (rough allowance for futures rolls). Stop wins if a bar touches both. One trade at a time per setup.
- **Baseline and verdicts:** gold rose a lot over the sample, so every setup is compared with entering on the same side after any session under the same exits. "Edge supported" needs at least 30 trades, a positive mean R with t ≥ 2, a mean above the baseline, and positive results in both halves of the sample.
- **Freshness:** active signals are hidden when the latest bar is more than 4 days old or fewer than 250 sessions are stored.

The workflow step is non-blocking. `python .github/scripts/gold.py build` rebuilds `data/gold/gold.json` from stored history without downloading.

### BTC swing page

`btc.html` (sidebar → **Gold, crypto, forex → BTC swing**) runs the gold page's eight setups, unchanged, on daily bitcoin candles. `.github/scripts/btc.py` builds it, and both pages share `.github/scripts/swing_engine.py` (indicators, setups, trade simulation, statistics and verdicts).

- **Data:** Coinbase Exchange BTC-USD daily candles from 2015-07-20, no API key. Coinbase is US-hosted, so it works from GitHub's runners; Binance's API refuses US traffic. Kraken's public OHLC (last 720 days) is the fallback. Candles close at 00:00 UTC, and the current day's candle is never stored. History lives in `data/btc/history.csv`; each run re-downloads the last 3 stored days in case the exchange revised them.
- **Schedule:** bitcoin trades on weekends, so the workflow also runs daily at 00:23 UTC (05:53 IST). The NSE steps run in that slot too and change nothing when there is no new NSE file.
- **Rules:** same as gold (stop 2 × ATR(14), target 2R, 20-day hold), with 0.40% round-trip cost for an Indian exchange. Perpetual-futures funding is not modelled.
- **Tax:** India taxes crypto (VDA) gains at 30% plus 4% cess and does not allow losses to be set off. The evidence table adds an after-tax mean R: winning trades are taxed at 31.2% and losing trades stay whole. A system that is profitable before tax can lose after it.
- **Sizing:** position value = risk budget ÷ stop distance %, capped at 15% of capital, so no USD/INR rate is needed. Enter your exchange's rupee price to see a BTC quantity.
- **Freshness:** active signals are hidden when the latest candle is more than 2 days old.

`python .github/scripts/btc.py build` rebuilds `data/btc/btc.json` from stored history without downloading.

### Forex scalping page (double-sweep CRT)

`fx.html` (sidebar → **Gold, crypto, forex → Forex scalping**) scans the seven major pairs (EURUSD, GBPUSD, USDJPY, USDCHF, AUDUSD, USDCAD, NZDUSD) for double-sweep candle-range (CRT) setups on 5-minute bars.

- **Rule:** the previous complete H1 candle is the range. During the next hour, once 5-minute bars have traded more than 0.5 pip beyond both its high and its low, the first 5-minute close back inside the range is the signal, against the side swept last. A bar that sweeps both sides voids the hour. Entry at the next bar's open, stop 1 pip beyond the last sweep's extreme, target the far side of the range, exit after 12 bars (1 hour). Skipped if the stop is under 4 pips or the target under 1R. Signals only 07:00–16:00 UTC, Monday–Friday. A single-sweep version (fade the first sweep) is reported as a comparison.
- **Costs:** each pair pays a round-trip cost in pips (EURUSD 1.0, GBPUSD 1.4, USDJPY 1.1, USDCHF 1.6, AUDUSD 1.2, USDCAD 1.6, NZDUSD 1.8), which is a large share of R at scalping stop sizes. The page shows mean R before and after costs.
- **Backtest data:** `.github/scripts/fx.py` downloads Yahoo Finance 5-minute bars (Yahoo keeps about 60 days) and merges them into `data/fx/<PAIR>.csv`, so history grows with every workflow run. Verdicts need 30 trades, t ≥ 2 and positive results in both halves.
- **Live signals:** a scheduled workflow is far too slow for 5-minute signals, so `fx.js` runs the same rule in the browser on Twelve Data 5-minute bars, using a free API key the visitor pastes in. The key stays in that browser's localStorage and is sent only to Twelve Data. It refreshes 25 seconds after each 5-minute close inside the signal window (7 credits per refresh, about 760 of the free plan's 800 a day). `tests/test_fx.py` checks that the Python and JavaScript versions produce identical trades.
- **India:** residents may trade forex only on recognised Indian exchanges through SEBI-registered brokers; of these pairs only EUR-USD, GBP-USD and USD-JPY are listed (futures and options), and offshore forex/CFD brokers are on the RBI Alert List. The page says so at the top.

`python .github/scripts/fx.py build` rebuilds `data/fx/fx.json` from stored bars without downloading.

### Multi-year research archive

`data/history.csv` keeps a rolling ~320 sessions for the live screen. Backtests need several market regimes, so older sessions live in write-once monthly files, `data/archive/YYYY-MM.csv.gz` (same columns, NIFTY 50 included), from January 2013.

- The data comes from NSE's CM-UDiFF bhavcopy (2024 onwards) and the older `cmDDMONYYYYbhav.csv` format (before 2024).
- The archive includes stocks that later delisted, so it suffers less survivorship bias than the live universe.
- A month file is written once when complete, with deterministic gzip, and never rewritten.
- Each daily run archives any newly completed month from `history.csv` (`archive_nse.py sync`), with no extra downloads.

To rebuild or extend the archive (about 35 seconds per month):

```bash
python .github/scripts/archive_nse.py backfill 2013-01 2025-09
```

The evidence on the Scans page and in the scanner banner is computed over archive plus history, one symbol at a time. It reports:
- the trade-rule simulation in R, with t-statistics computed across signal days, not individual trades
- forward returns against the average stock
- results split by market regime and by year

Split and bonus distortions are handled by skipping signals within 250 sessions after or 15 before a one-day move of 40% or more, instead of dropping the whole stock.

### Fundamentals (P/E, market cap, P/B, dividend yield, ROE, ROCE, debt/equity)

Free automated sources are blocked from GitHub's cloud runners: NSE's website returns 403 behind bot protection and Yahoo Finance returns 429. So fundamentals come from a CSV you commit as `data/fundamentals.csv`, refreshed after each quarterly results season.

1. Export a screen covering the stocks you care about from Screener.in or a similar service. Include the NSE code (or ISIN, or company name) plus these columns: current price, P/E, market cap (₹ cr), book value, dividend yield, ROE, ROCE and debt to equity. Save it as CSV (not .xlsx).
2. Commit it as `data/fundamentals.csv`. The push triggers the workflow, which rebuilds and redeploys the site.

Column names are matched loosely, so "Price to Earning", "P/E" and "PE" all work; see `ALIASES` in `.github/scripts/fundamentals.py`. You can also use the plain format in `data/fundamentals.template.csv` (`symbol, as_of, eps_ttm, shares_cr, book_value, dps, roe, roce, debt_to_equity`). Rows match on NSE code first, then ISIN, then company name, using NSE's equity list cached in `data/nse_equity_list.csv`.

How the numbers stay current: the build stores only slow-moving inputs (trailing EPS = price ÷ P/E, shares = market cap ÷ price, book value and dividend per share) and recomputes P/E, market cap, P/B and dividend yield at every daily close. ROE, ROCE and debt/equity are shown as exported. The export date comes from an `as_of` column, or else the file's last commit date.

Safeguards: loss-making companies show "Loss" instead of a negative P/E. If a stock has a ≥40% one-day price jump after the export date (usually a split or bonus), its EPS and share count are stale, so its fundamentals are blanked with a warning until you re-export. Rows that match no NSE EQ symbol are listed in the build log.

With fundamentals loaded, the explorer adds a Fundamentals panel on each stock page, P/E and market cap columns in peers, sector and watchlist tables, five fundamentals scans (value with quality, high ROCE with low debt, dividend yield ≥ 3%, below 1.5× book, uptrend at a reasonable P/E), sector median P/E and total market cap, and fundamentals fields in the custom scan builder. Without the file, these stay hidden.

Run it locally:

```bash
python .github/scripts/build_market_data.py
python -m http.server 8000
```

Then open http://localhost:8000. The page must be served over HTTP; opening `index.html` as a file blocks the data fetches.

## Setup and deployment

1. For a new repository, use the full project package and upload its contents to the root. For the current live EdgeSwing repository, use the selective upgrade archive: extract at the root and upload only the files included in that archive; do not replace the existing `data/` files.
2. In **Settings → Pages**, set **Source** to **GitHub Actions**. This matters: commits made by `GITHUB_TOKEN` do not themselves trigger a branch-based Pages rebuild, so this workflow publishes a Pages artifact directly after refreshing the JSON.
3. The workflow already requests `contents: write`, `pages: write` and `id-token: write`. Ensure repository Actions permissions and Pages deployment policy allow these permissions.
4. Open **Actions → Refresh EDGE NSE research screen → Run workflow** to start the initial backfill immediately. The first run automatically bootstraps history when it detects fewer than 205 equity sessions. Use `force_backfill` only to rebuild the lookback or recover missing recent history.
5. Watch the Actions run and the **github-pages** environment deployment. The workflow commits `data/history.csv`, `data/latest_screen.json`, `data/last_run.json` and the refreshed `data/etf_symbols.csv` cache, then deploys a minimal static artifact containing the website and latest shortlist. Future weekday runs update it automatically.

If the first run reports `source_unavailable`, inspect the workflow log and `data/last_run.json`, then rerun later. NSE can return transient access errors or delay report availability. The first backfill can take several minutes because it checks daily archives. Scheduled workflows run from the repository's default branch, and GitHub may delay scheduled starts. Keep the repository active and periodically check that Actions remains enabled. Benchmark history is refreshed when it is missing, shorter than 61 sessions, or behind the latest equity session.

## Research rules

The automated screen mirrors the existing browser logic:

- **Liquidity floor:** 20-session average close × traded volume must be at least ₹1 crore.
- **Common trend gate:** close > SMA50 > SMA200.
- **Breakout:** close above the prior 20-session high, relative volume ≥ 1.5×, RSI(14) from 52 through 72, and the common trend gate.
- **Pullback:** common trend gate, close above EMA20 within 2.5%, previous close at or below previous EMA20, and RSI(14) from 42 through 62.
- **Relative strength:** 60-session return beats NIFTY 50, the common trend gate holds, and close is above the prior 20-session high. This setup requires a sufficiently complete benchmark series.
- **Edge score:** weighted heuristic using trend, relative volume, RSI and momentum (25% / 20% / 25% / 30%). It is a ranking score, **not** a probability of profit.
- **VWAP (informational, opt-in filter):** daily VWAP = NSE bhavcopy traded value (`TtlTrfVal`) ÷ volume. The 20-session VWAP = sum of traded value ÷ sum of volume over the last 20 sessions, and is blank if any session in the window lacks traded value. A traded value whose implied VWAP falls outside the day's low–high range is discarded. VWAP does not change which setups qualify. The scanner's **VWAP confirmation** filter (default off) can narrow the shortlist to closes above today's VWAP, or above both VWAPs. This is end-of-day VWAP, not the intraday VWAP used for entries during the session. On the first run after this change, the workflow re-downloads up to 25 recent bhavcopies once to add traded value; older stored sessions remain without it.
- **Stop estimate:** close − 2 × simple-average ATR(14). This intentionally may differ from a broker chart using Wilder ATR.
- **Freshness gate:** the overall screen is not marked ready with fewer than 200 equity sessions or if the latest equity date is more than 3 calendar days old (or in the future). Candidate rows are suppressed unless status is `ready`. In addition, automated candidate rows must be from the latest equity session in the stored data; older per-symbol bars are never shown as current setups.

## Data-quality caveats

- **Corporate actions:** raw bhavcopy prices can be unadjusted for splits/bonus issues. A symbol with a one-day close move of at least 40% in stored history is conservatively excluded from candidates and listed as a warning. This is not an automatic adjustment; use split/bonus-adjusted data before treating results as research evidence. Very large genuine moves can also trigger this rule.
- **NIFTY history:** if the NSE index endpoint is blocked or changes, the previous local benchmark may be stale or missing. Read `benchmark_latest_date` and the warnings; relative strength must not be interpreted as available unless benchmark data is current.
- **Universe bias:** the pipeline screens symbols found in the current stored EQ-series bhavcopies. It does not currently preserve point-in-time index membership, delisted symbols, or historical series/classification changes. Survivorship bias can materially distort performance research.
- **Source access and licensing:** the pipeline uses public NSE report URLs. Availability, access controls and data-use permissions can change. Verify NSE terms for your intended personal or commercial use and do not bypass access controls.
- **EOD lag:** this is a previous-session end-of-day research shortlist, not an intraday scanner. Public reports may be late, network restrictions may interrupt the job, and a successful workflow run does not guarantee every input source was available.
- **No independent backtest:** rule screening is not a performance test. Before any real-money decision, run walk-forward and out-of-sample backtests with costs, slippage, corporate-action-adjusted data and realistic fills. Paper trade and reconcile signals before making any readiness claim.

## Manual CSV import

The browser importer still accepts the standard template `date,symbol,open,high,low,close,volume` as well as common older/newer NSE bhavcopy headers. You can select multiple daily CSVs and merge them locally. If your upload succeeds, it switches the current page to the manual dataset; reload the page to load the latest automated output again.

Accepted dates include `YYYY-MM-DD`, `DD-MMM-YYYY` and unambiguous numeric day/month formats. Ambiguous dates such as `10/05/2026` are rejected rather than guessed. Where a Series column exists, only `EQ` rows are imported. Comma-grouped numbers must be correctly quoted in CSV fields.

## Files

- `index.html`, `app.js`, `styles.css`: static website
- `gold.html`, `gold.js`, `.github/scripts/gold.py`, `data/gold/`: gold swing page, its pipeline and data
- `btc.html`, `btc.js`, `.github/scripts/btc.py`, `data/btc/`: BTC swing page, its pipeline and data
- `.github/scripts/swing_engine.py`: setups, backtest and verdicts shared by the gold and BTC pages
- `fx.html`, `fx.js`, `.github/scripts/fx.py`, `data/fx/`: forex scalping page (double-sweep CRT), its pipeline and 5-minute data
- `.github/workflows/refresh-edge-nse.yml`: scheduled and manual trigger
- `.github/scripts/update_nse_data.py`: source ingestion, validation, indicators, screen and JSON generation
- `data/history.csv`: normalized rolling OHLCV history with listed ETFs excluded (populated by Actions)
- `data/etf_symbols.csv`: last successfully downloaded official NSE ETF symbol list, or the curated fallback list until refreshed
- `data/latest_screen.json`: published website data and qualified candidate list
- `data/last_run.json`: ingestion log and warnings
- `tests/test_nse_pipeline.py`: offline parser/indicator tests, run with `python -m unittest discover -s tests -v`

## Safety

This is a research utility, not investment advice. There is no live broker integration, secret storage, order placement, or automatic trade execution. Do not trade from synthetic demo data, stale output, unadjusted-price history, or an unvalidated heuristic score.

## Trade proposals and end-of-day paper tracking

The Stock scanner now turns each screened candidate into a **research proposal** using the capital/risk profile saved in the current browser. The proposal view shows:

- **Setup quality tier:** High (score 70–100), Medium (50–69), or Low (0–49). These bands describe only the existing heuristic score; they are not win probabilities.
- **Entry trigger:** a paper stop-entry trigger set 0.25% above the latest completed signal close, so the proposal is not assumed filled at the same close used to generate it.
- **Initial stop:** the candidate ATR-based stop estimate (`close − 2 × ATR(14)`).
- **Targets:** target 1 at 1R and target 2 at 2R from the planned entry. The tracker recalculates target rails if the entry fills after a gap.
- **Position size:** integer share quantity based on the risk-per-proposal budget, remaining 1.5% aggregate planned/open risk cap, and 15% capital notional cap. The dashboard also estimates round-trip costs from the user-supplied percentage.
- **Time rules:** entry trigger valid for three sessions; after entry, the default max hold is ten sessions. The user can select a 2, 5, 7 or 10 session max holding window.

### EOD tracking logic

`latest_screen.json` includes `recent_market_dates` and compact `recent_eod_bars` for the latest 12 equity sessions. The browser uses these bars to reconcile local proposals on each visit, even if the page was not opened every day:

- Entry activates if a daily high reaches the entry trigger. If the open gaps above the trigger, the open is used as the hypothetical fill and quantity is reduced if required by the stored risk/notional limits.
- Stop-loss takes precedence if stop and target 2 both appear to be touched in the same daily bar, since daily OHLC cannot determine their intraday order.
- Target 2 before stop = **PASS**. Stop-loss or two consecutive EOD closes below EMA20 = **FAIL**. Reaching max holding sessions without target 2 = **TIME EXIT**. No trigger within three sessions = **EXPIRED**.
- A close-to-close move of at least 40% during a tracked proposal pauses automated outcome interpretation and requests manual review for a potential corporate action or data issue.
- If tracking falls outside the published recent-bar window, the tracker requests manual reconciliation instead of fabricating a result.

**Important browser-only limitation:** the proposal ledger and capital settings are stored in `localStorage`, so they belong to that browser/device only. GitHub Actions updates shared market data, but it cannot see the private local ledger. The page must be opened to apply updates to the local ledger; it cannot send an alert while closed, and other devices will not see the same proposals unless you export/import the tracker CSV. No order is placed; hypothetical EOD fill rules are not the same as broker fills.

After adding this release to the deployed repository, run **Actions → Refresh EDGE NSE research screen → Run workflow** once. That generates the new `recent_eod_bars` field and deploys the updated proposal dashboard. Confirm a `ready` run and nonzero recent EOD bar count before using the tracker.
