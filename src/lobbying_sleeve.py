"""
src/lobbying_sleeve.py
LOBBYING sleeve (2026-12-19, owner's request; the idea behind Quiver's Lobbying Spending Growth strategy): buys the
companies at the top of the Lobbying Growth report (src/lobbying_growth.py), pick for pick, to measure whether
"lobbying spend is accelerating" is worth following.

OFF BY DEFAULT (`config.LOBBYING_SLEEVE_ENABLED = False`). Turn it on only after the first "Lobbying Growth Report"
workflow run has been checked against lda.senate.gov (the Senate and USAspending parsers have never seen live data).

The slow, rate-limited Senate lookups live in the report workflow, not in the trading run: this module only reads the
committed `reports/lobbying_growth.json`. A report older than `LOBBYING_REPORT_MAX_AGE_DAYS` queues nothing, so a
stalled report workflow can never keep buying on stale data.

Picks are recorded as filer_type 'lobbying' rows, PENDING with signal_tier LOBBYING, and bought by the normal broker
phase (main._buy_one: liquidity floor, circuit breaker, cash-only, market hours, PDT and the per-order and sleeve caps
apply; the sector cap neither checks nor counts this sleeve, so it can't change the cap the others live under). Only as many picks are queued as the sleeve has room for, biggest growth first.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import date
from typing import Any, Dict, List, Optional

from src import config, database as db

logger = logging.getLogger("LOBBYING")

SLEEVE = "LOBBYING"
FILER_SLUG = "lobbying-growth"
FILER_NAME = "Lobbying growth screen"
SOURCE_LINK = "https://lda.senate.gov/filings/public/filing/search/"


def load_report(today: date, path: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """The committed report when it is readable and fresh enough, else None."""
    path = path or config.LOBBYING_REPORT_PATH
    try:
        with open(path) as fh:
            report = json.load(fh)
        generated = date.fromisoformat(report["generated"])
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if (today - generated).days > config.LOBBYING_REPORT_MAX_AGE_DAYS or generated > today:
        return None
    return report if isinstance(report.get("top"), list) else None


def _waiting_or_held() -> set:
    held = {p["ticker"] for p in db.get_all_open_positions() if p.get("signal_tier") == SLEEVE}
    pending = {r["ticker"] for r in db.get_filings_by_status("PENDING") if r.get("signal_tier") == SLEEVE}
    refused = {r["ticker"] for r in db.get_filings_by_status("SKIPPED") if r.get("filer_type") == "lobbying"}
    return held | pending | refused


def queue_picks(today: date, log: List[str], health: Optional[Dict[str, Dict[str, Any]]] = None,
                path: Optional[str] = None) -> int:
    """Queues the report's top companies that fit in the sleeve. Returns how many were queued."""
    if not config.LOBBYING_SLEEVE_ENABLED:
        return 0
    health = health if health is not None else {}
    report = load_report(today, path)
    if report is None:
        health["lobbying"] = {"ok": False, "items": 0, "errors": [
            f"no fresh Lobbying Growth report (needs reports/lobbying_growth.json generated in the last "
            f"{config.LOBBYING_REPORT_MAX_AGE_DAYS} days)"]}
        log.append("- Lobbying sleeve: no fresh report, nothing queued (run the Lobbying Growth Report workflow)")
        return 0
    health["lobbying"] = {"ok": True, "items": len(report["top"]), "errors": []}

    pending = [r for r in db.get_filings_by_status("PENDING") if r.get("signal_tier") == SLEEVE]
    room = config.LOBBYING_SLEEVE_EXPOSURE - db.get_open_exposure(SLEEVE) - len(pending) * config.LOBBYING_NOTIONAL
    slots = max(0, int(room // config.LOBBYING_NOTIONAL))
    taken = _waiting_or_held()
    picks = [e for e in report["top"] if e.get("ticker") and e["ticker"] not in taken
             and e["ticker"] not in config.INDEX_ETFS_AND_CASH]
    queued = 0
    for e in picks[:slots]:
        g = e.get("lobbying") or {}
        label = (f"Lobbying spend {g['growth_pct']:+.0f}% {g.get('prior')} to {g.get('latest')}"
                 if g.get("growth_pct") is not None else "Lobbying growth screen pick")
        f = {"trade_uid": f"lobbying|{report['generated']}|{e['ticker']}", "member_slug": FILER_SLUG,
             "member_name": FILER_NAME, "ticker": e["ticker"], "action": "BUY", "amount_range": label,
             "transaction_date": report["generated"], "disclosure_date": today.isoformat(), "asset_type": "Stock",
             "asset_description": e.get("name") or e["ticker"], "source_link": SOURCE_LINK,
             "filer_type": "lobbying", "filer_role": "Lobbying growth screen",
             "signal_context": {"lobbying_growth": dict(g, report=report["generated"])}}
        if not db.record_filing(f, "PENDING", f"Lobbying Growth report {report['generated']}: {label}"):
            continue  # already queued from this report
        db.set_signal_tier(f["trade_uid"], SLEEVE)
        queued += 1
    log.append(f"- Lobbying report {report['generated']}: {len(report['top'])} company(ies) ranked, "
               f"{len(report['top']) - len(picks)} already held or queued, {queued} new pick(s) queued"
               + (f", {len(picks) - queued} wait for room in the sleeve" if len(picks) > queued else ""))
    return queued
