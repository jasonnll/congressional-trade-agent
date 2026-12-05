# Backtest: mirroring Congress buys (rules 2026-12-05.3)

Generated 2026-12-05T05:46 UTC from 3450 Congress stock buys in the ledger (2013-04-29 to 2026-12-03); 762 tickers had price data.

Entry is the first close after the disclosure date; exit is the holding period or the member's next full, non-batch sale. Excess = return minus the same dollars in SPY over the same dates. Trades still inside their hold are marked to the latest close.

**Not included:** the AI score and committee match (they'd need the model re-run on history), real fills, costs and taxes. Leaders/chairs are today's list applied to past trades.

| Scenario | Trades (open) | Avg return | Avg SPY | Avg excess | Median excess | Win rate | Beat SPY | Sized return vs SPY |
|---|---|---|---|---|---|---|---|---|
| Current rules (sized, rule-based holds) | 805 (27) | +12.26% | +9.66% | +2.60 pts | +0.00 pts | 72% | 50% | +13.73% vs +10.65% |
| Every Congress stock buy, 90-day hold | 3290 (449) | +5.54% | +4.40% | +1.14 pts | +0.04 pts | 64% | 50% | +5.54% vs +4.40% |
| Hold 30 days (current entry rules) | 805 (3) | +4.43% | +4.25% | +0.18 pts | -0.26 pts | 66% | 49% | +4.43% vs +4.25% |
| Hold 60 days (current entry rules) | 805 (20) | +1.32% | +1.70% | -0.39 pts | -0.73 pts | 53% | 46% | +1.32% vs +1.70% |
| Hold 90 days (current entry rules) | 805 (22) | +6.39% | +5.57% | +0.82 pts | -0.36 pts | 67% | 48% | +6.39% vs +5.57% |
| Hold 180 days (current entry rules) | 805 (35) | +18.03% | +13.60% | +4.43 pts | +0.00 pts | 77% | 50% | +18.03% vs +13.60% |
| Hold 180 days, ignore member sales | 805 (35) | +18.08% | +13.66% | +4.43 pts | +0.00 pts | 77% | 50% | +18.08% vs +13.66% |
| Leaders & committee chairs only | 22 (5) | +18.11% | +10.38% | +7.73 pts | +4.09 pts | 73% | 68% | +18.11% vs +10.38% |
| Rank-and-file members only | 783 (18) | +6.36% | +5.62% | +0.75 pts | -0.55 pts | 67% | 48% | +6.36% vs +5.62% |
| Batch-filing buys only (what the filter removes) | 84 (33) | +1.82% | +2.42% | -0.60 pts | +0.12 pts | 58% | 51% | +1.82% vs +2.42% |
| $15k-$50k disclosed | 439 (19) | +6.75% | +5.43% | +1.31 pts | -0.21 pts | 69% | 48% | +6.75% vs +5.43% |
| $50k-$250k disclosed | 300 (3) | +6.77% | +6.42% | +0.36 pts | +0.13 pts | 67% | 50% | +6.77% vs +6.42% |
| $250k+ disclosed | 66 (0) | +2.31% | +2.62% | -0.31 pts | -2.45 pts | 52% | 42% | +2.31% vs +2.62% |
| Filed within 15 days | 314 (3) | +6.90% | +5.83% | +1.07 pts | -0.56 pts | 69% | 47% | +6.90% vs +5.83% |
| Filed 16-30 days after trade | 380 (12) | +7.11% | +5.87% | +1.24 pts | +0.31 pts | 68% | 52% | +7.11% vs +5.87% |
| Filed 31+ days after trade | 194 (13) | +3.07% | +4.57% | -1.50 pts | -2.48 pts | 58% | 39% | +3.07% vs +4.57% |

**95% range for the average excess** (bootstrap): if the range includes 0, the scenario hasn't shown it beats SPY yet. The last two columns measure against the equal-weight S&P 500 (RSP) instead, a fairer yardstick when a few giant companies lead the market.

| Scenario | Avg excess | 95% range | Vs equal-weight (RSP) | RSP 95% range | Trades with RSP prices |
|---|---|---|---|---|---|
| Current rules (sized, rule-based holds) | +2.60 pts | +1.06 to +4.08 | +1.01 pts | -0.50 to +2.57 | 803 |
| Every Congress stock buy, 90-day hold | +1.14 pts | +0.58 to +1.73 | +0.80 pts | +0.21 to +1.34 | 3283 |
| Hold 30 days (current entry rules) | +0.18 pts | -0.52 to +0.94 | +1.87 pts | +1.13 to +2.58 | 803 |
| Hold 60 days (current entry rules) | -0.39 pts | -1.36 to +0.50 | +0.09 pts | -0.89 to +1.05 | 803 |
| Hold 90 days (current entry rules) | +0.82 pts | -0.42 to +2.00 | +0.45 pts | -0.77 to +1.64 | 803 |
| Hold 180 days (current entry rules) | +4.43 pts | +2.45 to +6.41 | +1.46 pts | -0.52 to +3.43 | 803 |
| Hold 180 days, ignore member sales | +4.43 pts | +2.43 to +6.38 | +1.48 pts | -0.48 to +3.44 | 803 |
| Leaders & committee chairs only | +7.73 pts | +0.73 to +15.08 | +3.73 pts | -3.50 to +10.83 | 21 |
| Rank-and-file members only | +0.75 pts | -0.46 to +2.00 | +0.40 pts | -0.82 to +1.63 | 782 |
| Batch-filing buys only (what the filter removes) | -0.60 pts | -3.31 to +1.97 | -1.87 pts | -4.36 to +0.56 | 84 |
| $15k-$50k disclosed | +1.31 pts | -0.31 to +3.00 | +0.84 pts | -0.75 to +2.55 | 438 |
| $50k-$250k disclosed | +0.36 pts | -1.47 to +2.19 | +0.20 pts | -1.67 to +2.16 | 299 |
| $250k+ disclosed | -0.31 pts | -4.98 to +4.69 | -1.05 pts | -5.89 to +4.15 | 66 |
| Filed within 15 days | +1.07 pts | -0.49 to +2.67 | +0.52 pts | -1.14 to +2.14 | 313 |
| Filed 16-30 days after trade | +1.24 pts | -0.59 to +3.09 | +1.03 pts | -0.67 to +2.93 | 379 |
| Filed 31+ days after trade | -1.50 pts | -4.11 to +1.25 | -1.55 pts | -4.15 to +1.29 | 193 |

## By member (current rules, 10+ trades)

| | Trades | Avg return | Avg excess | 95% range | Beat SPY |
|---|---|---|---|---|---|
| Ashley Brooke Moody | 14 | +21.66% | +8.98 pts | -4.30 to +24.00 | 57% |
| Charles Patrick Roberts | 98 | +10.63% | +1.52 pts | -1.46 to +4.83 | 42% |
| James Mountain Inhofe | 66 | +19.12% | +5.80 pts | +0.17 to +11.58 | 59% |
| John Hoeven | 110 | +26.18% | +7.39 pts | +2.67 to +12.58 | 53% |
| John Wright Hickenlooper | 26 | -9.45% | -18.67 pts | -29.03 to -8.56 | 27% |
| Kelly Loeffler | 28 | +19.92% | +2.67 pts | -3.73 to +9.06 | 54% |
| Marjorie Taylor Greene | 13 | +2.51% | -0.94 pts | -7.12 to +4.65 | 46% |
| Markwayne Mullin | 65 | +4.85% | -0.29 pts | -5.15 to +4.49 | 42% |
| Michael McCaul | 10 | +3.29% | -0.83 pts | -7.91 to +9.13 | 20% |
| Michael T. McCaul | 64 | +6.15% | -0.20 pts | -4.70 to +4.51 | 47% |
| Nancy Pelosi | 52 | +11.99% | +6.57 pts | -1.32 to +16.49 | 60% |
| Richard Blumenthal | 10 | +10.06% | +10.43 pts | -1.90 to +21.95 | 60% |
| Ronald Lee Wyden | 137 | +13.97% | +4.69 pts | +2.38 to +7.14 | 55% |
| Sheldon Whitehouse | 14 | +21.02% | +6.58 pts | -3.07 to +16.48 | 57% |
| Susan Margaret Collins | 26 | +4.43% | -0.71 pts | -6.07 to +5.06 | 50% |
| Thomas Hawley Tuberville | 15 | -1.75% | -13.32 pts | -35.55 to +12.07 | 27% |

## By year disclosed (current rules)

| | Trades | Avg return | Avg excess | 95% range | Beat SPY |
|---|---|---|---|---|---|
| 2014 | 36 | +20.09% | +6.04 pts | -0.28 to +14.00 | 53% |
| 2015 | 27 | +14.07% | +1.75 pts | -6.42 to +9.18 | 56% |
| 2016 | 34 | +19.42% | +3.10 pts | -5.49 to +12.29 | 47% |
| 2017 | 67 | +22.63% | +7.61 pts | +1.90 to +14.35 | 54% |
| 2018 | 57 | +17.70% | +3.79 pts | -0.33 to +7.95 | 54% |
| 2019 | 36 | +24.94% | +9.76 pts | +2.10 to +18.49 | 50% |
| 2020 | 226 | +14.17% | +3.63 pts | +1.68 to +5.71 | 52% |
| 2021 | 19 | +2.04% | -4.07 pts | -14.72 to +5.54 | 53% |
| 2022 | 42 | -0.29% | +0.13 pts | -4.45 to +4.83 | 52% |
| 2023 | 12 | +30.21% | +17.53 pts | -5.01 to +47.68 | 50% |
| 2024 | 39 | +6.95% | -0.64 pts | -12.22 to +12.72 | 46% |
| 2025 | 100 | +0.78% | -4.73 pts | -9.30 to -0.35 | 41% |
| 2026 | 110 | +6.73% | +1.65 pts | -1.95 to +5.60 | 47% |

## Track-record rule

Members with 10+ buys whose whole 95% range is below SPY get no size boost (never HIGH, smallest Congress size):

- John Wright Hickenlooper (`john-w-hickenlooper`): 26 buys, -18.67 pts, 95% range -29.03 to -8.56

Small samples (under ~30 trades) are noise; read them as hints, not results.
