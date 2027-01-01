# Backtest: mirroring Congress buys (rules 2027-01-21.1)

Generated 2027-01-01T22:46 UTC from 5262 Congress stock buys in the ledger (2013-04-29 to 2026-12-28); 954 tickers had price data.

Entry is the first close after the disclosure date; exit is the holding period or the member's next full, non-batch sale. Excess = return minus the same dollars in SPY over the same dates. Trades still inside their hold are marked to the latest close.

**Not included:** the AI score and committee match (they'd need the model re-run on history), real fills, costs and taxes. Leaders/chairs are today's list applied to past trades.

| Scenario | Trades (open) | Avg return | Avg SPY | Avg excess | Median excess | Win rate | Beat SPY | Sized return vs SPY |
|---|---|---|---|---|---|---|---|---|
| Current rules (sized, rule-based holds) | 698 (21) | +19.51% | +14.40% | +5.11 pts | -0.11 pts | 79% | 50% | +19.34% vs +14.18% |
| Every Congress stock buy, 90-day hold | 5014 (2166) | +3.00% | +2.38% | +0.62 pts | +0.04 pts | 50% | 50% | +3.00% vs +2.38% |
| Hold 30 days (current entry rules) | 698 (5) | +4.38% | +4.25% | +0.13 pts | -0.39 pts | 66% | 48% | +4.38% vs +4.25% |
| Hold 60 days (current entry rules) | 698 (8) | +1.46% | +1.73% | -0.27 pts | -0.69 pts | 54% | 47% | +1.46% vs +1.73% |
| Hold 90 days (current entry rules) | 698 (16) | +6.96% | +5.83% | +1.13 pts | +0.00 pts | 69% | 50% | +6.96% vs +5.83% |
| Hold 180 days (current entry rules) | 698 (21) | +19.51% | +14.40% | +5.11 pts | -0.11 pts | 79% | 50% | +19.51% vs +14.40% |
| Hold 180 days, ignore member sales | 698 (23) | +19.56% | +14.47% | +5.09 pts | -0.11 pts | 79% | 50% | +19.56% vs +14.47% |
| Leaders & committee chairs only | 22 (6) | +15.73% | +9.60% | +6.13 pts | +3.57 pts | 68% | 68% | +15.73% vs +9.60% |
| Rank-and-file members only | 676 (12) | +6.98% | +5.89% | +1.08 pts | -0.04 pts | 69% | 50% | +6.98% vs +5.89% |
| Batch-filing buys only (what the filter removes) | 95 (44) | +0.12% | +1.84% | -1.71 pts | -1.41 pts | 47% | 43% | +0.12% vs +1.84% |
| $15k-$50k disclosed | 386 (13) | +6.90% | +5.68% | +1.22 pts | -0.21 pts | 69% | 48% | +6.90% vs +5.68% |
| $50k-$250k disclosed | 271 (3) | +7.55% | +6.33% | +1.21 pts | +1.32 pts | 69% | 52% | +7.55% vs +6.33% |
| $250k+ disclosed | 41 (0) | +3.62% | +3.84% | -0.21 pts | -1.45 pts | 56% | 49% | +3.62% vs +3.84% |
| Filed within 15 days | 315 (4) | +6.89% | +5.82% | +1.07 pts | -0.54 pts | 70% | 47% | +6.89% vs +5.82% |
| Filed 16-30 days after trade | 383 (12) | +7.02% | +5.83% | +1.19 pts | +0.43 pts | 68% | 52% | +7.02% vs +5.83% |
| Filed 31+ days after trade | 197 (16) | +2.88% | +4.49% | -1.61 pts | -2.48 pts | 58% | 41% | +2.88% vs +4.49% |

**95% range for the average excess** (bootstrap): if the range includes 0, the scenario hasn't shown it beats SPY yet. The last two columns measure against the equal-weight S&P 500 (RSP) instead, a fairer yardstick when a few giant companies lead the market.

| Scenario | Avg excess | 95% range | Vs equal-weight (RSP) | RSP 95% range | Trades with RSP prices |
|---|---|---|---|---|---|
| Current rules (sized, rule-based holds) | +5.11 pts | +2.98 to +7.23 | +2.15 pts | +0.00 to +4.35 | 696 |
| Every Congress stock buy, 90-day hold | +0.62 pts | +0.25 to +1.00 | +0.50 pts | +0.11 to +0.87 | 5007 |
| Hold 30 days (current entry rules) | +0.13 pts | -0.65 to +0.89 | +1.86 pts | +1.11 to +2.62 | 696 |
| Hold 60 days (current entry rules) | -0.27 pts | -1.23 to +0.68 | +0.30 pts | -0.70 to +1.28 | 696 |
| Hold 90 days (current entry rules) | +1.13 pts | -0.07 to +2.34 | +0.82 pts | -0.40 to +2.07 | 696 |
| Hold 180 days (current entry rules) | +5.11 pts | +2.98 to +7.23 | +2.15 pts | +0.00 to +4.35 | 696 |
| Hold 180 days, ignore member sales | +5.09 pts | +2.95 to +7.21 | +2.16 pts | +0.01 to +4.40 | 696 |
| Leaders & committee chairs only | +6.13 pts | -0.92 to +13.38 | +2.91 pts | -4.01 to +10.34 | 21 |
| Rank-and-file members only | +1.08 pts | -0.08 to +2.32 | +0.79 pts | -0.42 to +2.00 | 675 |
| Batch-filing buys only (what the filter removes) | -1.71 pts | -4.11 to +0.56 | -2.08 pts | -4.37 to +0.15 | 95 |
| $15k-$50k disclosed | +1.22 pts | -0.44 to +2.85 | +0.84 pts | -0.81 to +2.43 | 385 |
| $50k-$250k disclosed | +1.21 pts | -0.66 to +3.05 | +1.03 pts | -0.83 to +2.93 | 270 |
| $250k+ disclosed | -0.21 pts | -6.17 to +6.49 | -0.77 pts | -6.93 to +6.14 | 41 |
| Filed within 15 days | +1.07 pts | -0.50 to +2.63 | +0.53 pts | -1.16 to +2.14 | 314 |
| Filed 16-30 days after trade | +1.19 pts | -0.72 to +2.94 | +1.06 pts | -0.69 to +2.83 | 382 |
| Filed 31+ days after trade | -1.61 pts | -4.19 to +1.14 | -1.50 pts | -4.09 to +1.30 | 196 |

## By member (current rules, 10+ trades)

| | Trades | Avg return | Avg excess | 95% range | Beat SPY |
|---|---|---|---|---|---|
| Charles Patrick Roberts | 88 | +20.18% | +1.87 pts | -2.95 to +7.50 | 33% |
| James Mountain Inhofe | 63 | +35.46% | +16.91 pts | +7.32 to +27.84 | 60% |
| John Hoeven | 109 | +27.50% | +8.28 pts | +3.28 to +13.25 | 54% |
| John Wright Hickenlooper | 22 | -6.98% | -17.58 pts | -31.79 to -2.77 | 36% |
| Marjorie Taylor Greene | 13 | +4.76% | -1.04 pts | -14.51 to +14.91 | 46% |
| Markwayne Mullin | 64 | +9.57% | -0.50 pts | -5.90 to +4.98 | 44% |
| Michael T. McCaul | 46 | +6.72% | +0.00 pts | -7.62 to +8.04 | 37% |
| Nancy Pelosi | 37 | +12.86% | +5.04 pts | -3.62 to +16.09 | 54% |
| Ronald Lee Wyden | 136 | +26.45% | +9.88 pts | +6.15 to +14.00 | 56% |
| Sheldon Whitehouse | 13 | +19.78% | +5.76 pts | -4.42 to +16.51 | 54% |
| Susan Margaret Collins | 20 | +22.08% | +3.70 pts | -7.48 to +15.68 | 55% |
| Thomas Hawley Tuberville | 11 | -9.28% | -24.68 pts | -47.42 to -4.95 | 27% |

## By year disclosed (current rules)

| | Trades | Avg return | Avg excess | 95% range | Beat SPY |
|---|---|---|---|---|---|
| 2014 | 35 | +30.98% | +11.58 pts | +1.89 to +22.24 | 57% |
| 2015 | 26 | +26.63% | +8.41 pts | -0.82 to +18.43 | 58% |
| 2016 | 33 | +24.21% | +4.81 pts | -3.81 to +15.19 | 45% |
| 2017 | 65 | +34.29% | +15.54 pts | +4.90 to +27.86 | 54% |
| 2018 | 49 | +25.49% | +6.09 pts | +0.53 to +12.39 | 51% |
| 2019 | 35 | +29.54% | +10.69 pts | +1.86 to +20.85 | 54% |
| 2020 | 198 | +24.18% | +6.93 pts | +3.95 to +10.10 | 50% |
| 2021 | 16 | +8.44% | +0.47 pts | -14.13 to +15.06 | 56% |
| 2022 | 24 | +9.72% | +3.92 pts | -4.21 to +12.25 | 62% |
| 2023 | 11 | +31.81% | +18.17 pts | -6.42 to +51.80 | 55% |
| 2024 | 32 | +3.41% | -5.25 pts | -16.12 to +3.77 | 56% |
| 2025 | 87 | +5.83% | -2.73 pts | -8.58 to +3.12 | 40% |
| 2026 | 87 | +4.74% | -1.90 pts | -6.24 to +2.85 | 41% |

## Track-record rule

Members with 10+ buys whose whole 95% range is below SPY get no size boost (never HIGH, smallest Congress size):

- John Wright Hickenlooper (`john-w-hickenlooper`): 22 buys, -17.58 pts, 95% range -31.79 to -2.77
- Thomas Hawley Tuberville (`tommy-tuberville`): 11 buys, -24.68 pts, 95% range -47.42 to -4.95

Small samples (under ~30 trades) are noise; read them as hints, not results.
