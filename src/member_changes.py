"""
src/member_changes.py
New and outgoing members of Congress, for the dashboard and the trade journal. Read-only reporting: it changes no
trading rule and never blocks a run.

  new       current members whose stint in their chamber began within config.NEW_MEMBER_WINDOW_DAYS
            (legislators list, house_clerk.load_legislators, field "since")
  outgoing  members in meta.member_history (kept config.OUTGOING_MEMBER_MONITOR_DAYS after they leave) who are
            no longer on the current list

For each: the trades they have disclosed since joining (new) or since they were last on the list (outgoing), and
any open mirror positions copied from them. Outgoing members stop filing trade reports once they leave, so a
position mirrored from one usually rides to its holding period.

Uses the ledger only (standard library + config), like src/summary.py, so the public static site can show it.
"""

from __future__ import annotations

import json
from datetime import date, timedelta
from typing import Any, Dict, List, Optional

from src import config, database as db

MAX_TRADES_LISTED = 8


def _current_members() -> Optional[Dict[str, Dict[str, Any]]]:
    """{slug: member} from the cached legislators list, or None when it has never been loaded."""
    cached = db.get_meta("legislators_v2")
    if not cached:
        return None
    try:
        members = json.loads(cached).get("members") or {}
    except ValueError:
        return None
    return {m["slug"]: m for m in members.values() if m.get("slug")}


def _activity(slug: str, since: Optional[str]) -> Dict[str, Any]:
    params: tuple = (slug, since or "0000-00-00")
    trades = db._rows(
        "SELECT ticker, action, amount_range, transaction_date, disclosure_date, execution_status "
        "FROM processed_filings WHERE filer_type = 'congress' AND member_slug = ? AND disclosure_date >= ? "
        "ORDER BY disclosure_date DESC, created_at DESC", params)
    positions = db._rows(
        "SELECT ticker, signal_tier, notional_amount, opened_at, time_stop_days, pending_exit_reason "
        "FROM active_positions WHERE status = 'OPEN' AND member_slug = ? ORDER BY opened_at", (slug,))
    return {"buys": sum(1 for t in trades if t["action"] == "BUY"),
            "sells": sum(1 for t in trades if t["action"] == "SELL"),
            "trades": trades[:MAX_TRADES_LISTED],
            "open_positions": positions}


def _who(m: Dict[str, Any]) -> Dict[str, Any]:
    district = m.get("district")
    seat = f"{m.get('state') or ''}-{int(district):02d}" if m.get("chamber") == "House" and district is not None \
        else (m.get("state") or "")
    return {"slug": m["slug"], "name": m.get("name") or m["slug"], "party": m.get("party"),
            "chamber": m.get("chamber"), "seat": seat}


def member_changes(today: Optional[date] = None) -> Dict[str, Any]:
    today = today or date.today()
    current = _current_members()
    out: Dict[str, Any] = {"new_window_days": config.NEW_MEMBER_WINDOW_DAYS,
                           "outgoing_window_days": config.OUTGOING_MEMBER_MONITOR_DAYS,
                           "available": current is not None, "new": [], "outgoing": []}
    if current is None:
        return out
    cutoff = (today - timedelta(days=config.NEW_MEMBER_WINDOW_DAYS)).isoformat()
    for m in current.values():
        since = m.get("since")
        if since and cutoff <= since <= today.isoformat():
            out["new"].append({**_who(m), "since": since, **_activity(m["slug"], since)})
    history = json.loads(db.get_meta("member_history") or "{}")
    for slug, m in history.items():
        if slug in current:
            continue
        last_seen = m.get("last_seen")
        out["outgoing"].append({**_who({**m, "slug": slug}), "last_seen": last_seen, **_activity(slug, last_seen)})
    out["new"].sort(key=lambda r: (r["since"], r["name"]), reverse=True)
    out["outgoing"].sort(key=lambda r: (r["last_seen"] or "", r["name"]), reverse=True)
    return out


def journal_line(changes: Dict[str, Any]) -> Optional[str]:
    """One journal line when there is anything to report, else None."""
    if not changes.get("new") and not changes.get("outgoing"):
        return None

    def names(rows: List[Dict[str, Any]], date_key: str) -> str:
        when = "since" if date_key == "since" else "last listed"
        shown = [f"{r['name']} ({r.get('party') or '?'}-{r['seat']}, {when} {r[date_key]}; "
                 f"{r['buys']} buys / {r['sells']} sells filed)" for r in rows[:10]]
        more = f" and {len(rows) - 10} more" if len(rows) > 10 else ""
        return "; ".join(shown) + more

    parts = []
    if changes["new"]:
        parts.append(f"{len(changes['new'])} new: {names(changes['new'], 'since')}")
    if changes["outgoing"]:
        parts.append(f"{len(changes['outgoing'])} outgoing: {names(changes['outgoing'], 'last_seen')}")
    held = [f"{p['ticker']} ({r['name']})" for r in changes["outgoing"] for p in r["open_positions"]]
    if held:
        parts.append(f"open positions mirrored from outgoing members: {', '.join(held)}")
    return f"- **Member changes**: {' | '.join(parts)}"
