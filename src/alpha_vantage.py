"""
src/alpha_vantage.py
Congress trades (House and Senate) from Alpha Vantage's CONGRESS_TRADES endpoint (since 2026-12-12, owner's request).

  GET https://www.alphavantage.co/query?function=CONGRESS_TRADES&bioguide_id=P000197&apikey=KEY
  -> {"bioguide_id": "...", "trades": [{chamber, politician, bioguide_id, symbol, asset_type_code,
       transaction_type, transaction_date, notification_date, amount_min, amount_max, owner_code,
       filing_status, filed_date, ...}]}

The endpoint answers one member (or one ticker) per call and has no "latest filings" feed, so every run polls the
roster member by member: TARGET_MEMBERS and members whose trades we hold first (their sales close positions), then
everyone else, paced to ALPHA_VANTAGE_CALLS_PER_MINUTE and capped at ALPHA_VANTAGE_MAX_CALLS_PER_RUN (members not
reached this run are polled first next run). Rows come out in the same shape as house_clerk.normalize_house_rows, so
every trading rule applies unchanged, and database.dedupe_key matches trades already recorded from the House Clerk
or Tracefour, so nothing is traded twice.

Alpha Vantage has no free-text description per row, so the non-discretionary check (dividend reinvestment, etc.)
cannot fire on these rows; the batch-filing rule still catches account-manager rebalances.
"""

from __future__ import annotations

import json
import logging
import time
from datetime import date, timedelta
from typing import Any, Callable, Dict, Iterable, List, Optional

import requests

from src import config, database as db, house_clerk
from src.ingestion import DATE_RE, TICKER_RE, failures

logger = logging.getLogger(__name__)

_sleep: Callable[[float], None] = time.sleep
_session = requests.Session()
_session.headers.update({"User-Agent": config.HTTP_USER_AGENT, "Accept": "application/json"})

OWNERS = {"SELF": "Self", "SPOUSE": "Spouse", "JOINT": "Joint", "DEPENDENT": "Dependent",
          "DEPENDENT CHILD": "Dependent Child", "CHILD": "Child", "OTHER": "Other"}
ASSET_TYPES = {"ST": "Stock", "OP": "Stock Option", "EF": "ETF"}
OFFICIAL_SEARCH = {"House": "https://disclosures-clerk.house.gov/FinancialDisclosure",
                   "Senate": "https://efdsearch.senate.gov/search/"}


class AlphaVantageUnavailable(RuntimeError):
    """The key was refused, the plan doesn't include the endpoint, or the service is down: stop polling this run."""


def _fail(what: str, reason: str) -> None:
    failures.append(f"Alpha Vantage {what}: {reason}")
    logger.warning("Alpha Vantage %s failed: %s", what, reason)


def fetch_member(bioguide: str) -> Optional[List[Dict[str, Any]]]:
    """All disclosed trades of one member, or None when the request failed (recorded in ingestion.failures)."""
    params = {"function": "CONGRESS_TRADES", "bioguide_id": bioguide, "apikey": config.ALPHA_VANTAGE_API_KEY}
    for attempt in range(config.HTTP_MAX_RETRIES):
        try:
            resp = _session.get(config.ALPHA_VANTAGE_URL, params=params, timeout=30)
        except requests.RequestException as e:
            if attempt == config.HTTP_MAX_RETRIES - 1:
                _fail(bioguide, f"network error {type(e).__name__}")
                return None
            _sleep(2 ** attempt)
            continue
        if resp.status_code in (429,) or resp.status_code >= 500:
            if attempt == config.HTTP_MAX_RETRIES - 1:
                _fail(bioguide, f"HTTP {resp.status_code}")
                return None
            _sleep(2 ** attempt)
            continue
        if resp.status_code == 404:
            return []
        if resp.status_code != 200:
            _fail(bioguide, f"HTTP {resp.status_code}")
            return None
        try:
            body = resp.json()
        except ValueError:
            _fail(bioguide, "response was not JSON")
            return None
        message = body.get("Note") or body.get("Information") or body.get("Error Message") if isinstance(body, dict) else None
        if message and "trades" not in body:
            text = str(message).lower()
            if "frequency" in text or "per minute" in text or "rate limit" in text or "spreading out" in text:
                if attempt < config.HTTP_MAX_RETRIES - 1:
                    _sleep(60)  # per-minute limit hit: wait for the window to reset
                    continue
            if "invalid api" in text or "apikey" in text or "premium" in text or "api key" in text or "daily" in text:
                raise AlphaVantageUnavailable(str(message)[:200])
            if "invalid" in text and "bioguide" in text:
                return []
            _fail(bioguide, str(message)[:160])
            return None
        trades = body.get("trades") if isinstance(body, dict) else None
        return trades if isinstance(trades, list) else []
    _fail(bioguide, f"gave up after {config.HTTP_MAX_RETRIES} attempts")
    return None


def amount_label(lo: Any, hi: Any) -> str:
    """'$1,001 - $15,000', the House Clerk / Tracefour format database.dedupe_key compares."""
    try:
        low = float(lo) if lo not in (None, "") else None
        high = float(hi) if hi not in (None, "") else None
    except (TypeError, ValueError):
        return "Unknown"
    if low is not None and high is not None:
        return f"${low:,.0f} - ${high:,.0f}"
    if low is not None:
        return f"Over ${low - 1:,.0f}" if low > 1 else f"${low:,.0f}+"
    return "Unknown"


def _action(raw: str) -> tuple:
    """(action, tx_code): BUY 'P', SELL 'S', partial sale 'S (partial)'; anything else (exchange) -> (None, None)."""
    t = (raw or "").strip().upper().replace("-", "_").replace(" ", "_")
    if t in ("BUY", "PURCHASE", "P"):
        return "BUY", "P"
    if t.startswith("SELL") or t.startswith("SALE") or t == "S":
        return "SELL", "S (partial)" if "PARTIAL" in t else "S"
    return None, None


def normalize_member_trades(trades: Iterable[Dict[str, Any]], member: Dict[str, Any], today: date,
                            lookback_days: int) -> List[Dict[str, Any]]:
    """Alpha Vantage rows for one member -> pipeline filings (the house_clerk.normalize_house_rows shape)."""
    cutoff = (today - timedelta(days=lookback_days)).isoformat()
    seen: Dict[tuple, Dict[str, Any]] = {}
    for r in trades:
        ticker = str(r.get("symbol") or "").upper().strip().replace("-", ".")
        action, tx_code = _action(str(r.get("transaction_type") or ""))
        tx_date = str(r.get("transaction_date") or "")
        filed = str(r.get("filed_date") or r.get("notification_date") or "")
        if not TICKER_RE.match(ticker) or not action or not DATE_RE.match(tx_date) or not DATE_RE.match(filed):
            continue  # bonds, private funds, exchanges: nothing to mirror
        if filed < cutoff:
            continue  # older than the lookback window; anything this old is STALE anyway
        owner_raw = str(r.get("owner_code") or "").strip().upper()
        owner = OWNERS.get(owner_raw, owner_raw.title() or "Self")
        amount = amount_label(r.get("amount_min"), r.get("amount_max"))
        chamber = "Senate" if str(r.get("chamber") or member.get("chamber") or "").upper() == "SENATE" else "House"
        key = (owner, ticker, action, tx_date, amount)
        if key in seen:  # one trade split across sub-accounts (or an amendment repeating it)
            seen[key]["signal_context"]["split_rows"] += 1
            continue
        district = r.get("state_district") or ""
        bioguide = r.get("bioguide_id") or member["bioguide"]
        seen[key] = {
            # Stable across runs: Alpha Vantage gives no filing ID, so the trade's own facts identify it.
            "trade_uid": f"av|{bioguide}|{owner}|{ticker}|{action}|{tx_date}|{amount}"
                         + ("|partial" if tx_code == "S (partial)" else ""),
            "filer_type": "congress",
            "filer_role": f"{chamber} {district}".strip() if chamber == "House" else f"Senate {r.get('state') or ''}".strip(),
            "member_slug": member["slug"],
            "member_name": member.get("name") or r.get("politician_canonical") or r.get("politician"),
            "chamber": chamber,
            "party": member.get("party") or r.get("party"),
            "committees": [],
            "ticker": ticker,
            "action": action,
            "amount_range": amount,
            "amount_min": float(r["amount_min"]) if r.get("amount_min") not in (None, "") else None,
            "transaction_date": tx_date,
            "disclosure_date": filed,
            "owner": owner,
            "asset_type": ASSET_TYPES.get(str(r.get("asset_type_code") or "").upper(), r.get("asset_type_code") or "Unknown"),
            "asset_description": r.get("asset_name"),
            "source_link": OFFICIAL_SEARCH.get(chamber),
            "signal_context": {"source": "alpha_vantage", "description": "", "tx_code": tx_code, "split_rows": 1,
                               "bioguide_id": bioguide, "filing_status": r.get("filing_status"),
                               "notification_date": r.get("notification_date")},
        }
    return list(seen.values())


def roster() -> List[Dict[str, Any]]:
    """Every current member (House and Senate) plus members who left within OUTGOING_MEMBER_MONITOR_DAYS,
    each {bioguide, slug, name, party, chamber}. Slugs come from house_clerk.load_legislators, the same names the
    House Clerk source used, so positions, filters and dedupe keys line up."""
    members: Dict[str, Dict[str, Any]] = {}
    for m in house_clerk.load_legislators().values():
        if m.get("bioguide"):
            members[m["bioguide"]] = dict(m)
    for m in house_clerk.recently_departed():
        if m.get("bioguide") and m["bioguide"] not in members:
            members[m["bioguide"]] = dict(m)
    targets = {t.split("-")[-1]: t for t in config.TARGET_MEMBERS}
    for m in members.values():  # keep the configured slug (e.g. a nickname) so positions and filters line up
        last = m["slug"].split("-")[-1]
        if last in targets and targets[last][0] == m["slug"][0]:
            m["slug"] = targets[last]
    if not members:
        raise RuntimeError("member list (unitedstates/congress-legislators) has no bioguide IDs")
    return list(members.values())


def poll_order(members: List[Dict[str, Any]], open_positions: Iterable[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Members whose trades we hold and TARGET_MEMBERS first, then everyone else, oldest-polled first."""
    held = {str(p.get("member_slug") or "") for p in open_positions if (p.get("filer_type") or "congress") == "congress"}
    priority = held | set(config.TARGET_MEMBERS)
    last_polled = json.loads(db.get_meta("alpha_vantage_polled") or "{}")
    return sorted(members, key=lambda m: (m["slug"] not in priority, last_polled.get(m["bioguide"], ""), m["slug"]))


def poll_congress(today: date, open_positions: Iterable[Dict[str, Any]] = (), full: bool = True) -> List[Dict[str, Any]]:
    """Congress trades disclosed within HOUSE_LOOKBACK_DAYS, for the whole roster (full) or the priority members
    only (a quick dashboard refresh). Raises AlphaVantageUnavailable when the key or plan is refused."""
    if not config.ALPHA_VANTAGE_API_KEY:
        raise AlphaVantageUnavailable("ALPHA_VANTAGE_API_KEY is not set")
    open_positions = list(open_positions)
    members = poll_order(roster(), open_positions)
    if not full:
        held = {str(p.get("member_slug") or "") for p in open_positions}
        members = [m for m in members if m["slug"] in held or m["slug"] in config.TARGET_MEMBERS]
    budget = max(1, config.ALPHA_VANTAGE_MAX_CALLS_PER_RUN)
    pause = 60.0 / max(1, config.ALPHA_VANTAGE_CALLS_PER_MINUTE)
    last_polled = json.loads(db.get_meta("alpha_vantage_polled") or "{}")
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
    out: List[Dict[str, Any]] = []
    polled = failed = 0
    try:
        for m in members[:budget]:
            if polled:
                _sleep(pause)
            trades = fetch_member(m["bioguide"])
            polled += 1
            if trades is None:
                failed += 1
                if failed >= 5 and failed == polled:  # nothing is getting through: stop burning time and calls
                    raise AlphaVantageUnavailable(f"first {failed} requests all failed")
                continue
            last_polled[m["bioguide"]] = stamp
            out.extend(normalize_member_trades(trades, m, today, config.HOUSE_LOOKBACK_DAYS))
    finally:
        db.set_meta("alpha_vantage_polled", json.dumps(last_polled))
    logger.info("Alpha Vantage: polled %d of %d members (%d failed), %d trades in the %d-day window",
                polled, len(members), failed, len(out), config.HOUSE_LOOKBACK_DAYS)
    return out
