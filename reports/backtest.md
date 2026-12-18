# Backtest: mirroring Congress buys (rules 2026-12-14.1)

Generated 2026-12-18T22:25 UTC from 3519 Congress stock buys in the ledger (2013-04-29 to 2026-12-17); 775 tickers had price data.

Entry is the first close after the disclosure date; exit is the holding period or the member's next full, non-batch sale. Excess = return minus the same dollars in SPY over the same dates. Trades still inside their hold are marked to the latest close.

**Not included:** the AI score and committee match (they'd need the model re-run on history), real fills, costs and taxes. Leaders/chairs are today's list applied to past trades.

| Scenario | Trades (open) | Avg return | Avg SPY | Avg excess | Median excess | Win rate | Beat SPY | Sized return vs SPY |
|---|---|---|---|---|---|---|---|---|
| Current rules (sized, rule-based holds) | 811 (31) | +12.16% | +9.61% | +2.55 pts | +0.01 pts | 72% | 50% | +13.63% vs +10.59% |
| Every Congress stock buy, 90-day hold | 3354 (507) | +5.46% | +4.40% | +1.06 pts | -0.16 pts | 63% | 49% | +5.46% vs +4.40% |
| Hold 30 days (current entry rules) | 811 (7) | +4.43% | +4.24% | +0.19 pts | -0.25 pts | 66% | 49% | +4.43% vs +4.24% |
| Hold 60 days (current entry rules) | 811 (11) | +1.27% | +1.68% | -0.41 pts | -0.73 pts | 53% | 46% | +1.27% vs +1.68% |
| Hold 90 days (current entry rules) | 811 (26) | +6.32% | +5.55% | +0.77 pts | -0.21 pts | 67% | 48% | +6.32% vs +5.55% |
| Hold 180 days (current entry rules) | 811 (39) | +17.87% | +13.52% | +4.35 pts | +0.00 pts | 76% | 50% | +17.87% vs +13.52% |
| Hold 180 days, ignore member sales | 811 (41) | +17.93% | +13.59% | +4.34 pts | +0.01 pts | 77% | 50% | +17.93% vs +13.59% |
| Leaders & committee chairs only | 23 (6) | +17.33% | +10.18% | +7.15 pts | +3.12 pts | 70% | 70% | +17.33% vs +10.18% |
| Rank-and-file members only | 788 (21) | +6.32% | +5.60% | +0.72 pts | -0.45 pts | 67% | 48% | +6.32% vs +5.60% |
| Batch-filing buys only (what the filter removes) | 84 (33) | +0.41% | +2.50% | -2.10 pts | -1.92 pts | 50% | 43% | +0.41% vs +2.50% |
| $15k-$50k disclosed | 443 (22) | +6.61% | +5.41% | +1.20 pts | -0.21 pts | 69% | 48% | +6.61% vs +5.41% |
| $50k-$250k disclosed | 302 (4) | +6.78% | +6.39% | +0.39 pts | +0.27 pts | 67% | 50% | +6.78% vs +6.39% |
| $250k+ disclosed | 66 (0) | +2.31% | +2.62% | -0.31 pts | -2.44 pts | 52% | 42% | +2.31% vs +2.62% |
| Filed within 15 days | 315 (4) | +6.93% | +5.83% | +1.10 pts | -0.54 pts | 70% | 47% | +6.93% vs +5.83% |
| Filed 16-30 days after trade | 383 (13) | +7.01% | +5.84% | +1.17 pts | +0.51 pts | 68% | 52% | +7.01% vs +5.84% |
| Filed 31+ days after trade | 196 (15) | +2.92% | +4.57% | -1.64 pts | -2.48 pts | 57% | 41% | +2.92% vs +4.57% |

**95% range for the average excess** (bootstrap): if the range includes 0, the scenario hasn't shown it beats SPY yet. The last two columns measure against the equal-weight S&P 500 (RSP) instead, a fairer yardstick when a few giant companies lead the market.

| Scenario | Avg excess | 95% range | Vs equal-weight (RSP) | RSP 95% range | Trades with RSP prices |
|---|---|---|---|---|---|
| Current rules (sized, rule-based holds) | +2.55 pts | +1.00 to +3.99 | +1.06 pts | -0.44 to +2.62 | 809 |
| Every Congress stock buy, 90-day hold | +1.06 pts | +0.50 to +1.64 | +1.08 pts | +0.52 to +1.67 | 3347 |
| Hold 30 days (current entry rules) | +0.19 pts | -0.54 to +0.90 | +1.89 pts | +1.16 to +2.60 | 809 |
| Hold 60 days (current entry rules) | -0.41 pts | -1.39 to +0.50 | +0.10 pts | -0.90 to +1.08 | 809 |
| Hold 90 days (current entry rules) | +0.77 pts | -0.46 to +1.95 | +0.47 pts | -0.75 to +1.63 | 809 |
| Hold 180 days (current entry rules) | +4.35 pts | +2.42 to +6.30 | +1.50 pts | -0.46 to +3.46 | 809 |
| Hold 180 days, ignore member sales | +4.34 pts | +2.41 to +6.30 | +1.53 pts | -0.44 to +3.49 | 809 |
| Leaders & committee chairs only | +7.15 pts | +0.87 to +13.77 | +3.95 pts | -2.25 to +10.54 | 22 |
| Rank-and-file members only | +0.72 pts | -0.49 to +1.94 | +0.44 pts | -0.80 to +1.71 | 787 |
| Batch-filing buys only (what the filter removes) | -2.10 pts | -4.71 to +0.48 | -2.40 pts | -4.95 to +0.17 | 84 |
| $15k-$50k disclosed | +1.20 pts | -0.45 to +2.80 | +0.84 pts | -0.74 to +2.49 | 442 |
| $50k-$250k disclosed | +0.39 pts | -1.46 to +2.17 | +0.27 pts | -1.63 to +2.11 | 301 |
| $250k+ disclosed | -0.31 pts | -4.98 to +4.69 | -1.05 pts | -5.89 to +4.15 | 66 |
| Filed within 15 days | +1.10 pts | -0.48 to +2.68 | +0.57 pts | -1.10 to +2.19 | 314 |
| Filed 16-30 days after trade | +1.17 pts | -0.71 to +2.90 | +1.04 pts | -0.69 to +2.81 | 382 |
| Filed 31+ days after trade | -1.64 pts | -4.20 to +1.21 | -1.51 pts | -4.20 to +1.33 | 195 |

## By member (current rules, 10+ trades)

| | Trades | Avg return | Avg excess | 95% range | Beat SPY |
|---|---|---|---|---|---|
| Ashley Brooke Moody | 14 | +21.67% | +8.98 pts | -4.29 to +24.01 | 57% |
| Charles Patrick Roberts | 98 | +10.63% | +1.53 pts | -1.46 to +4.83 | 42% |
| James Mountain Inhofe | 66 | +19.12% | +5.88 pts | +0.29 to +11.67 | 59% |
| John Hoeven | 110 | +26.18% | +7.39 pts | +2.68 to +12.59 | 53% |
| John Wright Hickenlooper | 26 | -9.45% | -18.67 pts | -29.03 to -8.56 | 27% |
| Kelly Loeffler | 28 | +19.92% | +2.67 pts | -3.73 to +9.07 | 54% |
| Marjorie Taylor Greene | 13 | +2.51% | -0.94 pts | -7.12 to +4.65 | 46% |
| Markwayne Mullin | 65 | +4.85% | -0.29 pts | -5.15 to +4.49 | 42% |
| Michael McCaul | 10 | +3.29% | -0.83 pts | -7.91 to +9.13 | 20% |
| Michael T. McCaul | 64 | +6.15% | -0.20 pts | -4.70 to +4.51 | 47% |
| Nancy Pelosi | 52 | +11.95% | +6.52 pts | -1.34 to +16.38 | 60% |
| Richard Blumenthal | 10 | +10.06% | +10.43 pts | -1.90 to +21.95 | 60% |
| Ronald Lee Wyden | 137 | +13.97% | +4.69 pts | +2.39 to +7.14 | 55% |
| Sheldon Whitehouse | 14 | +22.09% | +7.64 pts | -1.18 to +17.29 | 57% |
| Susan Margaret Collins | 26 | +4.43% | -0.71 pts | -6.07 to +5.06 | 50% |
| Thomas Hawley Tuberville | 15 | -1.75% | -13.32 pts | -35.55 to +12.07 | 27% |

## By year disclosed (current rules)

| | Trades | Avg return | Avg excess | 95% range | Beat SPY |
|---|---|---|---|---|---|
| 2014 | 36 | +20.09% | +6.04 pts | -0.27 to +14.00 | 53% |
| 2015 | 27 | +14.07% | +1.75 pts | -6.42 to +9.18 | 56% |
| 2016 | 34 | +19.42% | +3.18 pts | -5.36 to +12.29 | 47% |
| 2017 | 67 | +22.63% | +7.65 pts | +1.96 to +14.35 | 54% |
| 2018 | 57 | +17.70% | +3.80 pts | -0.32 to +7.95 | 54% |
| 2019 | 36 | +24.95% | +9.77 pts | +2.10 to +18.50 | 50% |
| 2020 | 226 | +14.17% | +3.63 pts | +1.68 to +5.71 | 52% |
| 2021 | 19 | +2.04% | -4.07 pts | -14.72 to +5.54 | 53% |
| 2022 | 42 | -0.29% | +0.13 pts | -4.45 to +4.83 | 52% |
| 2023 | 12 | +30.21% | +17.54 pts | -5.01 to +47.68 | 50% |
| 2024 | 39 | +6.95% | -0.65 pts | -12.22 to +12.72 | 46% |
| 2025 | 100 | +0.78% | -4.73 pts | -9.30 to -0.35 | 41% |
| 2026 | 116 | +6.32% | +1.32 pts | -2.18 to +4.90 | 49% |

## Track-record rule

Members with 10+ buys whose whole 95% range is below SPY get no size boost (never HIGH, smallest Congress size):

- John Wright Hickenlooper (`john-w-hickenlooper`): 26 buys, -18.67 pts, 95% range -29.03 to -8.56

Small samples (under ~30 trades) are noise; read them as hints, not results.
