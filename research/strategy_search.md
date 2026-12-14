# Pre-registered strategy search

In-sample up to 2023-01-01 (exclusive); out-of-sample from it. Long only. Costs {'BTC': 0.004, 'GOLD': 0.0015, 'NSE': 0.0035}; BTC tax {'BTC': 0.312}.

## BTC (Coinbase BTC-USD)

IS 2016-04-05 to 2022-12-31; OOS 2023-01-01 to 2026-12-13.

**Selected on in-sample data: none. Verdict: nothing selected.** No candidate beat the benchmark's in-sample Sharpe with enough trades.

| Strategy | IS CAGR % | IS Sharpe | IS max DD % | IS trades | OOS CAGR % | OOS Sharpe | OOS max DD % | OOS trades | Exposure % |
|---|---|---|---|---|---|---|---|---|---|
| Buy and hold (benchmark) | 72.41 / 63.38 after tax | 1.1 | 83.8 | | 30.65 / 23.34 after tax | 0.8 | 65.5 | | 100 |
| tsmom_12m | 74.1 | 1.17 | 78.6 | 3 | 22.4 | 0.69 | 59.1 | 2 | 74.1 |
| sma_50_200 | 65.2 | 1.1 | 83.0 | 4 | -3.71 | 0.1 | 65.3 | 5 | 64.7 |
| above_sma200 | 56.75 | 1.04 | 79.5 | 18 | 19.48 | 0.65 | 38.5 | 17 | 66.3 |
| donchian_55_20 | 45.41 | 1.01 | 63.0 | 19 | 10.57 | 0.48 | 44.9 | 17 | 38.5 |
| donchian_20_10 | 36.69 | 0.87 | 67.6 | 48 | 15.95 | 0.64 | 37.5 | 30 | 43.0 |
| swing_breakout_20 | 16.61 | 0.7 | 35.4 | 44 | -7.55 | -0.27 | 38.1 | 29 | 21.6 |
| rsi2_dip | -2.87 | 0.05 | 33.8 | 48 | 5.05 | 0.36 | 24.5 | 44 | 14.1 |
| bollinger_dip | -7.49 | -0.03 | 64.6 | 14 | 12.64 | 0.76 | 15.3 | 17 | 11.7 |
| swing_golden_reclaim | -2.48 | -0.05 | 40.5 | 16 | -9.85 | -0.64 | 42.1 | 16 | 13.8 |
| swing_trend_pullback | -11.07 | -0.18 | 72.7 | 39 | -7.8 | -0.3 | 31.0 | 23 | 22.1 |
| swing_rsi2_dip | -15.09 | -0.33 | 71.7 | 34 | -9.2 | -0.32 | 33.6 | 28 | 25.1 |

## Gold (GOLDBEES)

IS 2014-01-17 to 2022-12-30; OOS 2023-01-02 to 2026-12-14.

**Selected on in-sample data: none. Verdict: nothing selected.** No candidate beat the benchmark's in-sample Sharpe with enough trades.

| Strategy | IS CAGR % | IS Sharpe | IS max DD % | IS trades | OOS CAGR % | OOS Sharpe | OOS max DD % | OOS trades | Exposure % |
|---|---|---|---|---|---|---|---|---|---|
| Buy and hold (benchmark) | 6.22 | 0.54 | 22.4 | | 22.75 | 1.11 | 31.7 | | 100 |
| above_sma200 | 5.32 | 0.53 | 14.0 | 39 | 25.29 | 1.24 | 24.4 | 5 | 91.9 |
| sma_50_200 | 5.02 | 0.52 | 18.6 | 6 | 25.69 | 1.25 | 24.4 | 1 | 95.0 |
| donchian_55_20 | 2.61 | 0.35 | 13.5 | 23 | 17.59 | 1.04 | 20.7 | 8 | 54.8 |
| tsmom_12m | 3.18 | 0.34 | 23.0 | 7 | 22.7 | 1.1 | 31.7 | 0 | 99.1 |
| donchian_20_10 | 2.51 | 0.3 | 25.7 | 51 | 15.18 | 0.97 | 21.2 | 22 | 48.7 |
| rsi2_dip | 1.17 | 0.27 | 7.9 | 51 | -1.56 | -0.1 | 20.7 | 40 | 20.0 |
| swing_trend_pullback | 0.82 | 0.14 | 27.3 | 37 | 5.76 | 0.6 | 14.6 | 24 | 38.2 |
| swing_rsi2_dip | 0.73 | 0.14 | 15.8 | 33 | 1.63 | 0.2 | 20.2 | 25 | 42.8 |
| bollinger_dip | -0.3 | -0.06 | 9.0 | 13 | 2.35 | 0.34 | 9.7 | 8 | 11.3 |
| swing_golden_reclaim | -2.49 | -0.33 | 35.9 | 29 | 0.19 | 0.06 | 15.9 | 15 | 21.5 |
| swing_breakout_20 | -3.53 | -0.55 | 29.3 | 33 | 6.44 | 0.75 | 12.3 | 17 | 22.8 |

## NSE stocks (200 most liquid)

IS 2014-01-17 to 2022-12-30; OOS 2023-01-02 to 2026-11-30.

**Selected on in-sample data: xs_low_vol. Verdict: FAILS.** OOS Sharpe 0.71 vs benchmark 0.72, OOS CAGR 7.24%.

| Strategy | IS CAGR % | IS Sharpe | IS max DD % | IS trades | OOS CAGR % | OOS Sharpe | OOS max DD % | OOS trades | Exposure % |
|---|---|---|---|---|---|---|---|---|---|
| Buy and hold (benchmark) | 12.77 | 0.79 | 38.4 | | 10.11 | 0.72 | 15.8 | | 100 |
| Equal-weight top-200 universe (reference) | 8.17 | 0.5 | 49.2 | | 13.62 | 0.84 | 23.9 | | |
| xs_low_vol **(selected)** | 15.34 | 1.13 | 26.9 | 107 | 7.24 | 0.71 | 20.9 | 47 | 100.0 |
| sma_50_200 | 11.13 | 0.7 | 28.5 | 212 | 21.46 | 1.38 | 19.1 | 79 | 100.0 |
| xs_momentum_12_1 | 15.23 | 0.7 | 44.6 | 107 | 21.94 | 0.9 | 38.3 | 47 | 100.0 |
| above_sma200 | 10.75 | 0.68 | 33.3 | 1089 | 5.24 | 0.44 | 31.0 | 441 | 100.0 |
| tsmom_12m | 8.6 | 0.57 | 39.8 | 217 | 16.03 | 1.17 | 21.0 | 68 | 100.0 |
| donchian_55_20 | 5.08 | 0.44 | 33.1 | 898 | 7.17 | 0.71 | 15.2 | 330 | 100.0 |
| xs_52w_high | 6.56 | 0.43 | 36.6 | 107 | 10.7 | 0.65 | 25.9 | 47 | 100.0 |
| donchian_20_10 | 4.98 | 0.4 | 34.7 | 2078 | 7.45 | 0.61 | 20.5 | 831 | 100.0 |
| bollinger_dip | 0.71 | 0.13 | 49.3 | 1711 | -0.39 | 0.04 | 26.2 | 753 | 99.5 |
| rsi2_dip | -1.87 | -0.03 | 44.7 | 6087 | 0.31 | 0.09 | 23.4 | 2401 | 99.0 |
