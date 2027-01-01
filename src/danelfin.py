"""
src/danelfin.py
Danelfin AI sleeve (2026-12-04): every stock Danelfin rates AI Score 10 is queued as a $200 buy in the DANELFIN
sleeve, pick for pick, with no Claude score and no portfolio filters, so Danelfin's own picks can be compared with
the Congress and insider sleeves.

Data: the Danelfin API (https://danelfin.com/docs/api), header `x-api-key`. `GET /ranking?date=D&aiscore=10`
returns the stocks rated 10 on day D as {ticker: {aiscore, fundamental, technical, sentiment, low_risk}}.
The free plan allows 500 calls a month, so the ranking is fetched at most once per day once found
(meta `danelfin_ranking`), with a per-day call cap (meta `danelfin_calls`).

Picks are recorded in processed_filings with filer_type 'danelfin', status PENDING and signal_tier DANELFIN, and
then bought by the normal broker phase (main._buy_one). Only as many picks are queued as the sleeve has room for,
best sub-scores first; the rest wait for room on a later day while they are still rated 10.
"""

from __future__ import annotations

import json
import logging
import re
import time
from datetime import date, timedelta
from typing import Any, Dict, List, Optional, Tuple

import requests

from src import config, database as db

logger = logging.getLogger("DANELFIN")

SLEEVE = "DANELFIN"
FILER_SLUG = "danelfin-ai"
FILER_NAME = "Danelfin AI"
SOURCE_LINK = "https://danelfin.com/us-stocks"
SUB_SCORES = ("fundamental", "technical", "sentiment", "low_risk")
_TICKER = re.compile(r"^[A-Z][A-Z0-9.\-]{0,9}$")


class DanelfinError(Exception):
    """The API could not be read (bad key, outage). Never treated as 'no picks'."""


_http: Any = requests  # patched in tests


def _sleep(seconds: float) -> None:  # patched in tests
    time.sleep(seconds)


def _num(value: Any) -> Optional[float]:
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def parse_ranking(data: Any, day: str) -> Dict[str, Dict[str, Optional[float]]]:
    """{ticker: scores} from either documented shape: keyed by ticker, or by date and then ticker."""
    if not isinstance(data, dict):
        return {}
    if day in data and isinstance(data[day], dict):
        data = data[day]
    elif data and all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(k)) for k in data):
        data = data[max(data)] if isinstance(data[max(data)], dict) else {}
    picks = {}
    for ticker, scores in data.items():
        if not isinstance(scores, dict):
            continue
        t = str(ticker).strip().upper()
        if not _TICKER.match(t):
            continue
        picks[t] = {k: _num(scores.get(k)) for k in ("aiscore", *SUB_SCORES)}
    return picks


def _count_call(day: date) -> bool:
    """Counts one API call against today's cap; False when the cap is used up."""
    calls = json.loads(db.get_meta("danelfin_calls") or "{}")
    used = calls.get(day.isoformat(), 0)
    if used >= config.DANELFIN_MAX_CALLS_PER_DAY:
        return False
    db.set_meta("danelfin_calls", json.dumps({day.isoformat(): used + 1}))
    return True


def fetch_ranking(day: date, today: date, session: Optional[requests.Session] = None) -> Optional[Dict[str, Any]]:
    """Raw JSON for stocks rated DANELFIN_MIN_AISCORE on `day`; None when that day has no data (not published yet,
    or not a trading day). Raises DanelfinError when the API can't be read."""
    if not _count_call(today):
        raise DanelfinError(f"daily call cap ({config.DANELFIN_MAX_CALLS_PER_DAY}) reached")
    http = session or _http
    params = {"date": day.isoformat(), "aiscore": config.DANELFIN_MIN_AISCORE, "asset": "stock"}
    headers = {"x-api-key": config.DANELFIN_API_KEY, "User-Agent": config.HTTP_USER_AGENT}
    last = ""
    for attempt in range(3):
        try:
            resp = http.get(f"{config.DANELFIN_API}/ranking", params=params, headers=headers, timeout=30)
        except requests.RequestException as e:
            last = str(e)
            _sleep(2 ** attempt)
            continue
        if resp.status_code == 200:
            try:
                data = resp.json()
            except ValueError:
                raise DanelfinError("ranking response was not JSON")
            return data if data else None
        if resp.status_code in (400, 404):
            return None  # no ranking for that date
        if resp.status_code in (401, 403):
            raise DanelfinError(f"API key refused (HTTP {resp.status_code}); check the DANELFIN_API_KEY secret")
        last = f"HTTP {resp.status_code}"
        if resp.status_code == 429:
            break  # the monthly or per-minute quota: don't burn more calls
        _sleep(2 ** attempt)
    raise DanelfinError(f"ranking not readable: {last}")


def latest_ranking(today: date, session: Optional[requests.Session] = None
                   ) -> Tuple[Optional[str], Dict[str, Dict[str, Optional[float]]]]:
    """(ranking date, picks): today's ranking, or the newest within DANELFIN_LOOKBACK_DAYS.

    A ranking already fetched for today is reused without an API call.
    """
    cached = json.loads(db.get_meta("danelfin_ranking") or "{}")
    if cached.get("date") == today.isoformat():
        return cached["date"], cached["picks"]
    for back in range(config.DANELFIN_LOOKBACK_DAYS + 1):
        day = today - timedelta(days=back)
        if day.weekday() >= 5:
            continue
        if cached.get("date") == day.isoformat():
            return cached["date"], cached["picks"]  # nothing newer than what we already have
        picks = parse_ranking(fetch_ranking(day, today, session), day.isoformat())
        if picks:
            db.set_meta("danelfin_ranking", json.dumps({"date": day.isoformat(), "picks": picks}))
            return day.isoformat(), picks
    return cached.get("date"), cached.get("picks") or {}


def _strength(scores: Dict[str, Optional[float]]) -> float:
    return sum(scores.get(k) or 0 for k in SUB_SCORES)


def pick_order(picks: Dict[str, Dict[str, Optional[float]]]) -> List[str]:
    """Tickers best first: highest sum of Danelfin's sub-scores, then alphabetical (deterministic)."""
    return sorted(picks, key=lambda t: (-_strength(picks[t]), t))


def _waiting_or_held() -> set:
    """Tickers held or queued in the sleeve, plus any the broker already refused (e.g. not tradable on Alpaca)."""
    held = {p["ticker"] for p in db.get_all_open_positions() if p.get("signal_tier") == SLEEVE}
    pending = {r["ticker"] for r in db.get_filings_by_status("PENDING") if r.get("signal_tier") == SLEEVE}
    refused = {r["ticker"] for r in db.get_filings_by_status("SKIPPED") if r.get("filer_type") == "danelfin"}
    return held | pending | refused


def queue_picks(today: date, log: List[str], session: Optional[requests.Session] = None,
                health: Optional[Dict[str, Dict[str, Any]]] = None) -> int:
    """Queues today's new AI Score 10 picks that fit in the sleeve. Returns how many were queued."""
    health = health if health is not None else {}
    if not config.DANELFIN_NEW_BUYS_ENABLED:
        log.append("- Danelfin sleeve: no new picks (DANELFIN_NEW_BUYS_ENABLED = False); held positions ride to their hold")
        return 0
    if not config.DANELFIN_API_KEY:
        log.append("- Danelfin sleeve idle: no DANELFIN_API_KEY (free key at danelfin.com/pricing/api)")
        return 0
    try:
        day, picks = latest_ranking(today, session)
    except DanelfinError as e:
        logger.warning("Danelfin ranking not read: %s", e)
        health["danelfin"] = {"ok": False, "items": 0, "errors": [str(e)]}
        log.append("- Danelfin: ranking not readable, no picks queued this run")
        return 0
    health["danelfin"] = {"ok": True, "items": len(picks), "errors": []}
    if not picks:
        log.append(f"- Danelfin: no AI Score {config.DANELFIN_MIN_AISCORE} ranking in the last "
                   f"{config.DANELFIN_LOOKBACK_DAYS} days")
        return 0

    pending = [r for r in db.get_filings_by_status("PENDING") if r.get("signal_tier") == SLEEVE]
    room = config.DANELFIN_SLEEVE_EXPOSURE - db.get_open_exposure(SLEEVE) - len(pending) * config.DANELFIN_NOTIONAL
    slots = max(0, int(room // config.DANELFIN_NOTIONAL))
    taken = _waiting_or_held()
    new = [t for t in pick_order(picks) if t not in taken]
    queued = 0
    for ticker in new[:slots]:
        scores = picks[ticker]
        f = {"trade_uid": f"danelfin|{day}|{ticker}", "member_slug": FILER_SLUG, "member_name": FILER_NAME,
             "ticker": ticker, "action": "BUY", "amount_range": f"AI Score {int(scores.get('aiscore') or 10)}",
             "transaction_date": day, "disclosure_date": today.isoformat(), "asset_type": "Stock",
             "asset_description": f"Danelfin AI Score {int(scores.get('aiscore') or 10)} on {day}",
             "source_link": f"https://danelfin.com/stock/{ticker}", "filer_type": "danelfin",
             "filer_role": "AI stock picker", "signal_context": {"danelfin": dict(scores, ranking_date=day)}}
        if not db.record_filing(f, "PENDING", f"Danelfin AI Score {config.DANELFIN_MIN_AISCORE} pick ({day})"):
            continue  # this ticker was already queued from this ranking day
        db.set_signal_tier(f["trade_uid"], SLEEVE)
        queued += 1
    log.append(f"- Danelfin ranking {day}: {len(picks)} stock(s) at AI Score {config.DANELFIN_MIN_AISCORE}, "
               f"{len(picks) - len(new)} already held or queued, {queued} new pick(s) queued"
               + (f", {len(new) - queued} wait for room in the sleeve" if len(new) > queued else ""))
    return queued
