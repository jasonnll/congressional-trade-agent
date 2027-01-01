"""
src/main.py
Pipeline: ingest -> AI evaluation -> exits (politician sell, time stop) -> buys -> journal.

Usage:
  python -m src.main               full run (paper trading unless ALPACA_PAPER=false)
  python -m src.main --no-trade    ingest + AI scoring only, no broker calls
  python -m src.main --ingest-only ingest only, no AI calls and no broker calls
"""

from __future__ import annotations

import argparse
import json
import logging
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    from backports.zoneinfo import ZoneInfo  # type: ignore

from src import broker, config, danelfin, database as db, desk_store, govdata, lobbying_sleeve, market, performance, score_test, track_record
from src.ai_analyst import USAGE as ai_usage
from src.ai_analyst import AnalystAuthError, AnalystUnavailable, evaluate_filing_signal, usage_line
from src.house_clerk import NON_DISCRETIONARY, load_committees, load_leaders
from src.ingestion import load_committee_overrides, poll_all_sources

logger = logging.getLogger("MAIN")
ET = ZoneInfo("America/New_York")


def _parse_ts(ts: str) -> datetime:
    """SQLite CURRENT_TIMESTAMP is UTC without an offset."""
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00").replace(" ", "T"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _age_days(iso_date: str, today: date) -> int:
    return (today - date.fromisoformat(iso_date)).days


def signal_date(row: Dict[str, Any]) -> str:
    """The date a signal's age is counted from: the disclosure date, or the catch-up date for re-queued rows."""
    return _ctx(row).get("catchup_on") or row["disclosure_date"]


# --- Stage 1: ingestion ---------------------------------------------------------------

def executive_shortlist(filings: List[Dict[str, Any]], today: date) -> set:
    """OGE batches carry hundreds of trades; only the largest few per batch are worth an AI call."""
    batches: Dict[tuple, List[Dict[str, Any]]] = {}
    for f in filings:
        if (f.get("filer_type") == "executive" and f["action"] == "BUY"
                and (f.get("amount_min") or 0) >= config.EXECUTIVE_MIN_VALUE_LOW_USD
                and _age_days(f["disclosure_date"], today) <= config.MAX_DISCLOSURE_AGE_DAYS):
            batches.setdefault((f["member_slug"], f["disclosure_date"]), []).append(f)
    allowed = set()
    for items in batches.values():
        items.sort(key=lambda f: (-(f.get("amount_min") or 0), f["trade_uid"]))
        allowed.update(f["trade_uid"] for f in items[: config.MAX_EXECUTIVE_SIGNALS_PER_BATCH])
    return allowed


def classify(f: Dict[str, Any], today: date, exec_allowed: set, check_age: bool = True) -> tuple:
    age = _age_days(f["disclosure_date"], today)
    ctx = _ctx(f)
    filer_type = f.get("filer_type") or "congress"
    if check_age and age > config.MAX_DISCLOSURE_AGE_DAYS:
        return "STALE", f"disclosed {age}d ago (> {config.MAX_DISCLOSURE_AGE_DAYS}d)"
    if f["action"] == "SELL":
        return "SELL_SIGNAL", ""
    if f.get("asset_type") and f["asset_type"] not in config.ALLOWED_ASSET_TYPES:
        return "SKIPPED", f"asset type {f['asset_type']} not mirrored"
    if f["ticker"] in config.INDEX_ETFS_AND_CASH:
        return "SKIPPED", "index ETF / cash equivalent"
    if len(f["ticker"]) == 5 and f["ticker"].endswith("X"):
        return "SKIPPED", "mutual fund (not mirrored)"
    description = ctx.get("description") or ""
    if description and NON_DISCRETIONARY.search(description):
        return "SKIPPED", f"non-discretionary: {description[:80]}"
    if filer_type == "congress":
        ctx = dict(ctx, congress_cluster=congress_cluster(f))
        f["signal_context"] = ctx  # recorded with the filing; the AI and dashboard read it
        gate = congress_buy_gate(f, ctx)
        if gate:
            return gate
        if _amount_low(f) < config.CONGRESS_MIN_AMOUNT_USD and not _is_cluster(ctx):
            f["signal_context"] = dict(ctx, small_buy=True)  # a member's or spouse's small buy: smallest size
    if filer_type == "insider":
        watched = bool(f.get("watchlist_group"))
        minimum = config.WATCHLIST_MIN_PURCHASE_USD if watched else config.INSIDER_MIN_PURCHASE_USD
        if config.INSIDER_EXCLUDE_10B5_1 and ctx.get("is_10b5_1"):
            return "SKIPPED", "pre-scheduled 10b5-1 plan purchase"
        if (config.INSIDER_REQUIRE_OFFICER_OR_DIRECTOR and not watched
                and not (ctx.get("is_officer") or ctx.get("is_director"))):
            return "SKIPPED", "filer is not an officer or director"
        if (f.get("amount_min") or 0) < minimum:
            return "SKIPPED", f"below ${minimum:,.0f} {'watchlist' if watched else 'insider'} minimum"
    if filer_type == "executive":
        if (f.get("amount_min") or 0) < config.EXECUTIVE_MIN_VALUE_LOW_USD:
            return "SKIPPED", f"below ${config.EXECUTIVE_MIN_VALUE_LOW_USD:,.0f} executive minimum"
        if f["trade_uid"] not in exec_allowed:
            return "SKIPPED", f"outside the {config.MAX_EXECUTIVE_SIGNALS_PER_BATCH} largest trades in this batch"
    return "AWAITING_AI", ""


EXIT_REASONS = {"congress": "POLITICIAN_SELL", "insider": "INSIDER_SELL", "executive": "EXECUTIVE_SELL"}


def _amount_low(f: Dict[str, Any]) -> float:
    if f.get("amount_min") is not None:
        return float(f["amount_min"])
    m = re.search(r"\$([\d,]+)", str(f.get("amount_range") or ""))
    return float(m.group(1).replace(",", "")) if m else 0.0


def _ctx(f: Dict[str, Any]) -> Dict[str, Any]:
    ctx = f.get("signal_context")
    if isinstance(ctx, str):
        try:
            ctx = json.loads(ctx)
        except ValueError:
            ctx = None
    return ctx if isinstance(ctx, dict) else {}


def _lag_days(f: Dict[str, Any]) -> int:
    """Filing lag: disclosure date minus trade date."""
    return (date.fromisoformat(f["disclosure_date"]) - date.fromisoformat(f["transaction_date"])).days


def _is_cluster(ctx: Dict[str, Any]) -> bool:
    return (ctx.get("congress_cluster") or {}).get("members", 0) >= config.CLUSTER_MIN_MEMBERS


def congress_cluster(f: Dict[str, Any]) -> Dict[str, Any]:
    """Members of Congress (this one included) who bought the same ticker within CLUSTER_WINDOW_DAYS."""
    buyers = {b["member_slug"]: b for b in db.congress_buyers(f["ticker"], f["transaction_date"],
                                                              config.CLUSTER_WINDOW_DAYS)}
    buyers.setdefault(f["member_slug"], {"member_slug": f["member_slug"], "member_name": f.get("member_name"),
                                         "party": f.get("party")})
    parties = {b.get("party") for b in buyers.values() if b.get("party")}
    return {"members": len(buyers), "bipartisan": {"D", "R"} <= parties,
            "names": sorted(str(b.get("member_name") or b["member_slug"]) for b in buyers.values())[:8]}


def family_bar_note(f: Dict[str, Any]) -> Optional[str]:
    """Why a Congress-family signal from a non-target member is too small to score, or None."""
    if (f.get("watchlist_group") == "Congress family" and f.get("member_slug") not in config.TARGET_MEMBERS
            and f.get("owner") not in config.CONGRESS_SMALL_OWNERS  # spouses follow the small-buy rule (2026-12-02)
            and _amount_low(f) < config.CONGRESS_FAMILY_MIN_AMOUNT_USD and not _is_cluster(_ctx(f))):
        return f"below ${config.CONGRESS_FAMILY_MIN_AMOUNT_USD:,.0f} Congress-family minimum"
    return None


def congress_buy_gate(f: Dict[str, Any], ctx: Dict[str, Any]) -> Optional[tuple]:
    """Entry minimums for a Congress buy, checked before any AI call. None means: send it to the AI.

    A cluster (CLUSTER_MIN_MEMBERS+ members buying the same ticker within CLUSTER_WINDOW_DAYS) lowers the dollar
    minimum to CLUSTER_MIN_AMOUNT_USD and makes the buy eligible even from a member we don't otherwise mirror.
    Sells never pass through here: any sale of a mirrored ticker exits regardless of size or age.
    """
    std, high = config.TIERS["STANDARD"], config.TIERS["HIGH"]
    cluster = _is_cluster(ctx)
    lag, amount = _lag_days(f), _amount_low(f)
    if lag > high["max_lag_days"]:
        return "SKIPPED", f"filing lag {lag}d exceeds the {high['max_lag_days']}-day limit"
    if not cluster:
        note = family_bar_note(f)
        if note:
            return "SKIPPED", note
        if (not config.CONGRESS_MIRROR_ALL_MEMBERS and not f.get("watchlist_group")
                and f["member_slug"] not in config.TARGET_MEMBERS):
            return "MONITORED", "not a mirrored member (add to TARGET_MEMBERS or set CONGRESS_MIRROR_ALL_MEMBERS)"
    if cluster:
        minimum = config.CLUSTER_MIN_AMOUNT_USD
    elif f.get("owner") in config.CONGRESS_SMALL_OWNERS:
        minimum = config.CONGRESS_SMALL_MIN_AMOUNT_USD
    else:
        minimum = config.CONGRESS_MIN_AMOUNT_USD
    if amount < minimum:
        return "SKIPPED", f"below ${minimum:,.0f} Congress minimum"
    if lag > std["max_lag_days"] and amount < config.HIGH_CONVICTION_MIN_AMOUNT_USD and not is_leader(f):
        return "SKIPPED", (f"filing lag {lag}d: past {std['max_lag_days']} days only "
                           f"${config.HIGH_CONVICTION_MIN_AMOUNT_USD:,.0f}+ high-conviction buys qualify")
    return None


def is_leader(f: Dict[str, Any]) -> bool:
    """A current party leader or full-committee chair (config.LEADERS_ARE_HIGH_CONVICTION)."""
    return (config.LEADERS_ARE_HIGH_CONVICTION and (f.get("filer_type") or "congress") == "congress"
            and f.get("member_slug") in load_leaders())


def assign_tier(row: Dict[str, Any], committee_match: bool, score: int) -> tuple:
    """(tier, reason) for an AI-approved buy; tier None means it doesn't qualify for any tier."""
    if (row.get("filer_type") or "congress") != "congress":
        return "INSIDER", ""  # insiders and executive branch have their own sleeve and budget
    lag, amount = _lag_days(row), _amount_low(row)
    laggard = track_record.lagging_spy(row.get("member_slug"))
    if laggard:  # clearly behind SPY in the backtest: never HIGH, smallest size (position_size)
        if lag <= config.TIERS["STANDARD"]["max_lag_days"]:
            return "STANDARD", track_record.describe(laggard)
        return None, f"filing lag {lag}d; {track_record.describe(laggard)}"
    high = config.TIERS["HIGH"]
    if is_leader(row) and lag <= high["max_lag_days"] and amount >= config.CONGRESS_MIN_AMOUNT_USD:
        return "HIGH", ""
    if (amount >= config.HIGH_CONVICTION_MIN_AMOUNT_USD and lag <= high["max_lag_days"]
            and (committee_match or score >= config.HIGH_CONVICTION_MIN_SCORE)):
        return "HIGH", ""
    if lag <= config.TIERS["STANDARD"]["max_lag_days"]:
        return "STANDARD", ""
    return None, (f"filing lag {lag}d needs a high-conviction signal "
                  f"(${config.HIGH_CONVICTION_MIN_AMOUNT_USD:,.0f}+ with committee match or score "
                  f"{config.HIGH_CONVICTION_MIN_SCORE}+)")


def batch_sizes(filings: List[Dict[str, Any]]) -> Dict[tuple, int]:
    """Trades per (Congress filer, trade date): already-recorded rows plus new ones in this run."""
    keys = {(f["member_slug"], f["transaction_date"]) for f in filings
            if (f.get("filer_type") or "congress") == "congress" and f.get("transaction_date")}
    sizes: Dict[tuple, int] = {}
    for slug, day in keys:
        rows = db._rows("SELECT COUNT(*) AS n FROM processed_filings WHERE filer_type = 'congress' "
                        "AND member_slug = ? AND transaction_date = ?", (slug, day))
        sizes[(slug, day)] = rows[0]["n"] if rows else 0
    for f in filings:
        key = (f["member_slug"], f.get("transaction_date"))
        if key in sizes and not db.is_filing_processed(f["trade_uid"]):
            sizes[key] += 1
    return sizes


def _is_batch(f: Dict[str, Any], sizes: Dict[tuple, int]) -> bool:
    return sizes.get((f["member_slug"], f.get("transaction_date")), 0) >= config.BATCH_FILING_MIN_TRADES


def _is_partial_sale(f: Dict[str, Any]) -> bool:
    return "partial" in str(_ctx(f).get("tx_code") or "").lower()


def ingest(filings: List[Dict[str, Any]], today: date, log: List[str]) -> Dict[str, int]:
    counts = {"new": 0, "stale": 0, "sells": 0, "skipped": 0, "to_ai": 0, "monitored": 0, "duplicates": 0}
    exec_allowed = executive_shortlist(filings, today)
    sizes = batch_sizes(filings)
    for f in filings:
        if _is_batch(f, sizes):
            f["signal_context"] = dict(_ctx(f), batch_trades=sizes[(f["member_slug"], f["transaction_date"])])
        if db.is_filing_processed(f["trade_uid"]):
            if f.get("watchlist_group"):
                db.tag_watchlist(f["trade_uid"], f["watchlist_group"])
            if str(f["trade_uid"]).startswith("house|"):
                db.refresh_display_fields(f)
            continue
        if db.dedupe_exists(db.dedupe_key(f)):
            counts["duplicates"] += 1  # already recorded from another source or an earlier (amended) PTR
            continue
        status, note = classify(f, today, exec_allowed)
        if status == "AWAITING_AI" and _is_batch(f, sizes):
            status, note = "SKIPPED", (f"batch filing: {sizes[(f['member_slug'], f['transaction_date'])]} trades on "
                                       f"{f['transaction_date']} (account rebalance, not a conviction buy)")
        if not db.record_filing(f, status, note):
            continue
        counts["new"] += 1
        counts[{"STALE": "stale", "SELL_SIGNAL": "sells", "SKIPPED": "skipped", "AWAITING_AI": "to_ai",
                "MONITORED": "monitored"}[status]] += 1

        # Sells are honored regardless of age: if we still mirror this filer's position, flag it for exit.
        if f["action"] == "SELL":
            if (f.get("filer_type") == "insider" and not config.EXIT_ON_INSIDER_SELL
                    and db.get_open_positions_by_member(f["member_slug"], f["ticker"])):
                log.append(f"- *Insider sale noted, position kept*: {f['ticker']} ({f['member_name']}); "
                           f"insider sales carry no signal, the position rides to its holding period")
                continue
            congress_sale = (f.get("filer_type") or "congress") == "congress"
            held = db.get_open_positions_by_member(f["member_slug"], f["ticker"])
            if congress_sale and held and _is_batch(f, sizes):
                log.append(f"- *Batch sale noted, position kept*: {f['ticker']} ({f['member_name']}); "
                           f"{sizes[(f['member_slug'], f['transaction_date'])]} trades that day = account rebalance")
                continue
            if congress_sale and held and _is_partial_sale(f) and not config.EXIT_ON_PARTIAL_SALE:
                log.append(f"- *Partial sale noted, position kept*: {f['ticker']} ({f['member_name']}); "
                           f"a trim, not an exit")
                continue
            reason = EXIT_REASONS.get(f.get("filer_type") or "congress", "POLITICIAN_SELL")
            for pos in db.get_open_positions_by_member(f["member_slug"], f["ticker"]):
                db.request_exit(pos["id"], reason)
                log.append(f"- **EXIT QUEUED ({reason})**: {f['ticker']} ({f['member_name']})")
    return counts


def catchup_candidates(today: date) -> List[Dict[str, Any]]:
    """STALE Congress buys disclosed within CATCHUP_DISCLOSED_DAYS and traded within CATCHUP_MAX_TRADE_AGE_DAYS."""
    return db._rows(
        "SELECT * FROM processed_filings WHERE COALESCE(filer_type, 'congress') = 'congress' AND action = 'BUY' "
        "AND execution_status = 'STALE' AND disclosure_date >= ? AND transaction_date >= ? "
        "ORDER BY disclosure_date, trade_uid",
        ((today - timedelta(days=config.CATCHUP_DISCLOSED_DAYS)).isoformat(),
         (today - timedelta(days=config.CATCHUP_MAX_TRADE_AGE_DAYS)).isoformat()))


def catchup_eligible(today: date) -> List[Dict[str, Any]]:
    """Catch-up candidates that pass today's rules (except disclosure age); read-only. Rows carry signal_context."""
    rows = catchup_candidates(today)
    sizes = batch_sizes(rows)
    eligible = []
    for row in rows:
        row = dict(row, signal_context=_ctx(row))
        status, _ = classify(row, today, set(), check_age=False)
        if status == "AWAITING_AI" and not _is_batch(row, sizes):
            eligible.append(row)
    return eligible


def congress_catchup(today: date, log: List[str]) -> int:
    """One time (meta.congress_catchup): re-queue recent STALE Congress buys that pass today's rules for the AI."""
    if db.get_meta("congress_catchup") == config.CATCHUP_ID:
        return 0
    queued = 0
    for row in catchup_eligible(today):
        db.update_signal_context(row["trade_uid"], dict(row["signal_context"], catchup_on=today.isoformat()))
        db.set_execution_status(row["trade_uid"], "AWAITING_AI", f"catch-up {config.CATCHUP_ID}: re-checked under "
                                                                 f"rules {config.RULES_VERSION}")
        queued += 1
    db.set_meta("congress_catchup", config.CATCHUP_ID)
    log.append(f"- **Congress catch-up**: {queued} recent buy(s) disclosed within {config.CATCHUP_DISCLOSED_DAYS} days "
               f"(traded within {config.CATCHUP_MAX_TRADE_AGE_DAYS}) re-queued for the AI")
    return queued


# --- Stage 2: AI evaluation ------------------------------------------------------------

def ai_rejection(row: Dict[str, Any], ev: Any) -> bool:
    """True when the AI itself said no to a real buy, so the REJECTED sleeve mirrors it (2026-12-11).

    Only real scores count: a refusal fallback (score 0), an index/cash call or a non-BUY is not a rejection to mirror,
    and a buy the AI approved but a code rule refused (no tier) is not an AI rejection.
    """
    return (config.REJECTED_SLEEVE_ENABLED and not ev.should_trade and not ev.is_index_or_cash
            and row.get("action") == "BUY" and (row.get("filer_type") or "congress") in EXIT_REASONS
            and row["ticker"].upper() not in config.INDEX_ETFS_AND_CASH and (ev.confidence_score or 0) >= 1)


def hold_days(row: Dict[str, Any], tier: str) -> int:
    """Holding period of a new position. A REJECTED-sleeve buy gets the hold its approved twin would have."""
    if tier == "REJECTED":
        filer = row.get("filer_type") or "congress"
        return config.TIERS["STANDARD" if filer == "congress" else "INSIDER"]["time_stop_days"]
    return config.TIERS[tier]["time_stop_days"]


def _ai_priority(row: Dict[str, Any]) -> tuple:
    """Sort key for the AI queue: the evaluation cap should spend its calls on the strongest-looking signals."""
    return (0 if _is_cluster(_ctx(row)) else 1, -_amount_low(row))

def evaluate_pending(today: date, log: List[str], client: Optional[Any] = None,
                     health: Optional[Dict[str, Dict[str, Any]]] = None) -> int:
    health = health if health is not None else {}
    committees = {**load_committees(), **load_committee_overrides()}  # data/committees.json can override
    evaluated = 0
    queue = []
    for row in db.get_filings_by_status("AWAITING_AI", "AI_RETRY"):
        if _age_days(signal_date(row), today) > config.MAX_DISCLOSURE_AGE_DAYS:
            db.set_execution_status(row["trade_uid"], "STALE", "went stale before AI evaluation succeeded")
        elif family_bar_note(row):  # rows queued before the rule existed
            db.set_execution_status(row["trade_uid"], "SKIPPED", family_bar_note(row))
        else:
            queue.append(row)
    queue.sort(key=lambda r: (r["disclosure_date"], r["trade_uid"]), reverse=True)  # newest first...
    queue.sort(key=_ai_priority)  # ...within multi-member clusters first, then the largest disclosed amounts
    if len(queue) > config.MAX_AI_EVALUATIONS_PER_RUN:
        log.append(f"- AI cost cap: {len(queue) - config.MAX_AI_EVALUATIONS_PER_RUN} signal(s) wait for the next run")
    for row in queue[: config.MAX_AI_EVALUATIONS_PER_RUN]:
        is_congress = (row.get("filer_type") or "congress") == "congress"
        filing = dict(row, committees=committees.get(row["member_slug"], []) if is_congress else [])
        if (row.get("filer_type") or "congress") in ("congress", "insider"):
            try:
                dc = govdata.convergence(filing, today)  # advisory context for the AI; None = nothing found or read
            except Exception as e:  # advisory data must never block scoring
                govdata.failures.append(f"{row['ticker']}: {type(e).__name__}: {e}"[:150])
                dc = None
            if dc:
                filing["signal_context"] = dict(_ctx(row), dc_convergence=dc)
                db.update_signal_context(row["trade_uid"], filing["signal_context"])
        try:
            ev = evaluate_filing_signal(filing, client=client)
        except AnalystAuthError as e:
            # Every remaining call would fail the same way: stop, keep the queue for the next run.
            logger.error("AI evaluation stopped: %s", e)
            db.set_execution_status(row["trade_uid"], "AI_RETRY", str(e)[:300])
            health["anthropic"] = {"ok": False, "items": evaluated, "errors": [str(e)]}
            log.append(f"- AI evaluation stopped: {e}. {len(queue) - evaluated} signal(s) wait for the next run.")
            return evaluated
        except AnalystUnavailable as e:
            logger.warning("AI evaluation deferred for %s: %s", row["trade_uid"], e)
            db.set_execution_status(row["trade_uid"], "AI_RETRY", str(e)[:300])
            health.setdefault("anthropic", {"ok": False, "items": 0, "errors": []})["errors"].append(str(e)[:200])
            continue
        tier, tier_note = assign_tier(row, ev.committee_match, ev.confidence_score) if ev.should_trade else (None, "")
        should_trade = ev.should_trade and tier is not None
        # AI-rejected sleeve (2026-12-11): an AI "no" is still bought, in its own sleeve. should_trade stays False,
        # so the AI filter check and the score test keep counting it as a rejection.
        mirror_rejected = ai_rejection(row, ev)
        db.update_ai_evaluation(row["trade_uid"], should_trade, ev.confidence_score, ev.rationale,
                                committee_match=ev.committee_match,
                                signal_tier="REJECTED" if mirror_rejected else tier)
        if mirror_rejected:
            db.set_execution_status(row["trade_uid"], "PENDING",
                                    f"AI rejected (score {ev.confidence_score}); bought in the REJECTED test sleeve")
        else:
            db.set_execution_status(row["trade_uid"], "PENDING" if should_trade else "REJECTED", tier_note)
        evaluated += 1
        log.append(f"- **EVALUATED**: {row['ticker']} ({row['member_name']}) | Score: {ev.confidence_score} "
                   f"| Should Trade: {should_trade}{f' | Tier: {tier}' if should_trade else ''}"
                   f"{' | Queued in the REJECTED sleeve' if mirror_rejected else ''}"
                   f"{f' ({tier_note})' if tier_note else ''}")
    if evaluated:
        health["anthropic"] = {"ok": True, "items": evaluated,
                               "errors": (health.get("anthropic") or {}).get("errors", [])[:5]}
    return evaluated


# --- Stage 3: broker -------------------------------------------------------------------

def reconcile_fills() -> None:
    for pos in db.get_all_open_positions():
        if not pos["filled_qty"]:
            try:
                qty = broker.get_filled_qty(pos["entry_order_id"])
            except Exception as e:
                logger.warning("Could not refresh fill for order %s: %s", pos["entry_order_id"], e)
                continue
            if qty:
                db.update_position_fill(pos["id"], qty)


def still_supported(pos: Dict[str, Any], now: datetime) -> Optional[Dict[str, Any]]:
    """A newer disclosed buy of the same stock (any Congress member or insider) since the position opened."""
    since = (now.astimezone(ET).date() - timedelta(days=config.TIME_STOP_SUPPORT_WINDOW_DAYS)).isoformat()
    opened = _parse_ts(pos["opened_at"]).astimezone(ET).date().isoformat()
    rows = db._rows(
        "SELECT member_name, member_slug, disclosure_date, filer_type FROM processed_filings "
        "WHERE ticker = ? AND action = 'BUY' AND filer_type IN ('congress', 'insider') "
        "AND disclosure_date >= ? AND disclosure_date > ? AND trade_uid != ? "
        "AND execution_status NOT IN ('SKIPPED', 'STALE') ORDER BY disclosure_date DESC LIMIT 1",
        (pos["ticker"], since, opened, pos["trade_uid"]))
    return rows[0] if rows else None


def queue_time_stops(now: datetime, log: List[str]) -> None:
    for pos in db.get_all_open_positions():
        days_held = (now - _parse_ts(pos["opened_at"])).days
        limit = pos.get("time_stop_days") or config.TIME_STOP_DAYS
        if days_held >= limit and not pos["pending_exit_reason"]:
            # Outside pickers (DANELFIN) are measured as they pick: no extension from Congress or insider buys.
            unfiltered = pos.get("signal_tier") in config.UNFILTERED_SLEEVES
            support = None if unfiltered else still_supported(pos, now)
            new_limit = min(limit + config.TIME_STOP_EXTENSION_DAYS, config.MAX_HOLD_DAYS)
            if support and new_limit > days_held:
                db.update_position(pos["id"], time_stop_days=new_limit)
                log.append(f"- **HOLD EXTENDED**: {pos['ticker']} to {new_limit} days; still being bought "
                           f"({support['member_name'] or support['member_slug']}, disclosed {support['disclosure_date']})")
                continue
            db.request_exit(pos["id"], f"TIME_STOP_{limit}D")
            log.append(f"- **EXIT QUEUED (Time Stop)**: {pos['ticker']} after {days_held} days")


def process_exits(now: datetime, equity: float, log: List[str]) -> Dict[str, int]:
    counts = {"pol_exits": 0, "time_exits": 0}
    today_et = now.astimezone(ET).date()
    for pos in db.get_all_open_positions():
        if not pos["pending_exit_reason"]:
            continue
        try:
            _exit_one(pos, equity, today_et, counts, log)
        except broker.BrokerUnavailable:
            raise
        except Exception as e:  # one bad stock must never abort the run (and lose the ledger) for the rest
            logger.exception("Exit of %s failed unexpectedly", pos["ticker"])
            log.append(f"  - *Exit failed, will retry*: {pos['ticker']} (unexpected error: {type(e).__name__}: "
                       f"{str(e).splitlines()[0][:160] if str(e) else ''})")
    return counts


def shared_ticker(ticker: str) -> bool:
    """Another open position holds shares of this ticker at Alpaca: another mirrored position, or the trading desk
    (its own ledger, src/desk.py). Then only this position's own shares are sold, never the whole Alpaca position."""
    if db.count_open_positions_for_ticker(ticker) > 1:
        return True
    try:
        return desk_store.holds(ticker)
    except Exception as e:  # can't tell: sell only our own shares, the safe choice
        logger.warning("Desk ledger unreadable (%s); treating %s as shared", e, ticker)
        return True


def _exit_one(pos: Dict[str, Any], equity: float, today_et: date, counts: Dict[str, int], log: List[str]) -> None:
    reason = pos["pending_exit_reason"]
    if equity < config.PDT_EQUITY_THRESHOLD and _parse_ts(pos["opened_at"]).astimezone(ET).date() == today_et:
        log.append(f"  - *Exit deferred (PDT safeguard, opened today)*: {pos['ticker']}")
        return
    # Sell only this position's shares when other mirrored positions share the ticker.
    shared = shared_ticker(pos["ticker"])
    qty = pos["filled_qty"] if shared and pos["filled_qty"] else None
    if shared and not qty:
        log.append(f"  - *Exit deferred (fill qty unknown, ticker shared)*: {pos['ticker']}")
        return
    res = broker.execute_sell_order(pos["ticker"], qty, pos["trade_uid"])
    if not res.ok:
        log.append(f"  - *Exit failed, will retry*: {pos['ticker']} ({res.reason})")
        return
    db.record_position_closed(pos["id"], exit_reason=reason, exit_order_id=res.order_id)
    counts["time_exits" if reason.startswith("TIME_STOP") else "pol_exits"] += 1
    log.append(f"- **EXIT ({reason})**: {pos['ticker']} (Member: {pos['member_slug']})")


def _buy_priority(row: Dict[str, Any]) -> tuple:
    """Highest AI score first; ties go to HIGH-tier signals, then the larger disclosed amount, then the newest."""
    return (-(row.get("confidence_score") or 0), 0 if row.get("signal_tier") == "HIGH" else 1,
            0 if row.get("committee_match") else 1,
            -_amount_low(row), -date.fromisoformat(row["disclosure_date"]).toordinal())


def insider_cluster(row: Dict[str, Any]) -> bool:
    """2+ distinct insiders bought this stock within INSIDER_CLUSTER_WINDOW_DAYS (Tracefour clusters or our ledger)."""
    cluster = _ctx(row).get("cluster") or {}
    if (cluster.get("insider_count") or 0) >= config.INSIDER_CLUSTER_MIN_INSIDERS:
        return True
    rows = db._rows(
        "SELECT COUNT(DISTINCT member_slug) AS n FROM processed_filings WHERE filer_type = 'insider' "
        "AND action = 'BUY' AND ticker = ? AND ABS(julianday(transaction_date) - julianday(?)) <= ?",
        (row["ticker"], row["transaction_date"], config.INSIDER_CLUSTER_WINDOW_DAYS))
    return bool(rows) and rows[0]["n"] >= config.INSIDER_CLUSTER_MIN_INSIDERS


def position_size(row: Dict[str, Any], tier: str) -> float:
    """Dollar size of a buy: bigger for stronger evidence, never above MAX_NOTIONAL_PER_TRADE."""
    if tier == "DANELFIN":  # equal size for every pick, so the sleeve compares pick for pick
        return min(config.DANELFIN_NOTIONAL, config.MAX_NOTIONAL_PER_TRADE)
    if tier == "LOBBYING":  # equal size for every pick
        return min(config.LOBBYING_NOTIONAL, config.MAX_NOTIONAL_PER_TRADE)
    if tier == "REJECTED":  # flat size: every AI rejection counts the same, no evidence or score sizing
        return min(config.REJECTED_NOTIONAL, config.MAX_NOTIONAL_PER_TRADE)
    if tier == "INSIDER":
        if row.get("filer_type") == "executive":
            size = config.EXECUTIVE_NOTIONAL
        else:
            size = config.INSIDER_CLUSTER_NOTIONAL if insider_cluster(row) else config.TIERS["INSIDER"]["notional"]
    elif tier in ("STANDARD", "HIGH") and track_record.lagging_spy(row.get("member_slug")):
        size = config.CONGRESS_SIZE_BY_AMOUNT[-1][1]  # track-record rule: smallest Congress size, no boosts
    elif tier == "STANDARD":
        amount = _amount_low(row)
        if _is_cluster(_ctx(row)):
            amount = max(amount, config.CONGRESS_MIN_AMOUNT_USD)  # a cluster buy is never sized as a small one
        steps = [s for _, s in config.CONGRESS_SIZE_BY_AMOUNT]  # largest first
        i = next(i for i, (floor, _) in enumerate(config.CONGRESS_SIZE_BY_AMOUNT) if amount >= floor)
        if row.get("committee_match") and i > 0:
            i -= 1  # under the member's committee jurisdiction: one size step up
        size = steps[i]
    else:
        size = config.TIERS[tier]["notional"]
    # Score test (2026-12-03): the AI score scales the evidence-based size (x0.5 at 6, x1 at 7, x1.5 at 8+),
    # Congress only since 2027-01-21 (config.SCORE_SIZED_FILERS).
    size = round(size * config.score_multiplier(row.get("confidence_score"), row.get("filer_type") or "congress"), 2)
    return min(size, config.MAX_NOTIONAL_PER_TRADE)


def liquidity_problem(ticker: str, min_dollar_volume: Optional[float] = None) -> Optional[str]:
    """Why a stock is too thin to buy, or None. Missing market data never blocks a buy."""
    floor = config.MIN_IEX_DOLLAR_VOLUME if min_dollar_volume is None else min_dollar_volume
    try:
        stats = performance.liquidity(ticker)
    except Exception as e:  # market data trouble must not stop trading
        logger.warning("Liquidity check skipped for %s: %s", ticker, e)
        return None
    if not stats:
        return None
    price, dollar_volume = stats
    if price is not None and price < config.MIN_SHARE_PRICE:
        return f"illiquid: price ${price:.2f} < ${config.MIN_SHARE_PRICE:.2f}"
    if dollar_volume is not None and dollar_volume < floor:
        return (f"illiquid: ${dollar_volume:,.0f}/day IEX dollar volume < ${floor:,.0f} "
                f"(~${floor * 40:,.0f}/day all exchanges)")
    return None


def rotate_out(row: Dict[str, Any], tier: str, today: date, log: List[str]) -> bool:
    """Full sleeve: sell its weakest position to make room for a stronger signal. True when room was made.

    Only for signals scored ROTATION_MIN_SCORE+, only replacing a strictly lower score, and never a position
    opened today (no same-day round trip, which also keeps the PDT safeguard intact).
    """
    score = row.get("confidence_score") or 0
    if score < config.ROTATION_MIN_SCORE:
        return False
    for pos in db.get_open_positions_with_scores(tier):
        if pos["confidence_score"] >= score:
            return False  # weakest-first order: nothing weaker is left
        if pos["pending_exit_reason"] or _parse_ts(pos["opened_at"]).astimezone(ET).date() >= today:
            continue
        shared = shared_ticker(pos["ticker"])
        qty = pos["filled_qty"] if shared and pos["filled_qty"] else None
        if shared and not qty:
            continue
        res = broker.execute_sell_order(pos["ticker"], qty, pos["trade_uid"])
        if not res.ok:
            log.append(f"  - *Rotation sell failed*: {pos['ticker']} ({res.reason})")
            return False
        db.record_position_closed(pos["id"], exit_reason="ROTATED_OUT", exit_order_id=res.order_id)
        log.append(f"- **EXIT (ROTATED_OUT)**: {pos['ticker']} (score {pos['confidence_score']}) "
                   f"to make room for {row['ticker']} (score {score}) in the {tier} sleeve")
        return True
    return False


def queue_duplicate_exits(log: List[str]) -> None:
    """One position per stock per sleeve: extra copies (from before the rule existed) are exited, weakest first."""
    seen: Dict[tuple, int] = {}
    for pos in reversed(db.get_open_positions_with_scores()):  # strongest first, so the best copy is kept
        key = (pos["ticker"], pos.get("signal_tier") or "STANDARD")
        seen[key] = seen.get(key, 0) + 1
        if seen[key] > config.MAX_POSITIONS_PER_TICKER and not pos["pending_exit_reason"]:
            db.request_exit(pos["id"], "DUPLICATE_TICKER")
            log.append(f"- **EXIT QUEUED (duplicate)**: {pos['ticker']} ({pos['member_slug']})")


def breaker_paused(log: List[str]) -> bool:
    """True while the portfolio-level circuit breaker holds new buys (state set by performance.update)."""
    state = json.loads(db.get_meta("risk_state") or "{}")
    if state.get("paused"):
        log.append(f"- **NEW BUYS PAUSED (circuit breaker)**: portfolio {state.get('excess_pct'):+.1f} pts vs SPY "
                   f"(pauses at {config.BREAKER_PAUSE_EXCESS_PCT:+.0f}, resumes at "
                   f"{config.BREAKER_RESUME_EXCESS_PCT:+.0f}). Approved buys stay queued; exits continue.")
        return True
    return False


def sector_problem(ticker: str, size: float) -> Optional[str]:
    """Why this buy would put too much of the total budget in one sector, or None. Unknown sector never blocks."""
    from src import sectors

    name = sectors.sector(ticker)
    if not name or name == "Other":
        return None
    # Measurement sleeves (SECTOR_CAP_EXEMPT_SLEEVES: Danelfin, AI-rejected) are neither checked nor counted, so
    # they don't change this cap.
    exempt = config.SECTOR_CAP_EXEMPT_SLEEVES
    limit = config.SECTOR_MAX_SHARE * sum(cap for k, cap in config.SLEEVE_CAPS.items() if k not in exempt)
    held = sum(p["notional_amount"] for p in db.get_all_open_positions()
               if p.get("signal_tier") not in exempt and sectors.sector(p["ticker"]) == name)
    if held + size > limit:
        return f"sector cap: {name} ${held:,.0f} open + ${size:,.0f} > ${limit:,.0f} ({config.SECTOR_MAX_SHARE:.0%} of budget)"
    return None


def _buy_one(row: Dict[str, Any], today: date, log: List[str]) -> bool:
    """Tries one queued buy; True when a position was opened."""
    if _age_days(signal_date(row), today) > config.PENDING_SIGNAL_TTL_DAYS:
        db.set_execution_status(row["trade_uid"], "EXPIRED", "market/broker unavailable until signal expired")
        return False
    # Each tier is its own sleeve: its own $ cap and its own one-position-per-stock rule.
    tier = row.get("signal_tier") if row.get("signal_tier") in config.TIERS else "STANDARD"
    hold = hold_days(row, tier)
    if db.count_open_positions_for_ticker(row["ticker"], tier) >= config.MAX_POSITIONS_PER_TICKER:
        db.set_execution_status(row["trade_uid"], "SKIPPED", f"{tier} sleeve already holds {row['ticker']}")
        log.append(f"  - *Buy skipped*: {row['ticker']} ({row['member_name']}): {tier} sleeve already holds it")
        return False
    unfiltered = tier in config.UNFILTERED_SLEEVES  # outside picker: bought exactly as picked
    insider = tier == "INSIDER" and (row.get("filer_type") or "congress") == "insider"
    illiquid = None if unfiltered else liquidity_problem(
        row["ticker"], config.MIN_IEX_DOLLAR_VOLUME_INSIDER if insider else None)
    if illiquid:
        db.set_execution_status(row["trade_uid"], "SKIPPED", illiquid)
        log.append(f"  - *Buy skipped*: {row['ticker']} ({illiquid})")
        return False
    size = position_size(row, tier)
    crowded = None if tier in config.SECTOR_CAP_EXEMPT_SLEEVES else sector_problem(row["ticker"], size)
    if crowded:  # stays queued: room may open up before the signal expires
        db.set_execution_status(row["trade_uid"], "PENDING", crowded)
        log.append(f"  - *Buy deferred*: {row['ticker']} ({crowded})")
        return False
    res = broker.execute_buy_order(row["ticker"], row["trade_uid"], db.get_open_exposure(tier),
                                   notional=size, max_exposure=config.SLEEVE_CAPS[tier])
    rotations = 0  # a bigger buy may need more than one weak position freed
    # A sleeve already over its cap (e.g. after a budget cut) shrinks as positions reach their hold: rotating would
    # sell positions without ever making room.
    over_budget = db.get_open_exposure(tier) > config.SLEEVE_CAPS[tier]
    while (not over_budget and not res.ok and res.retryable and res.reason.startswith("exposure cap") and rotations < 3
           and rotate_out(row, tier, today, log)):
        rotations += 1
        res = broker.execute_buy_order(row["ticker"], row["trade_uid"], db.get_open_exposure(tier),
                                       notional=size, max_exposure=config.SLEEVE_CAPS[tier])
    if res.ok:
        db.record_position_opened(row["trade_uid"], row["member_slug"], row["ticker"],
                                  res.order_id, res.notional, res.filled_qty,
                                  signal_tier=tier, time_stop_days=hold)
        log.append(f"  - **EXECUTED BUY** ({tier} sleeve): ${res.notional:.2f} on {row['ticker']} "
                   f"({row['member_name']}), hold up to {hold}d"
                   + (f" [{res.reason}]" if res.reason else ""))
        return True
    if res.retryable:
        db.set_execution_status(row["trade_uid"], "PENDING", res.reason)
        log.append(f"  - *Buy deferred* ({tier} sleeve): {row['ticker']} ({res.reason})")
    else:
        db.set_execution_status(row["trade_uid"], "SKIPPED", res.reason)
        log.append(f"  - *Buy skipped*: {row['ticker']} ({res.reason})")
    return False


def process_buys(today: date, log: List[str]) -> int:
    opened = 0
    # Strongest signals first, so a duplicate ticker keeps the highest-conviction filer.
    pending = sorted(db.get_filings_by_status("PENDING"), key=_buy_priority)
    if breaker_paused(log):  # the breaker holds our own sleeves; outside pickers keep buying as they pick
        pending = [r for r in pending if r.get("signal_tier") in config.UNFILTERED_SLEEVES]
    for row in pending:
        try:
            opened += _buy_one(row, today, log)
        except broker.BrokerUnavailable:
            raise
        except Exception as e:  # one bad stock must never abort the run (and lose the ledger) for the rest
            logger.exception("Buy of %s failed unexpectedly", row["ticker"])
            log.append(f"  - *Buy deferred*: {row['ticker']} (unexpected error, will retry: {type(e).__name__}: "
                       f"{str(e).splitlines()[0][:160] if str(e) else ''})")
    return opened


LEDGER_QTY_TOLERANCE = 0.001  # shares; fractional quantities are stored to 9 decimals on both sides


TICKER_RENAME_LOOKBACK_DAYS = 120


def apply_ticker_renames(log: List[str], today: date) -> int:
    """Follows ticker renames (2026-12-10; LAB became TRLN on 2026-12-09).

    An open, settled ledger ticker Alpaca no longer holds is looked up in Alpaca's name-change corporate actions. When
    the new symbol is held at Alpaca with the same share count and the ledger has no open position in it, the open rows
    move to the new symbol. Anything less certain is left alone for the ledger check to flag. A failed lookup never
    blocks the run. Data accuracy only: no trading rule changes.
    """
    try:
        held = broker.get_positions()
    except broker.BrokerUnavailable:
        raise
    except Exception as e:
        logger.warning("Ticker rename check skipped: %s", e)
        return 0
    open_rows = db.get_all_open_positions()
    ledger: Dict[str, float] = {}
    unsettled = set()
    for p in open_rows:
        if p["entry_price"] is None or not p.get("fill_final"):
            unsettled.add(p["ticker"])
        else:
            ledger[p["ticker"]] = ledger.get(p["ticker"], 0.0) + float(p["filled_qty"] or 0)
    missing = [t for t in ledger if t not in held and t not in unsettled and ledger[t] > 0]
    if not missing:
        return 0
    try:
        changes = broker.get_name_changes(missing, today - timedelta(days=TICKER_RENAME_LOOKBACK_DAYS))
    except broker.BrokerUnavailable:
        raise
    except Exception as e:
        logger.warning("Ticker rename lookup failed: %s", e)
        return 0
    moved = 0
    for old in sorted(missing):
        change = changes.get(old)
        if not change:
            continue
        new = change["new_symbol"]
        if new in ledger or new in unsettled:
            log.append(f"- *Possible ticker rename* {old} -> {new}: the ledger already has {new} open; left for review")
            continue
        if abs(held.get(new, 0.0) - ledger[old]) > LEDGER_QTY_TOLERANCE:
            log.append(f"- *Possible ticker rename* {old} -> {new}: ledger has {ledger[old]:g} shares, "
                       f"Alpaca holds {held.get(new, 0.0):g} of {new}; left for review")
            continue
        rows = [p for p in open_rows if p["ticker"] == old]
        for p in rows:
            db.update_position(p["id"], ticker=new)
        moved += len(rows)
        log.append(f"- **TICKER RENAMED**: {old} -> {new} (Alpaca name change processed "
                   f"{change.get('process_date') or 'recently'}); {len(rows)} open position(s) moved, "
                   f"{ledger[old]:g} shares")
    return moved


def check_ledger_vs_broker(log: List[str]) -> Dict[str, Any]:
    """Compares the ledger's open positions with what Alpaca actually holds (2026-12-05).

    Catches wrong share counts, positions only one side knows about and leftover shares after a sell. Tickers with an
    order still filling (entry or exit not final yet) are skipped until it settles. Never changes anything.
    """
    try:
        held = broker.get_positions()
    except broker.BrokerUnavailable:
        raise
    except Exception as e:
        return {"ok": False, "items": 0, "errors": [f"could not read broker positions: {type(e).__name__}: {e}"]}
    ledger: Dict[str, float] = {}
    unsettled = set()
    for p in db.get_all_open_positions():
        if p["entry_price"] is None or not p.get("fill_final"):
            unsettled.add(p["ticker"])
        else:
            ledger[p["ticker"]] = ledger.get(p["ticker"], 0.0) + float(p["filled_qty"] or 0)
    for p in db._rows("SELECT ticker FROM active_positions WHERE status = 'CLOSED' AND exit_order_id IS NOT NULL "
                      "AND exit_order_id != 'MANUAL_CLOSE' AND COALESCE(exit_fill_final, 0) = 0"):
        unsettled.add(p["ticker"])
    # The trading desk keeps its own ledger (src/desk.py) in the same Alpaca account: count its shares and coins too.
    try:
        for sym, qty in desk_store.held_by_symbol().items():
            ledger[sym] = ledger.get(sym, 0.0) + qty
        unsettled |= desk_store.unsettled_symbols()
    except Exception as e:
        logger.warning("Desk ledger unreadable for the ledger check: %s", e)
    problems = []
    for ticker in sorted((set(ledger) | set(held)) - unsettled):
        mine, theirs = ledger.get(ticker, 0.0), held.get(ticker, 0.0)
        if abs(mine - theirs) <= LEDGER_QTY_TOLERANCE:
            continue
        if not mine:
            problems.append(f"{ticker}: Alpaca holds {theirs:g} shares the ledger doesn't track")
        elif not theirs:
            problems.append(f"{ticker}: ledger has {mine:g} shares open, Alpaca holds none")
        else:
            problems.append(f"{ticker}: ledger has {mine:g} shares, Alpaca holds {theirs:g}")
    for line in problems:
        log.append(f"- **LEDGER MISMATCH**: {line}")
    return {"ok": not problems, "items": len((set(ledger) | set(held)) - unsettled), "errors": problems[:5]}


def broker_phase(now: datetime, stats: Dict[str, Any], log: List[str],
                 health: Optional[Dict[str, Dict[str, Any]]] = None) -> None:
    health = health if health is not None else {}
    try:
        market_open = broker.is_market_open()
        health["alpaca"] = {"ok": True, "items": 0, "errors": []}
        reconcile_fills()
        apply_ticker_renames(log, now.astimezone(ET).date())
        health["broker_reconcile"] = check_ledger_vs_broker(log)  # before any order this run
        queue_time_stops(now, log)
        queue_duplicate_exits(log)
        if not market_open:
            log.append("- Market closed: exits and approved buys stay queued for the next open-market run.")
            return
        equity = broker.get_account_snapshot()["equity"]
        stats.update(process_exits(now, equity, log))
        stats["opened"] = process_buys(now.astimezone(ET).date(), log)
        health["alpaca"]["items"] = stats["opened"]
    except broker.BrokerUnavailable as e:
        logger.warning("Broker phase skipped: %s", e)
        log.append(f"- Broker phase skipped: {e}. Approved buys and exits stay queued.")
        health["alpaca"] = {"ok": False, "items": 0, "errors": [str(e)]}


def record_service_health(services: Dict[str, Dict[str, Any]], now: datetime) -> None:
    """Adds Alpaca / Claude status to the same health record the data sources use (dashboard + journal)."""
    if not services:
        return
    health = json.loads(db.get_meta("source_health") or "{}")
    for name, h in services.items():
        previous = health.get(name) or {}
        health[name] = {**h, "checked_at": now.isoformat(),
                        "last_success": now.isoformat() if h["ok"] else previous.get("last_success")}
    db.set_meta("source_health", json.dumps(health))


# --- Journal ---------------------------------------------------------------------------

def generate_trade_journal(stats: Dict[str, Any], log: List[str], now: datetime) -> None:
    path = Path(config.JOURNAL_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = "PAPER" if config.ALPACA_PAPER else "LIVE"
    content = f"""# Trade Execution Journal - {now.strftime('%Y-%m-%d %H:%M:%S UTC')} ({mode})

## Pipeline Summary Stats
- **Filings Fetched**: {stats['fetched']} (new: {stats['new']}, stale: {stats['stale']}, sells: {stats['sells']}, skipped: {stats['skipped']}, monitored only: {stats['monitored']}, cross-source duplicates: {stats['duplicates']})
- **AI Signals Evaluated**: {stats['evaluated']}
- **Positions Opened**: {stats['opened']}
- **Filer-Sell Exits**: {stats['pol_exits']}
- **Time-Stop Exits**: {stats['time_exits']}

## Operations Log
{chr(10).join(log) if log else 'No activity executed during cycle.'}
"""
    with open(path, "a") as fh:
        fh.write("\n" + content + "\n---\n")


def run_pipeline(trade: bool = True, use_ai: bool = True, now: Optional[datetime] = None,
                 filings: Optional[List[Dict[str, Any]]] = None, ai_client: Optional[Any] = None,
                 full_congress: bool = True) -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    today = now.astimezone(ET).date()
    db.init_db()
    ai_usage.clear()
    govdata.failures.clear()
    log: List[str] = [f"- Rules version {config.RULES_VERSION}"]
    stats: Dict[str, Any] = {"fetched": 0, "new": 0, "stale": 0, "sells": 0, "skipped": 0, "to_ai": 0,
                             "monitored": 0, "duplicates": 0, "evaluated": 0, "opened": 0, "pol_exits": 0,
                             "time_exits": 0}

    polled = filings is None
    if polled:
        filings = poll_all_sources(today, db.get_all_open_positions(), now=now, full_congress=full_congress)
    stats["fetched"] = len(filings)
    stats.update(ingest(filings, today, log))

    services: Dict[str, Dict[str, Any]] = {}
    if trade or use_ai:  # Danelfin AI sleeve: queue today's AI Score 10 picks (no Claude call)
        try:
            stats["danelfin_queued"] = danelfin.queue_picks(today, log, health=services)
        except Exception as e:  # an outside data source must never block the rest of the run
            logger.warning("Danelfin picks not queued: %s", e)
            log.append(f"- Danelfin picks not queued: {type(e).__name__}: {e}")
    if trade or use_ai:  # LOBBYING sleeve (off by default): picks come from the committed Lobbying Growth report
        try:
            stats["lobbying_queued"] = lobbying_sleeve.queue_picks(today, log, health=services)
        except Exception as e:  # must never block the rest of the run
            logger.warning("Lobbying picks not queued: %s", e)
            log.append(f"- Lobbying picks not queued: {type(e).__name__}: {e}")
    if use_ai:
        congress_catchup(today, log)
        stats["evaluated"] = evaluate_pending(today, log, client=ai_client, health=services)
        if govdata.failures:  # fail-open: those signals were scored without convergence context
            log.append(f"- DC convergence: {len(govdata.failures)} lookup(s) failed, scored without it "
                       f"({'; '.join(govdata.failures[:3])})")
    if trade:
        broker_phase(now, stats, log, health=services)
    record_service_health(services, now)
    if polled or services:
        for name, h in json.loads(db.get_meta("source_health") or "{}").items():
            if h.get("checked_at") == now.isoformat() and not h.get("ok"):
                log.insert(0, f"- **SOURCE FAILED: {name}**: {'; '.join(h.get('errors') or [])[:300]}")
    if use_ai or trade:
        try:
            performance.update(now, log)
        except broker.BrokerUnavailable as e:
            log.append(f"- Performance not updated: {e}")
        except Exception as e:  # tracking must never block trading
            logger.warning("Performance update failed: %s", e)
            log.append(f"- Performance not updated: {e}")
        try:  # score test read-out (2026-12-03); a report, so it must never block trading
            score_test.write(now)
        except Exception as e:
            logger.warning("Score test report not written: %s", e)
        try:  # market overview for the dashboard (display only); must never block trading
            market.update(now, log)
        except Exception as e:
            logger.warning("Market overview not updated: %s", e)
            log.append(f"- Market overview not updated: {type(e).__name__}: {e}")

    log.append(f"- **AI usage this run**: {usage_line()}")
    generate_trade_journal(stats, log, now)
    logger.info("Pipeline completed: %s", stats)
    return stats


def main() -> None:
    logging.basicConfig(level=logging.INFO, format=config.LOG_FORMAT)
    parser = argparse.ArgumentParser(description="Congressional trade mirror pipeline")
    parser.add_argument("--no-trade", action="store_true", help="ingest + AI scoring only")
    parser.add_argument("--ingest-only", action="store_true", help="ingest only (no AI, no trading)")
    args = parser.parse_args()
    run_pipeline(trade=not (args.no_trade or args.ingest_only), use_ai=not args.ingest_only)


if __name__ == "__main__":
    main()
