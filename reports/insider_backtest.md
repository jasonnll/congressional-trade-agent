# Backtest: mirroring insider purchases (rules 2026-12-05.2)

Generated 2026-12-05 05:32 UTC from SEC Form 4 data sets, 12 quarters (2024-01-02 to 2026-09-30): 33118 open-market purchase filings, 18567 by officers/directors outside 10b5-1 plans at $10k+, 8199 meeting the bot's $100k+ rule. 3159 of 3357 tickers had prices (541 bot-rule signals had none and are left out).

Entry is the first close after the filing date; exit after the hold (180 days unless stated). One position per stock at a time. Excess = return minus the same dollars in SPY over the same dates.

**Not included:** the AI score; stocks that no longer trade (they have no prices, which flatters the results); costs and taxes. "Small"/"large" use IEX dollar volume as the size measure (cutoffs $163,907 / $1,992,630 per day on IEX).

Data notes: 2026Q4: not published yet

| Scenario | Trades (open) | Avg return | Avg SPY | Avg excess | Median excess | Beat SPY | 95% range |
|---|---|---|---|---|---|---|---|
| Bot's insider rules (officer/director, no 10b5-1, $100k+) | 3367 (449) | +4.81% | +7.84% | -3.04 pts | -6.73 pts | 39% | -4.63 to -1.33 |
| Wider net: officer/director buys $10k+ | 5503 (706) | +6.34% | +8.00% | -1.66 pts | -6.35 pts | 40% | -3.39 to +0.24 |
| Hold 90 days | 3923 (128) | +2.65% | +4.32% | -1.67 pts | -3.99 pts | 42% | -2.69 to -0.59 |
| Hold 365 days | 2836 (1005) | +8.14% | +12.39% | -4.25 pts | -9.51 pts | 39% | -6.93 to -1.33 |
| Cluster: 2+ insiders within 14 days | 1309 (168) | +4.34% | +8.20% | -3.86 pts | -8.77 pts | 38% | -6.63 to -1.10 |
| Single insider (no cluster) | 2671 (377) | +5.50% | +7.77% | -2.27 pts | -5.90 pts | 40% | -3.93 to -0.48 |
| Cluster: 3+ insiders | 679 (84) | +3.88% | +8.11% | -4.23 pts | -8.23 pts | 38% | -7.72 to -0.30 |
| CEO or CFO bought | 1349 (201) | +3.84% | +7.78% | -3.94 pts | -7.57 pts | 38% | -6.52 to -1.09 |
| Other officers and directors | 2622 (341) | +5.12% | +7.89% | -2.77 pts | -6.60 pts | 40% | -4.51 to -0.94 |
| Smallest third by trading volume | 1117 (159) | +1.49% | +7.73% | -6.24 pts | -11.55 pts | 35% | -9.39 to -2.65 |
| Largest third by trading volume | 1110 (155) | +7.15% | +7.55% | -0.40 pts | -4.02 pts | 43% | -2.37 to +1.85 |
| Bought after a 10%+ drop (20 days) | 1315 (178) | +6.43% | +8.22% | -1.79 pts | -8.59 pts | 39% | -4.80 to +1.28 |
| No prior drop | 2372 (325) | +4.87% | +7.78% | -2.91 pts | -5.49 pts | 41% | -4.64 to -1.08 |
| Raised holdings 10%+ | 2113 (291) | +5.44% | +7.83% | -2.39 pts | -6.66 pts | 39% | -4.36 to -0.23 |
| Raised holdings under 10% | 1437 (182) | +6.59% | +7.93% | -1.34 pts | -5.41 pts | 41% | -3.57 to +1.08 |
| $1M+ purchase | 1010 (151) | +3.44% | +7.29% | -3.86 pts | -8.10 pts | 38% | -6.59 to -1.12 |
| 2+ of the patterns (cluster, CEO/CFO, small, drop, raised 10%+) | 2185 (300) | +5.02% | +8.09% | -3.07 pts | -7.59 pts | 38% | -5.32 to -0.78 |
| 3+ of the patterns | 1097 (151) | +3.81% | +7.89% | -4.08 pts | -10.55 pts | 37% | -7.47 to -0.49 |
| None of the patterns | 519 (84) | +7.18% | +7.26% | -0.08 pts | -3.67 pts | 44% | -3.01 to +3.29 |

## By year filed (bot's rules)

| | Trades | Avg excess | 95% range | Beat SPY |
|---|---|---|---|---|
| 2024 | 1074 | -3.86 pts | -6.57 to -1.12 | 39% |
| 2025 | 1349 | +0.31 pts | -2.31 to +3.15 | 40% |
| 2026 | 1121 | -6.26 pts | -8.66 to -3.79 | 39% |

A pattern is worth turning on only if its 95% range sits clearly above the bot's rules and above zero, on enough trades (a few hundred). Small groups are noise.
