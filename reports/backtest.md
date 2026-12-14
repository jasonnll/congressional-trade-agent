# Backtest: mirroring Congress buys (rules 2026-12-14.1)

Generated 2026-12-14T22:23 UTC from 3470 Congress stock buys in the ledger (2013-04-29 to 2026-12-10); 762 tickers had price data.

Entry is the first close after the disclosure date; exit is the holding period or the member's next full, non-batch sale. Excess = return minus the same dollars in SPY over the same dates. Trades still inside their hold are marked to the latest close.

**Not included:** the AI score and committee match (they'd need the model re-run on history), real fills, costs and taxes. Leaders/chairs are today's list applied to past trades.

| Scenario | Trades (open) | Avg return | Avg SPY | Avg excess | Median excess | Win rate | Beat SPY | Sized return vs SPY |
|---|---|---|---|---|---|---|---|---|
| Current rules (sized, rule-based holds) | 806 (28) | +12.04% | +9.51% | +2.53 pts | -0.07 pts | 72% | 50% | +13.47% vs +10.49% |
| Every Congress stock buy, 90-day hold | 3307 (463) | +5.07% | +3.81% | +1.26 pts | +0.04 pts | 62% | 50% | +5.07% vs +3.81% |
| Hold 30 days (current entry rules) | 806 (2) | +4.41% | +4.23% | +0.18 pts | -0.26 pts | 66% | 49% | +4.41% vs +4.23% |
| Hold 60 days (current entry rules) | 806 (8) | +1.22% | +1.63% | -0.41 pts | -0.73 pts | 52% | 46% | +1.22% vs +1.63% |
| Hold 90 days (current entry rules) | 806 (23) | +6.24% | +5.45% | +0.78 pts | -0.45 pts | 67% | 48% | +6.24% vs +5.45% |
| Hold 180 days (current entry rules) | 806 (36) | +17.79% | +13.41% | +4.38 pts | -0.38 pts | 76% | 49% | +17.79% vs +13.41% |
| Hold 180 days, ignore member sales | 806 (36) | +17.84% | +13.47% | +4.37 pts | -0.30 pts | 77% | 50% | +17.84% vs +13.47% |
| Leaders & committee chairs only | 22 (5) | +16.52% | +9.47% | +7.05 pts | +4.09 pts | 68% | 64% | +16.52% vs +9.47% |
| Rank-and-file members only | 784 (19) | +6.25% | +5.52% | +0.73 pts | -0.55 pts | 67% | 48% | +6.25% vs +5.52% |
| Batch-filing buys only (what the filter removes) | 84 (33) | -0.03% | +0.80% | -0.83 pts | +0.33 pts | 48% | 52% | -0.03% vs +0.80% |
| $15k-$50k disclosed | 440 (20) | +6.49% | +5.25% | +1.24 pts | -0.41 pts | 69% | 48% | +6.49% vs +5.25% |
| $50k-$250k disclosed | 300 (3) | +6.73% | +6.38% | +0.36 pts | +0.13 pts | 67% | 50% | +6.73% vs +6.38% |
| $250k+ disclosed | 66 (0) | +2.31% | +2.62% | -0.31 pts | -2.45 pts | 52% | 42% | +2.31% vs +2.62% |
| Filed within 15 days | 314 (3) | +6.87% | +5.81% | +1.06 pts | -0.56 pts | 69% | 47% | +6.87% vs +5.81% |
| Filed 16-30 days after trade | 380 (12) | +6.95% | +5.74% | +1.20 pts | +0.31 pts | 68% | 52% | +6.95% vs +5.74% |
| Filed 31+ days after trade | 195 (14) | +2.76% | +4.26% | -1.50 pts | -2.48 pts | 55% | 41% | +2.76% vs +4.26% |

**95% range for the average excess** (bootstrap): if the range includes 0, the scenario hasn't shown it beats SPY yet. The last two columns measure against the equal-weight S&P 500 (RSP) instead, a fairer yardstick when a few giant companies lead the market.

| Scenario | Avg excess | 95% range | Vs equal-weight (RSP) | RSP 95% range | Trades with RSP prices |
|---|---|---|---|---|---|
| Current rules (sized, rule-based holds) | +2.53 pts | +0.99 to +4.00 | +0.95 pts | -0.54 to +2.55 | 804 |
| Every Congress stock buy, 90-day hold | +1.26 pts | +0.69 to +1.86 | +0.97 pts | +0.43 to +1.55 | 3300 |
| Hold 30 days (current entry rules) | +0.18 pts | -0.53 to +0.92 | +1.88 pts | +1.11 to +2.61 | 804 |
| Hold 60 days (current entry rules) | -0.41 pts | -1.38 to +0.46 | +0.07 pts | -0.88 to +1.01 | 804 |
| Hold 90 days (current entry rules) | +0.78 pts | -0.48 to +1.93 | +0.42 pts | -0.75 to +1.57 | 804 |
| Hold 180 days (current entry rules) | +4.38 pts | +2.38 to +6.28 | +1.42 pts | -0.52 to +3.38 | 804 |
| Hold 180 days, ignore member sales | +4.37 pts | +2.39 to +6.27 | +1.44 pts | -0.51 to +3.39 | 804 |
| Leaders & committee chairs only | +7.05 pts | +0.08 to +14.34 | +3.14 pts | -4.00 to +10.46 | 21 |
| Rank-and-file members only | +0.73 pts | -0.46 to +1.99 | +0.40 pts | -0.83 to +1.61 | 783 |
| Batch-filing buys only (what the filter removes) | -0.83 pts | -3.52 to +1.77 | -1.96 pts | -4.43 to +0.49 | 84 |
| $15k-$50k disclosed | +1.24 pts | -0.38 to +2.93 | +0.79 pts | -0.81 to +2.47 | 439 |
| $50k-$250k disclosed | +0.36 pts | -1.48 to +2.19 | +0.21 pts | -1.66 to +2.16 | 299 |
| $250k+ disclosed | -0.31 pts | -4.98 to +4.69 | -1.05 pts | -5.89 to +4.15 | 66 |
| Filed within 15 days | +1.06 pts | -0.50 to +2.65 | +0.51 pts | -1.15 to +2.14 | 313 |
| Filed 16-30 days after trade | +1.20 pts | -0.64 to +3.02 | +1.01 pts | -0.70 to +2.90 | 379 |
| Filed 31+ days after trade | -1.50 pts | -4.11 to +1.33 | -1.53 pts | -4.07 to +1.44 | 194 |

## By member (current rules, 10+ trades)

| | Trades | Avg return | Avg excess | 95% range | Beat SPY |
|---|---|---|---|---|---|
| Ashley Brooke Moody | 14 | +21.66% | +8.98 pts | -4.30 to +24.00 | 57% |
| Charles Patrick Roberts | 98 | +10.63% | +1.52 pts | -1.46 to +4.83 | 42% |
| James Mountain Inhofe | 66 | +19.12% | +5.94 pts | +0.36 to +11.67 | 59% |
| John Hoeven | 110 | +26.18% | +7.39 pts | +2.68 to +12.58 | 53% |
| John Wright Hickenlooper | 26 | -9.45% | -18.67 pts | -29.03 to -8.56 | 27% |
| Kelly Loeffler | 28 | +19.92% | +2.67 pts | -3.73 to +9.06 | 54% |
| Marjorie Taylor Greene | 13 | +2.51% | -0.94 pts | -7.12 to +4.65 | 46% |
| Markwayne Mullin | 65 | +4.85% | -0.29 pts | -5.15 to +4.49 | 42% |
| Michael McCaul | 10 | +3.29% | -0.83 pts | -7.91 to +9.13 | 20% |
| Michael T. McCaul | 64 | +6.15% | -0.20 pts | -4.70 to +4.51 | 47% |
| Nancy Pelosi | 52 | +11.15% | +5.97 pts | -2.17 to +16.03 | 56% |
| Richard Blumenthal | 10 | +10.06% | +10.42 pts | -1.90 to +21.95 | 60% |
| Ronald Lee Wyden | 137 | +13.97% | +4.69 pts | +2.39 to +7.14 | 55% |
| Sheldon Whitehouse | 14 | +21.19% | +7.05 pts | -2.14 to +16.71 | 57% |
| Susan Margaret Collins | 26 | +4.43% | -0.71 pts | -6.07 to +5.06 | 50% |
| Thomas Hawley Tuberville | 15 | -1.75% | -13.32 pts | -35.55 to +12.07 | 27% |

## By year disclosed (current rules)

| | Trades | Avg return | Avg excess | 95% range | Beat SPY |
|---|---|---|---|---|---|
| 2014 | 36 | +20.09% | +6.04 pts | -0.28 to +14.00 | 53% |
| 2015 | 27 | +14.07% | +1.75 pts | -6.42 to +9.18 | 56% |
| 2016 | 34 | +19.42% | +3.23 pts | -5.36 to +12.29 | 47% |
| 2017 | 67 | +22.63% | +7.68 pts | +1.97 to +14.35 | 54% |
| 2018 | 57 | +17.70% | +3.79 pts | -0.33 to +7.95 | 54% |
| 2019 | 36 | +24.95% | +9.76 pts | +2.10 to +18.49 | 50% |
| 2020 | 226 | +14.17% | +3.63 pts | +1.68 to +5.71 | 52% |
| 2021 | 19 | +2.04% | -4.07 pts | -14.72 to +5.54 | 53% |
| 2022 | 42 | -0.29% | +0.13 pts | -4.45 to +4.83 | 52% |
| 2023 | 12 | +30.21% | +17.53 pts | -5.01 to +47.68 | 50% |
| 2024 | 39 | +6.95% | -0.64 pts | -12.22 to +12.72 | 46% |
| 2025 | 100 | +0.78% | -4.73 pts | -9.30 to -0.35 | 41% |
| 2026 | 111 | +5.22% | +1.08 pts | -2.70 to +4.92 | 45% |

## Track-record rule

Members with 10+ buys whose whole 95% range is below SPY get no size boost (never HIGH, smallest Congress size):

- John Wright Hickenlooper (`john-w-hickenlooper`): 26 buys, -18.67 pts, 95% range -29.03 to -8.56

Small samples (under ~30 trades) are noise; read them as hints, not results.
