# Backtest: mirroring Congress buys (rules 2026-12-19.1)

Generated 2026-12-28T22:25 UTC from 5261 Congress stock buys in the ledger (2013-04-29 to 2026-12-22); 954 tickers had price data.

Entry is the first close after the disclosure date; exit is the holding period or the member's next full, non-batch sale. Excess = return minus the same dollars in SPY over the same dates. Trades still inside their hold are marked to the latest close.

**Not included:** the AI score and committee match (they'd need the model re-run on history), real fills, costs and taxes. Leaders/chairs are today's list applied to past trades.

| Scenario | Trades (open) | Avg return | Avg SPY | Avg excess | Median excess | Win rate | Beat SPY | Sized return vs SPY |
|---|---|---|---|---|---|---|---|---|
| Current rules (sized, rule-based holds) | 811 (31) | +12.16% | +9.67% | +2.50 pts | +0.01 pts | 72% | 50% | +13.63% vs +10.65% |
| Every Congress stock buy, 90-day hold | 5013 (2165) | +3.93% | +3.29% | +0.63 pts | +0.12 pts | 69% | 52% | +3.93% vs +3.29% |
| Hold 30 days (current entry rules) | 811 (7) | +4.45% | +4.26% | +0.19 pts | -0.25 pts | 66% | 49% | +4.45% vs +4.26% |
| Hold 60 days (current entry rules) | 811 (10) | +1.30% | +1.70% | -0.41 pts | -0.73 pts | 53% | 46% | +1.30% vs +1.70% |
| Hold 90 days (current entry rules) | 811 (25) | +6.34% | +5.60% | +0.74 pts | -0.27 pts | 67% | 48% | +6.34% vs +5.60% |
| Hold 180 days (current entry rules) | 811 (39) | +17.89% | +13.59% | +4.30 pts | +0.00 pts | 77% | 50% | +17.89% vs +13.59% |
| Hold 180 days, ignore member sales | 811 (41) | +17.95% | +13.66% | +4.29 pts | +0.01 pts | 77% | 50% | +17.95% vs +13.66% |
| Leaders & committee chairs only | 23 (6) | +17.10% | +10.57% | +6.54 pts | +4.03 pts | 74% | 70% | +17.10% vs +10.57% |
| Rank-and-file members only | 788 (21) | +6.33% | +5.64% | +0.69 pts | -0.54 pts | 67% | 48% | +6.33% vs +5.64% |
| Batch-filing buys only (what the filter removes) | 95 (44) | +0.94% | +2.81% | -1.87 pts | -0.30 pts | 59% | 44% | +0.94% vs +2.81% |
| $15k-$50k disclosed | 443 (21) | +6.63% | +5.48% | +1.15 pts | -0.24 pts | 69% | 48% | +6.63% vs +5.48% |
| $50k-$250k disclosed | 302 (4) | +6.79% | +6.41% | +0.38 pts | +0.27 pts | 67% | 50% | +6.79% vs +6.41% |
| $250k+ disclosed | 66 (0) | +2.31% | +2.62% | -0.31 pts | -2.44 pts | 52% | 42% | +2.31% vs +2.62% |
| Filed within 15 days | 315 (4) | +6.92% | +5.84% | +1.08 pts | -0.54 pts | 70% | 47% | +6.92% vs +5.84% |
| Filed 16-30 days after trade | 383 (12) | +7.04% | +5.89% | +1.15 pts | +0.40 pts | 68% | 52% | +7.04% vs +5.89% |
| Filed 31+ days after trade | 197 (16) | +3.06% | +4.66% | -1.60 pts | -2.48 pts | 59% | 41% | +3.06% vs +4.66% |

**95% range for the average excess** (bootstrap): if the range includes 0, the scenario hasn't shown it beats SPY yet. The last two columns measure against the equal-weight S&P 500 (RSP) instead, a fairer yardstick when a few giant companies lead the market.

| Scenario | Avg excess | 95% range | Vs equal-weight (RSP) | RSP 95% range | Trades with RSP prices |
|---|---|---|---|---|---|
| Current rules (sized, rule-based holds) | +2.50 pts | +0.93 to +3.94 | +1.00 pts | -0.49 to +2.55 | 809 |
| Every Congress stock buy, 90-day hold | +0.63 pts | +0.27 to +1.01 | +0.55 pts | +0.16 to +0.92 | 5006 |
| Hold 30 days (current entry rules) | +0.19 pts | -0.54 to +0.91 | +1.89 pts | +1.16 to +2.60 | 809 |
| Hold 60 days (current entry rules) | -0.41 pts | -1.39 to +0.50 | +0.10 pts | -0.90 to +1.08 | 809 |
| Hold 90 days (current entry rules) | +0.74 pts | -0.49 to +1.91 | +0.43 pts | -0.80 to +1.59 | 809 |
| Hold 180 days (current entry rules) | +4.30 pts | +2.38 to +6.24 | +1.45 pts | -0.51 to +3.43 | 809 |
| Hold 180 days, ignore member sales | +4.29 pts | +2.34 to +6.23 | +1.47 pts | -0.50 to +3.43 | 809 |
| Leaders & committee chairs only | +6.54 pts | +0.06 to +13.25 | +3.26 pts | -3.16 to +10.01 | 22 |
| Rank-and-file members only | +0.69 pts | -0.51 to +1.91 | +0.40 pts | -0.83 to +1.67 | 787 |
| Batch-filing buys only (what the filter removes) | -1.87 pts | -4.18 to +0.42 | -2.21 pts | -4.45 to +0.01 | 95 |
| $15k-$50k disclosed | +1.15 pts | -0.49 to +2.75 | +0.78 pts | -0.80 to +2.44 | 442 |
| $50k-$250k disclosed | +0.38 pts | -1.49 to +2.13 | +0.25 pts | -1.61 to +2.10 | 301 |
| $250k+ disclosed | -0.31 pts | -4.98 to +4.69 | -1.05 pts | -5.89 to +4.15 | 66 |
| Filed within 15 days | +1.08 pts | -0.50 to +2.65 | +0.54 pts | -1.15 to +2.15 | 314 |
| Filed 16-30 days after trade | +1.15 pts | -0.75 to +2.89 | +1.02 pts | -0.72 to +2.78 | 382 |
| Filed 31+ days after trade | -1.60 pts | -4.17 to +1.17 | -1.49 pts | -4.07 to +1.33 | 196 |

## By member (current rules, 10+ trades)

| | Trades | Avg return | Avg excess | 95% range | Beat SPY |
|---|---|---|---|---|---|
| Ashley Brooke Moody | 14 | +21.67% | +8.98 pts | -4.29 to +24.01 | 57% |
| Charles Patrick Roberts | 98 | +10.63% | +1.53 pts | -1.46 to +4.83 | 42% |
| James Mountain Inhofe | 66 | +19.12% | +5.79 pts | +0.15 to +11.59 | 59% |
| John Hoeven | 110 | +26.18% | +7.39 pts | +2.68 to +12.59 | 53% |
| John Wright Hickenlooper | 26 | -9.45% | -18.67 pts | -29.03 to -8.56 | 27% |
| Kelly Loeffler | 28 | +19.92% | +2.67 pts | -3.73 to +9.07 | 54% |
| Marjorie Taylor Greene | 13 | +2.51% | -0.94 pts | -7.12 to +4.65 | 46% |
| Markwayne Mullin | 65 | +4.85% | -0.29 pts | -5.15 to +4.49 | 42% |
| Michael McCaul | 10 | +3.29% | -0.83 pts | -7.91 to +9.13 | 20% |
| Michael T. McCaul | 64 | +6.15% | -0.20 pts | -4.70 to +4.51 | 47% |
| Nancy Pelosi | 52 | +11.96% | +6.45 pts | -1.47 to +16.31 | 60% |
| Richard Blumenthal | 10 | +10.06% | +10.43 pts | -1.90 to +21.95 | 60% |
| Ronald Lee Wyden | 137 | +13.97% | +4.69 pts | +2.39 to +7.14 | 55% |
| Sheldon Whitehouse | 14 | +21.19% | +6.63 pts | -2.94 to +16.52 | 57% |
| Susan Margaret Collins | 26 | +4.43% | -0.71 pts | -6.07 to +5.07 | 50% |
| Thomas Hawley Tuberville | 15 | -1.75% | -13.32 pts | -35.55 to +12.07 | 27% |

## By year disclosed (current rules)

| | Trades | Avg return | Avg excess | 95% range | Beat SPY |
|---|---|---|---|---|---|
| 2014 | 36 | +20.09% | +6.05 pts | -0.27 to +14.00 | 53% |
| 2015 | 27 | +14.07% | +1.75 pts | -6.42 to +9.18 | 56% |
| 2016 | 34 | +19.42% | +3.09 pts | -5.53 to +12.28 | 47% |
| 2017 | 67 | +22.63% | +7.61 pts | +1.90 to +14.35 | 54% |
| 2018 | 57 | +17.70% | +3.80 pts | -0.32 to +7.96 | 54% |
| 2019 | 36 | +24.95% | +9.77 pts | +2.10 to +18.49 | 50% |
| 2020 | 226 | +14.17% | +3.63 pts | +1.68 to +5.71 | 52% |
| 2021 | 19 | +2.04% | -4.07 pts | -14.72 to +5.54 | 53% |
| 2022 | 42 | -0.29% | +0.13 pts | -4.45 to +4.83 | 52% |
| 2023 | 12 | +30.21% | +17.54 pts | -5.01 to +47.68 | 50% |
| 2024 | 39 | +6.95% | -0.64 pts | -12.22 to +12.72 | 46% |
| 2025 | 100 | +0.78% | -4.73 pts | -9.30 to -0.35 | 41% |
| 2026 | 116 | +6.36% | +0.99 pts | -2.49 to +4.57 | 49% |

## Track-record rule

Members with 10+ buys whose whole 95% range is below SPY get no size boost (never HIGH, smallest Congress size):

- John Wright Hickenlooper (`john-w-hickenlooper`): 26 buys, -18.67 pts, 95% range -29.03 to -8.56

Small samples (under ~30 trades) are noise; read them as hints, not results.
