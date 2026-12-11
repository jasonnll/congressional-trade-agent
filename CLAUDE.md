# CLAUDE.md - System Development Guidelines

## Hardcoded System Safety Guardrails (Non-Modifiable)
These are enforced in code (`src/config.py`, `src/broker.py`, `src/main.py`, `src/ai_analyst.enforce_rules`). They CANNOT be overridden by LLM output or environment variables.

1. **Idempotency**: a `trade_uid` (Tracefour `filingId`) is recorded once in `processed_filings` and acted on at most once. Broker orders also carry a deterministic `client_order_id`. If a buy was already sent (a run crashed before saving the ledger), the retry gets Alpaca's duplicate-ID error and `broker._existing_buy` records the earlier order instead of skipping it; a canceled/expired/rejected earlier order is skipped, never re-sent.
2. **Position limits**:
   - Long holds by design (since 2026-11-25; never under 60 days): Congress STANDARD 90 days, Congress HIGH 180 days, INSIDER 180 days (`config.TIERS`). Open positions are extended to their sleeve's hold in `database.init_db`.
   - Size by evidence (`main.position_size`, all <= `MAX_NOTIONAL_PER_TRADE` = $250, a hard cap the broker enforces): Congress STANDARD scales with the disclosed amount (`CONGRESS_SIZE_BY_AMOUNT`: $50 for $1,001-$15,000 / $100 for $15,001+ / $175 for $50,001+ / $250 for $250,001+; a cluster buy is sized as at least $15,001; committee match is one step up); HIGH $250; insiders $100, or `INSIDER_CLUSTER_NOTIONAL` $250 when 2+ insiders bought within `INSIDER_CLUSTER_WINDOW_DAYS`; executive branch `EXECUTIVE_NOTIONAL` $50. Since 2026-12-03 every sleeve's size is then scaled by the AI score (`config.SCORE_SIZE_MULTIPLIER`): x0.5 at 6, x1 at 7, x1.5 at 8+, still capped at $250.
   - HIGH (Congress only): $50,001+ disclosed and committee match or score 9+, OR any $15,001+ buy by a current party leader or full-committee chair (`LEADERS_ARE_HIGH_CONVICTION`; list from `house_clerk.load_leaders`, refreshed daily, fallback `data/congress_leaders.json`).
   - Congress buys need $15,001+ disclosed (or $1,001+ when the owner is Self, Joint or Spouse, `CONGRESS_SMALL_OWNERS`, since 2026-12-02, the way Quiver's Congress Buys strategy keeps small buys at a small weight; dependent and "Other" trust/managed accounts still need $15,001+) and a filing lag of <= 45 days, the STOCK Act deadline (STANDARD and HIGH; until 2026-11-27 it was 15 / 30 days, and zero Congress buys had qualified in 30 days). The AI docks 1 point for a 16-30 day lag, 2 for 31-45, 4 past 45. A cluster of 3+ members buying the same ticker within 14 days lowers the minimum to $1,001 and makes the buy eligible even from non-target members.
   - Sells have no minimums: any sale of a mirrored ticker by the filer we mirrored exits the position, whatever its size or age.
   - Sleeves are separate budgets (`config.SLEEVE_CAPS`): Congress STANDARD and HIGH use `MAX_SLEEVE_EXPOSURE`; insider and executive-branch buys trade only in the INSIDER sleeve, capped at `INSIDER_SLEEVE_EXPOSURE` = $15,000 (since 2026-11-25 at $5,000, the existing insider positions moved there; $7,500 on 2026-12-04 by the weekly budget review; $15,000 on 2026-12-05 at the owner's request), so the sources never share money.
   - `MAX_SLEEVE_EXPOSURE` = $15,000.00 per Congress sleeve (STANDARD and HIGH each), measured as the sum of that sleeve's OPEN ledger positions. Raised from $2,000 on 2026-11-25 for a test, to $15,000 on 2026-12-05 at the owner's request (paper sandbox; every sleeve now starts at $15,000), and reviewed weekly; change it only in `src/config.py`.
   - DANELFIN sleeve (since 2026-12-04, `src/danelfin.py`): an outside AI picker as a benchmark. Every stock Danelfin rates AI Score 10 (`DANELFIN_MIN_AISCORE`) is bought for `DANELFIN_NOTIONAL` $200 and held `DANELFIN_HOLD_DAYS` (90, Danelfin's 3-month horizon), capped at `DANELFIN_SLEEVE_EXPOSURE` $15,000 ($5,000 until 2026-12-05). Picks are recorded as `filer_type = 'danelfin'` rows, PENDING with `signal_tier = 'DANELFIN'`; only as many are queued as the sleeve has room for, best sub-scores first.
   - REJECTED sleeve (since 2026-12-11, owner's request): every buy the AI itself scored under its pass mark (after passing every code rule before the AI) is still bought, at a flat `REJECTED_NOTIONAL` $100, capped at `REJECTED_SLEEVE_EXPOSURE` $15,000 (`main.ai_rejection`). The row keeps `should_trade = 0` (so the AI filter check and score test still count it as rejected) and gets `signal_tier = 'REJECTED'`. Exits follow the approved twin (`main.hold_days`: Congress 90 days, insiders/executive 180; filer sales; hold extension). Liquidity floor, circuit breaker, PDT, cash-only and market hours apply; the sector cap neither checks nor counts it (`config.SECTOR_CAP_EXEMPT_SLEEVES`). Refusal fallbacks (score 0), index/cash calls and AI-approved buys refused by code rules are not mirrored. `REJECTED_SLEEVE_ENABLED = False` turns it off.
   - `MARGIN_ALLOWED` = False. Buys are sized against non-marginable (cash) buying power.
3. **Market hours gating**: buys and exits are only sent when `broker.is_market_open()` is True. Otherwise they stay queued.
   - One bad stock never aborts a run: an unexpected error on a single buy or exit (e.g. an Alpaca response the library can't parse) is logged as *Buy deferred* / *Exit failed, will retry*; the signal stays PENDING (or the exit stays queued) and the run goes on and saves the ledger. `BrokerUnavailable` still stops the broker phase.
4. **PDT safeguard**: when equity < $25,000, a position opened today (ET) is never sold today.
5. **Execution mode**: paper trading by default. Live only when `ALPACA_PAPER=false`.
6. **AI cannot force trades**: the model's `should_trade` is ANDed with code rules (BUY only, not index/cash, score >= the filer type's pass mark `config.min_confidence`: Congress 6 during the score test, insiders and executive `MIN_CONFIDENCE_TO_TRADE` = 7). The pass mark is sent to the model as "Passing Score"; the scoring rubric is the same for every pass mark.
7. **No backfill**: disclosures older than `MAX_DISCLOSURE_AGE_DAYS` are logged as STALE and never traded. Approved buys expire after `PENDING_SIGNAL_TTL_DAYS`.
   - One exception, run once (`main.congress_catchup`, guarded by `meta.congress_catchup` = `CATCHUP_ID`): on 2026-12-02 STALE Congress buys disclosed within `CATCHUP_DISCLOSED_DAYS` (30) and traded within `CATCHUP_MAX_TRADE_AGE_DAYS` (60) that pass every current rule (batch, minimums, 45-day lag) were re-queued for the AI. Their age clock restarts on the catch-up date (`signal_context.catchup_on`, `main.signal_date`). `python -m src.catchup_preview` ("Congress Catch-up Preview" workflow) scores them read-only.
8. **AI cost cap**: at most `MAX_AI_EVALUATIONS_PER_RUN` evaluations per run; multi-member clusters first, then the largest disclosed amounts, then newest (`main._ai_priority`); the rest wait.
9. **Insider filters** (SEC Form 4): open-market purchases only, officers/directors only, no 10b5-1 plan trades, at least `INSIDER_MIN_PURCHASE_USD` per filing.
10. **Executive filters** (OGE 278-T): only `$1M+` buckets, and only the `MAX_EXECUTIVE_SIGNALS_PER_BATCH` largest buys per filing batch reach the AI.
11. **Exits follow the filer**: a later sale by the same Congress member or executive filer closes the mirrored position (POLITICIAN_SELL / EXECUTIVE_SELL). Insider sales do NOT (`EXIT_ON_INSIDER_SELL` = False since 2026-11-25): research finds they carry no signal, so insider positions ride to their holding period.

18. **Batch filings are not signals** (`BATCH_FILING_MIN_TRADES` = 15): when a Congress filer reports 15+ trades on one trade date (an account manager rebalancing), those buys are SKIPPED before the AI and those sales do not close positions.
19. **Partial sales keep the position** (`EXIT_ON_PARTIAL_SALE` = False): House "S (partial)" rows are trims; only full sales exit.
20. **Committee jurisdiction**: every member's committee/subcommittee assignments (`house_clerk.load_committees`, daily refresh, fallback `data/congress_committees.json`; `data/committees.json` overrides) go to the AI. A `committee_match` STANDARD buy is sized one step up and wins score ties.
22. **Track-record rule** (since 2026-12-05, `src/track_record.py`): a Congress member with `TRACK_RECORD_MIN_TRADES` (10)+ backtested buys whose whole 95% range of average excess return vs SPY is below zero (`reports/backtest.json` `by_member_slug`, refreshed by the monthly Backtest) gets no size boost: never HIGH (not even a leader), bought at the smallest Congress size before the score multiplier. Members without enough history are neutral; a missing backtest file flags no one. Insiders, executive and Danelfin are unaffected.
21. **Liquidity floor** (checked just before buying, `main.liquidity_problem`): price >= `MIN_SHARE_PRICE` ($2) and 20-day average IEX dollar volume >= `MIN_IEX_DOLLAR_VOLUME` ($25,000, about $1M/day consolidated). Missing market data never blocks a buy.
12. **Non-discretionary trades are not signals**: PTR descriptions matching `house_clerk.NON_DISCRETIONARY` (dividend reinvestment, automatic plans, mergers, spin-offs, vesting, gifts) are SKIPPED.
14. **One position per stock** (`MAX_POSITIONS_PER_TICKER`): when several filers buy the same ticker, the highest-scored signal is bought and the rest are SKIPPED.
15. **Congress-family bar** (`CONGRESS_FAMILY_MIN_AMOUNT_USD`): dependent trades of members outside `TARGET_MEMBERS` below $50,001 are SKIPPED (spouse trades are exempt since 2026-12-02 and follow the $1,001 small-buy rule) before any AI call (also applied to rows already queued).
13. **Only mirror who we follow**: House trades for every member are recorded and shown; members outside `TARGET_MEMBERS` and the watchlist are `MONITORED` unless `CONGRESS_MIRROR_ALL_MEMBERS=true` (set in the GitHub workflow since 2026-11-25).
16. **Best-rated trades get the budget**: buys execute highest AI score first (ties: HIGH tier, larger amount, newer). When a sleeve is full, a buy scored `ROTATION_MIN_SCORE`+ sells that sleeve's weakest strictly-lower-scored position (`ROTATED_OUT`), never one opened today.
17. **Duplicate cleanup**: extra open positions in the same ticker and sleeve (from before rule 14) are exited as `DUPLICATE_TICKER`, keeping the highest-scored one.

## Danelfin AI sleeve (2026-12-04 to about 2027-01-21, or longer)
- Purpose: compare an outside AI stock picker, traded pick for pick, with the Congress and insider sleeves. The owner chose Danelfin (free API) after dropping Moby (paid, app-only picks, no sell calls).
- No Claude score and no portfolio filters (`config.UNFILTERED_SLEEVES`): the sector cap, liquidity floor, circuit breaker, rotation and hold extension skip the DANELFIN sleeve, and it does not count toward the sector cap of the other sleeves. Paper mode, the per-order cap, the sleeve cap, cash-only, market hours, idempotency and PDT still apply. Tickers the broker refused (not on Alpaca, e.g. European listings) are not retried.
- Data: `GET https://apirest.danelfin.com/ranking?date=D&aiscore=10&asset=stock`, header `x-api-key` from `DANELFIN_API_KEY` (GitHub secret; free plan 500 calls/month). Fetched at most once a day once today's ranking is found (`meta.danelfin_ranking`), falling back to the newest weekday within `DANELFIN_LOOKBACK_DAYS`; `DANELFIN_MAX_CALLS_PER_DAY` caps calls (`meta.danelfin_calls`). A refused key or outage is recorded in `meta.source_health` as `danelfin`, never as "no picks". Without the key the sleeve stays idle.

## Rules version and freeze
- `config.RULES_VERSION` is stamped on every AI decision (`processed_filings.rules_version`) and every position (`active_positions.rules_version`). Bump it whenever a trading rule changes.
- Rules are frozen for 6-8 weeks from 2026-11-25 so results can be measured; the Friday budget review is the only planned change. Exceptions at the owner's request: 2026-11-27 (`2026-11-27.1`) widened the Congress filing lag to 45 days; 2026-12-02 (`2026-12-02.1`) admitted $1,001-$15,000 buys by members and spouses at $50 and ran the one-time Congress catch-up, because no Congress buy had traded yet; 2026-12-03 (`2026-12-03.1`) started the score test below; 2026-12-04 (`2026-12-04.1`) added the DANELFIN sleeve (no other sleeve's rules changed); 2026-12-05 (`2026-12-05.1`) added the track-record rule (rule 22); 2026-12-05 (`2026-12-05.2`) let corporate insider buys pass at AI score 6 (half size), so the score sizes insider buys rather than blocking them; rolled back the same day (`2026-12-05.3`) after the insider backtest showed the bot's insider rules lagged SPY over 2024-2026; 2026-12-11 (`2026-12-11.1`) added the REJECTED sleeve (AI-rejected buys, $100 each, $15,000 cap) because rejected signals were beating approved ones in the AI filter check (no other sleeve's rules changed).

## Score test (2026-12-03 to about 2027-01-21)
- Purpose: compare AI scores 6 vs 7 vs 8+ on real paper trades, and get Congress trades flowing.
- Congress buys pass at score 6 (`MIN_CONFIDENCE_BY_FILER`); insiders and executive still need 7 (insiders passed at 6 briefly on 2026-12-05, rolled back). Size scales with score in every sleeve (x0.5 / x1 / x1.5). The scoring rubric did not change.
- REJECTED-sleeve positions are left out of the score test's position table (they are not an approved score band); their decisions still count in the every-decision table.
- `python -m src.score_test` writes `reports/score_test.md` (also rebuilt at the end of every pipeline run): positions opened under the test rules and every AI decision (approved or rejected) by filer group and score band, against same-dollar SPY. Groups under 20 results are marked too few.
- To end the test: set `MIN_CONFIDENCE_BY_FILER["congress"]` and/or `SCORE_SIZE_MULTIPLIER` back, bump `RULES_VERSION`.

## Portfolio risk limits
- **Sector cap** (`SECTOR_MAX_SHARE` = 25% of the summed sleeve caps, across all sleeves): `main.sector_problem` defers a buy (stays PENDING) that would push a sector past the cap. Sectors come from SEC SIC codes (`src/sectors.py`, cached per ticker in `meta`); unknown sector never blocks.
- **Circuit breaker**: `performance.update_risk_state` pauses new buys when the whole portfolio trails same-dollar SPY by `BREAKER_PAUSE_EXCESS_PCT` (-15 pts) with at least `BREAKER_MIN_INVESTED` deployed, and resumes at `BREAKER_RESUME_EXCESS_PCT` (-10). Exits keep running.
- **Smarter time stops**: at its hold, a position is extended by `TIME_STOP_EXTENSION_DAYS` (up to `MAX_HOLD_DAYS` = 365) when a newer buy of the same stock by any Congress member or insider was disclosed within `TIME_STOP_SUPPORT_WINDOW_DAYS`; otherwise it sells.

## Members and the Senate
- Every current senator is polled from Tracefour (`ingestion.poll_senate`): all of them each run with `TRACEFOUR_API_KEY`, otherwise `SENATE_POLL_PER_RUN_ANONYMOUS` per run in rotation. Senators who left within `OUTGOING_MEMBER_MONITOR_DAYS` (90) stay on the roster (`meta.senate_roster`).
- House members come from every PTR in the Clerk index; `house_clerk.remember_members` keeps departed members in `meta.member_history` for 90 days so their later filings keep the same slug.
- Member lists, leaders and committee assignments refresh daily from unitedstates/congress-legislators and Tracefour, so the January 2027 changeover needs no code change.

## Backtest
- `python -m src.backtest` (or the "Backtest" GitHub workflow) replays every Congress buy in the ledger through the deterministic rules and writes `reports/backtest.md` / `.json`. It cannot replay the AI score or committee match. Since 2026-12-05 it also reports excess over the equal-weight S&P 500 (`RSP`) next to SPY.
- `python -m src.insider_backtest` ("Insider Backtest" workflow) replays SEC Form 4 insider purchases (quarterly SEC data sets, `INSIDER_BACKTEST_QUARTERS`, default 12) through the insider rules and tests patterns (clusters, CEO/CFO, size, prior drop, holding increase, $1M+); writes `reports/insider_backtest.md` / `.json` with SPY, RSP and IWM comparisons. No AI score; delisted stocks drop out. Read-only.

## Cost controls (2026-11-25)
- Runs: four a day on market days (8:17, 9:35, 14:17, 17:17 ET), started by Zapier; there is no GitHub cron. The 9:35 run (since 2026-12-07, was 10:17) is the first that can trade: five minutes after the open, so the opening auction has printed and spreads have narrowed.
- Two-step rating (`config.SCREEN_MODEL`, default `claude-haiku-5-5`): every signal is screened by the cheaper model; only those it scores at least the filer type's pass mark minus `SCREEN_MARGIN` (1) get a final score from `ANTHROPIC_MODEL`. If the screen model fails, the main model scores directly. `ANTHROPIC_SCREEN_MODEL=""` turns the screen off.
- Scanned (image-only) House PTRs are read by Claude (`src/pdf_reader.py`, `PDF_READER_MODEL`) once each when they arrive: at most `MAX_PDF_TRANSCRIPTIONS_PER_RUN` per run and `MAX_PDF_TRANSCRIPTION_ATTEMPTS` tries per document. Rows marked unreadable, without a printed ticker, or not common stock are dropped. Status becomes `AI_READ` (still listed for review); a manual transcription in `data/manual_filings/` always overrides it.

## Data accuracy rules
- **Ledger vs broker check** (since 2026-12-05, `main.check_ledger_vs_broker`): at the start of every broker phase, before any order, the ledger's open share counts per ticker are compared with Alpaca's positions. Wrong counts, positions only one side has, and leftover shares are logged as **LEDGER MISMATCH** and recorded as `broker_reconcile` in `meta.source_health` (so the journal shows SOURCE FAILED and the dashboard a red banner). Tickers with an entry or exit order not yet final are skipped. Read-only.
- **Ticker renames** (since 2026-12-10, `main.apply_ticker_renames`, runs just before the ledger check): an open, settled ledger ticker Alpaca no longer holds is looked up in Alpaca's name-change corporate actions (`broker.get_name_changes`, last `TICKER_RENAME_LOOKBACK_DAYS` = 120). If the new symbol is held at Alpaca with the same share count and the ledger has no open position in it, the open rows move to the new symbol (**TICKER RENAMED** in the journal); otherwise it is logged as *Possible ticker rename ... left for review* and the ledger check still flags it. A failed lookup never blocks the run. First case: LAB -> TRLN on 2026-12-09. Data accuracy only; `RULES_VERSION` unchanged.
- A source that cannot be read must never look like "no new trades". Every fetch failure goes into `ingestion.failures`; `poll_all_sources` records per-source health in `meta.source_health`, the journal logs it, and the dashboard shows a red banner.
- Congressional trades are deduplicated across sources and amendments by `database.dedupe_key` (member last name, ticker, trade date, action, amount).
- Parser changes must keep `tests/test_house_clerk.py` passing against the real PDFs in `tests/fixtures/`.

## Data sources
- `congress` House: **House Clerk (primary source)**: `{year}FD.zip` index + one PTR PDF per filing (`src/house_clerk.py`), every member, cached per DocID in `source_documents`. Scanned paper filings are `NO_TEXT` and listed for manual review.
- `congress` Senate: Tracefour `/v1/congress/{slug}` for every current senator (see Members and the Senate). Senate eFD (the primary source) requires accepting its usage terms and is not used.
- Member names/party: `unitedstates/congress-legislators` (cached daily in `meta.legislators`).
- The sources below are Tracefour (CC BY 4.0; anonymous tier 60 requests/hour, `TRACEFOUR_API_KEY` raises it).
- `insider`: `/v1/filings?direction=P` (market-wide Form 4 open-market rows, grouped per filing) plus `/v1/clusters` as AI context; `direction=S` is fetched only for tickers we mirror from an insider.
- `executive`: every `/v1/trackers` entry with `archetype == "oge_278t"` (currently the President's trustee-managed accounts).
- `member_slug`/`member_name` identify the filer for all sources; `filer_type` says which. Ledger columns added later are migrated in `database.init_db`.

## Watchlist subset (`src/watchlist.py`, `data/watchlist.json`)
- Named people (Trump family, Lutnick family by default) are followed through their SEC Form 4s via `/v1/insiders/{slug}`; `query` entries resolve automatically once that person files. Their trades carry `watchlist_group`, skip the officer/director requirement and use `WATCHLIST_MIN_PURCHASE_USD`.
- Congress family = PTR rows whose `owner` is in `CONGRESS_FAMILY_OWNERS`. TARGET_MEMBERS are polled fully every run; every other member is swept at most every `CONGRESS_FULL_POLL_HOURS` (last sweep in `meta.congress_full_poll_at`), keeping only family trades and sales that exit a mirrored position.
- Only public disclosures exist for these people. Anyone without a filing obligation (adult children of members, private individuals) cannot be monitored; the dashboard shows them as "no SEC filings".

## Coding Standards & Conventions
- Python 3.11 in CI; code stays compatible with 3.9 (`from __future__ import annotations`) for local runs.
- Full type annotations; Pydantic v2 models for LLM output.
- Network calls use exponential backoff. HTTP 429 and 404 log a warning and fail gracefully without crashing the pipeline.
- Logging format: `%(asctime)s - %(name)s - %(levelname)s - %(message)s`.
- Claude model: `claude-sonnet-5-5` (override with `ANTHROPIC_MODEL`), structured output via `client.beta.messages.parse(output_format=TradeEvaluation)` with server-side refusal fallbacks.
- Tracefour data is CC BY 4.0: anything that displays it must link to tracefour.com or the record's source link.

## Performance tracking (`src/performance.py`)
- Runs at the end of every pipeline run that scores or trades (never blocks trading if it fails). Needs Alpaca keys; market data is the free IEX feed, split/dividend-adjusted daily closes.
- Fills (price and share count) are recorded only once Alpaca reports the order done (`broker.FINAL_FILL_STATUSES`); until then the order is re-read each run (`fill_final` / `exit_fill_final`). Before 2026-12-04 a mid-fill read could store a partial share count; existing rows are re-read once and logged as *Fill corrected*.
- Position returns use the broker's average fill price (entry and exit), never disclosure prices. Positions closed outside the bot (`MANUAL_CLOSE`) are priced from the daily close and flagged `exit_price_estimated`.
- Benchmark = the same dollars in SPY over the same dates (entry fill day -> exit day or today). Win rate counts closed positions only.
- `performance_snapshots` is rebuilt from daily closes every run, so missed runs don't distort the history.
- `signal_outcomes` scores every AI decision (approved and rejected) from the close on/after the decision date to up to `TIME_STOP_DAYS` later, to show whether the AI filter adds value.

## Dashboard portfolio view (`src/portfolio.py`)
- `/api/portfolio` (and `api/portfolio.json` on the static site): per-sleeve holdings with shares, average fill, latest close, cost, market value, unrealized and realized gain/loss (from actual fills), budget used vs cap; plus queued buys (PENDING, with expiry and planned size when the trading libraries are installed) and queued sells (`pending_exit_reason`). Read-only; changes no trading rule.

## Dashboard market overview (`src/market.py`, since 2026-12-09)
- A Markets strip at the top of the dashboard shows the latest regular session (9:30-16:00 ET) for the S&P 500, Dow, Nasdaq-100 and Russell 2000 through their ETFs (SPY, DIA, QQQ, IWM; 5-minute Alpaca IEX bars, change vs the previous session's last bar) and the VIX from Cboe's delayed JSON (`cdn.cboe.com`, ~15 min late). The Alpaca plan has no index data (index endpoint answers 403), hence the ETFs.
- **Live ticker tape** (since 2026-12-10): above the Markets strip, a TradingView ticker-tape embed (`embed-widget-ticker-tape.js`, loaded in the viewer's browser; no bot run, key or AI call) streams the S&P 500, Nasdaq-100 and Dow through FOREX.com index CFDs (`FOREXCOM:SPXUSD`, `FOREXCOM:NSXUSD`, `FOREXCOM:DJI`). TradingView widgets show exchange-listed stocks and indexes delayed; CFDs stream live, hence those symbols. Keep the "TradingView" attribution link. If the script can't load, the card hides itself. Display only.
- `market.update` runs at the end of every scoring/trading run (never blocks trading) and stores meta `market_overview`; the static site exports it as `api/market.json`, and the local dashboard with keys refreshes it live every 2 minutes (`/api/market`). A failed source is listed in `errors` and shown as unavailable. Display only: no trading rule reads it, so `RULES_VERSION` is unchanged.

## Commands
- Tests: `.venv/bin/python -m pytest -q`
- Pipeline: `python -m src.main` (`--no-trade`, `--ingest-only`)
- Dashboard: `python -m src.dashboard` then open http://127.0.0.1:8765
