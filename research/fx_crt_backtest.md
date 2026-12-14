# Double-sweep CRT backtest, 2024-01-01 to 2026-12-11

Source: FXCM public candle files: BID 1-minute candles -> 5-minute bars.

## All pairs, page rules

| | Trades | Win % | Mean R before costs | Mean R after costs | t | PF | 1st / 2nd half | Verdict |
|---|---|---|---|---|---|---|---|---|
| Double sweep | 868 | 38.0 | 0.041 | -0.19 | -4.18 | 0.73 | -0.226 / -0.153 | negative |
| Single sweep | 12832 | 36.6 | -0.005 | -0.224 | -19.8 | 0.67 | -0.202 / -0.246 | negative |

Double-sweep trades per week, all pairs: 5.65

## By pair (double sweep)

| | Trades | Win % | Mean R before costs | Mean R after costs | t | PF | 1st / 2nd half | Verdict |
|---|---|---|---|---|---|---|---|---|
| EURUSD | 129 | 38.8 | 0.026 | -0.153 | -1.34 | 0.77 | -0.264 / -0.043 | no_edge |
| GBPUSD | 181 | 39.2 | 0.044 | -0.185 | -1.83 | 0.74 | -0.261 / -0.111 | no_edge |
| USDJPY | 203 | 31.5 | -0.011 | -0.174 | -1.66 | 0.77 | -0.282 / -0.067 | no_edge |
| USDCHF | 109 | 39.4 | 0.109 | -0.179 | -1.47 | 0.74 | -0.069 / -0.287 | no_edge |
| AUDUSD | 76 | 44.7 | 0.082 | -0.146 | -1.06 | 0.77 | -0.142 / -0.15 | no_edge |
| USDCAD | 107 | 38.3 | 0.007 | -0.283 | -2.26 | 0.63 | -0.2 / -0.365 | negative |
| NZDUSD | 63 | 42.9 | 0.116 | -0.238 | -1.63 | 0.64 | -0.249 / -0.228 | no_edge |

## By year (double sweep)

| | Trades | Win % | Mean R before costs | Mean R after costs | t | PF | 1st / 2nd half | Verdict |
|---|---|---|---|---|---|---|---|---|
| 2024 | 311 | 36.3 | 0.015 | -0.222 | -3.01 | 0.69 | -0.084 / -0.359 | negative |
| 2025 | 328 | 38.1 | 0.063 | -0.159 | -2.08 | 0.78 | -0.234 / -0.084 | negative |
| 2026 | 229 | 40.2 | 0.043 | -0.189 | -2.18 | 0.73 | -0.069 / -0.307 | negative |

## By session (double sweep)

| | Trades | Win % | Mean R before costs | Mean R after costs | t | PF | 1st / 2nd half | Verdict |
|---|---|---|---|---|---|---|---|---|
| London | 405 | 36.0 | -0.053 | -0.29 | -4.85 | 0.6 | -0.317 / -0.264 | negative |
| London/NY overlap | 463 | 39.7 | 0.123 | -0.101 | -1.52 | 0.85 | -0.142 / -0.061 | no_edge |

## By side (double sweep)

| | Trades | Win % | Mean R before costs | Mean R after costs | t | PF | 1st / 2nd half | Verdict |
|---|---|---|---|---|---|---|---|---|
| long | 453 | 38.2 | 0.017 | -0.211 | -3.39 | 0.71 | -0.336 / -0.086 | negative |
| short | 415 | 37.8 | 0.067 | -0.166 | -2.51 | 0.76 | -0.121 / -0.212 | negative |

## By signal hour (UTC) (double sweep)

| | Trades | Win % | Mean R before costs | Mean R after costs | t | PF | 1st / 2nd half | Verdict |
|---|---|---|---|---|---|---|---|---|
| 07 | 126 | 34.9 | -0.098 | -0.33 | -3.1 | 0.57 | -0.228 / -0.431 | negative |
| 08 | 103 | 46.6 | 0.188 | -0.045 | -0.36 | 0.92 | -0.012 / -0.078 | no_edge |
| 09 | 52 | 19.2 | -0.397 | -0.64 | -4.72 | 0.26 | -0.358 / -0.922 | negative |
| 10 | 45 | 40.0 | 0.002 | -0.244 | -1.4 | 0.63 | -0.668 / 0.161 | no_edge |
| 11 | 79 | 32.9 | -0.103 | -0.344 | -2.47 | 0.56 | -0.608 / -0.087 | negative |
| 12 | 128 | 36.7 | -0.001 | -0.236 | -2.04 | 0.68 | -0.378 / -0.093 | negative |
| 13 | 130 | 45.4 | 0.272 | 0.043 | 0.33 | 1.06 | 0.01 / 0.075 | weak |
| 14 | 123 | 38.2 | 0.156 | -0.062 | -0.46 | 0.91 | -0.035 / -0.089 | no_edge |
| 15 | 82 | 37.8 | 0.03 | -0.178 | -1.11 | 0.76 | -0.237 / -0.118 | no_edge |

## Cost sensitivity (double sweep)

| Cost multiple | Mean R | t |
|---|---|---|
| 0.5x | -0.074 | -1.65 |
| 1.5x | -0.305 | -6.7 |
| 2.0x | -0.42 | -9.19 |

## Robustness variants (double sweep, all pairs)

| | Trades | Win % | Mean R before costs | Mean R after costs | t | PF | 1st / 2nd half | Verdict |
|---|---|---|---|---|---|---|---|---|
| Page rules | 868 | 38.0 | 0.041 | -0.19 | -4.18 | 0.73 | -0.226 / -0.153 | negative |
| Hold 24 bars (2 h) | 868 | 37.2 | 0.037 | -0.193 | -4.05 | 0.74 | -0.216 / -0.171 | negative |
| Min stop 2 pips | 1556 | 33.7 | 0.006 | -0.342 | -9.15 | 0.6 | -0.339 / -0.345 | negative |
| Min stop 8 pips | 190 | 41.6 | 0.068 | -0.055 | -0.61 | 0.9 | 0.065 / -0.175 | no_edge |
| Sweep threshold 0 | 1023 | 37.0 | 0.01 | -0.223 | -5.37 | 0.69 | -0.215 / -0.231 | negative |
| All hours (00-24 UTC) | 1498 | 36.8 | -0.003 | -0.233 | -7.05 | 0.67 | -0.241 / -0.224 | negative |

## Data

- EURUSD: 187677 5-min bars, 2024-01-07T22:05 to 2026-12-11T21:55, source fxcm, failed files 0, median bid/ask spread 0.2 pips
- GBPUSD: 187579 5-min bars, 2024-01-07T22:05 to 2026-12-11T21:55, source fxcm, failed files 0, median bid/ask spread 0.4 pips
- USDJPY: 187102 5-min bars, 2024-01-07T22:25 to 2026-12-11T21:55, source fxcm, failed files 0, median bid/ask spread 0.4 pips
- USDCHF: 186664 5-min bars, 2024-01-07T22:05 to 2026-12-11T21:55, source fxcm, failed files 0, median bid/ask spread 0.4 pips
- AUDUSD: 187556 5-min bars, 2024-01-07T22:00 to 2026-12-11T21:55, source fxcm, failed files 0, median bid/ask spread 0.2 pips
- USDCAD: 187459 5-min bars, 2024-01-07T22:15 to 2026-12-11T21:55, source fxcm, failed files 0, median bid/ask spread 0.4 pips
- NZDUSD: 187508 5-min bars, 2024-01-07T22:00 to 2026-12-11T21:55, source fxcm, failed files 0, median bid/ask spread 0.3 pips
