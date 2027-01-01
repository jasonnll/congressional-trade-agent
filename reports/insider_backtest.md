# Backtest: mirroring insider purchases (rules 2027-01-21.1)

Generated 2027-01-01 22:47 UTC from SEC Form 4 data sets, 12 quarters (2024-04-01 to 2026-09-30): 30261 open-market purchase filings, 17166 by officers/directors outside 10b5-1 plans at $10k+, 7648 meeting the bot's $100k+ rule. 3039 of 3224 tickers had prices (494 bot-rule signals had none and are left out).

Entry is the first close after the filing date; exit after the hold (180 days unless stated). One position per stock at a time. Excess = return minus the same dollars in SPY over the same dates. The last two columns measure against the equal-weight S&P 500 (RSP) and small caps (IWM) instead, with 95% ranges: fairer yardsticks when a few giant companies lead the market.

**Not included:** the AI score; stocks that no longer trade (they have no prices, which flatters the results); costs and taxes. "Small"/"large" use IEX dollar volume as the size measure (cutoffs $169,038 / $2,079,261 per day on IEX).

Data notes: 2027Q1: not published yet; 2026Q4: not published yet

| Scenario | Trades (open) | Avg return | Avg SPY | Avg excess | Median excess | Beat SPY | 95% range | Vs equal-weight (RSP) | Vs small caps (IWM) |
|---|---|---|---|---|---|---|---|---|---|
| Bot's insider rules (officer/director, no 10b5-1, $100k+) | 3156 (358) | +4.54% | +7.69% | -3.15 pts | -6.97 pts | 39% | -4.71 to -1.40 | -2.00 (-3.58 to -0.24) | -2.79 (-4.35 to -1.05) |
| Wider net: officer/director buys $10k+ | 5094 (568) | +6.59% | +7.90% | -1.31 pts | -6.45 pts | 40% | -3.08 to +0.88 | -0.02 (-1.80 to +2.13) | -0.90 (-2.66 to +1.27) |
| Hold 90 days | 3670 (20) | +2.64% | +4.23% | -1.59 pts | -3.82 pts | 42% | -2.65 to -0.56 | -1.03 (-2.09 to +0.04) | -1.65 (-2.69 to -0.64) |
| Hold 365 days | 2643 (931) | +5.76% | +11.58% | -5.82 pts | -11.12 pts | 37% | -8.24 to -3.22 | -4.46 (-6.88 to -1.83) | -3.76 (-6.21 to -1.14) |
| Cluster: 2+ insiders within 14 days | 1230 (130) | +3.33% | +8.05% | -4.72 pts | -9.48 pts | 37% | -7.40 to -1.78 | -3.44 (-6.18 to -0.45) | -4.50 (-7.17 to -1.53) |
| Single insider (no cluster) | 2504 (300) | +5.45% | +7.57% | -2.12 pts | -6.19 pts | 40% | -3.88 to -0.17 | -1.05 (-2.83 to +0.90) | -1.87 (-3.60 to +0.09) |
| Cluster: 3+ insiders | 633 (62) | +2.96% | +7.91% | -4.95 pts | -9.22 pts | 38% | -8.59 to -0.83 | -3.72 (-7.42 to +0.37) | -4.64 (-8.27 to -0.44) |
| CEO or CFO bought | 1278 (166) | +2.55% | +7.57% | -5.02 pts | -8.71 pts | 37% | -7.80 to -2.14 | -3.96 (-6.82 to -1.06) | -4.56 (-7.37 to -1.59) |
| Other officers and directors | 2450 (272) | +5.14% | +7.73% | -2.59 pts | -6.62 pts | 40% | -4.42 to -0.68 | -1.41 (-3.26 to +0.49) | -2.30 (-4.13 to -0.36) |
| Smallest third by trading volume | 1058 (126) | +1.01% | +7.50% | -6.49 pts | -11.55 pts | 34% | -9.86 to -2.97 | -5.24 (-8.63 to -1.62) | -5.69 (-9.02 to -2.02) |
| Largest third by trading volume | 1034 (126) | +7.33% | +7.47% | -0.14 pts | -3.88 pts | 43% | -2.29 to +2.20 | +0.76 (-1.39 to +3.07) | +0.05 (-2.12 to +2.35) |
| Bought after a 10%+ drop (20 days) | 1243 (150) | +5.65% | +8.09% | -2.45 pts | -8.72 pts | 38% | -5.40 to +0.75 | -1.25 (-4.27 to +1.97) | -2.24 (-5.15 to +0.94) |
| No prior drop | 2211 (251) | +4.49% | +7.57% | -3.08 pts | -5.81 pts | 40% | -4.95 to -1.19 | -1.83 (-3.70 to +0.08) | -2.64 (-4.44 to -0.73) |
| Raised holdings 10%+ | 1993 (222) | +4.59% | +7.65% | -3.05 pts | -7.17 pts | 39% | -5.10 to -0.92 | -1.94 (-4.03 to +0.19) | -2.64 (-4.66 to -0.51) |
| Raised holdings under 10% | 1336 (145) | +6.12% | +7.72% | -1.60 pts | -5.57 pts | 41% | -3.75 to +0.60 | -0.49 (-2.60 to +1.72) | -1.37 (-3.49 to +0.82) |
| $1M+ purchase | 952 (122) | +3.32% | +7.07% | -3.75 pts | -8.59 pts | 38% | -6.64 to -0.85 | -2.91 (-5.85 to +0.02) | -3.24 (-6.14 to -0.35) |
| 2+ of the patterns (cluster, CEO/CFO, small, drop, raised 10%+) | 2071 (241) | +4.34% | +7.92% | -3.58 pts | -8.21 pts | 38% | -5.79 to -1.35 | -2.38 (-4.60 to -0.10) | -3.26 (-5.45 to -1.02) |
| 3+ of the patterns | 1042 (120) | +1.84% | +7.68% | -5.84 pts | -11.74 pts | 35% | -9.23 to -2.29 | -4.76 (-8.18 to -1.21) | -5.28 (-8.65 to -1.69) |
| None of the patterns | 467 (62) | +7.33% | +6.83% | +0.50 pts | -3.39 pts | 44% | -2.88 to +3.92 | +1.25 (-2.15 to +4.70) | +0.85 (-2.53 to +4.26) |

## By year filed (bot's rules)

| | Trades | Avg excess | 95% range | Beat SPY | Vs equal-weight (RSP) | Vs small caps (IWM) |
|---|---|---|---|---|---|---|
| 2024 | 858 | -2.93 pts | -6.00 to +0.17 | 40% | -0.90 (-3.96 to +2.22) | +0.82 (-2.20 to +3.90) |
| 2025 | 1349 | +0.32 pts | -2.31 to +3.17 | 40% | +3.45 (+0.79 to +6.29) | -3.30 (-5.92 to -0.45) |
| 2026 | 1121 | -7.41 pts | -9.92 to -4.81 | 38% | -8.83 (-11.39 to -6.15) | -5.03 (-7.59 to -2.37) |

A pattern is worth turning on only if its 95% range sits clearly above the bot's rules and above zero, on enough trades (a few hundred). Small groups are noise.
