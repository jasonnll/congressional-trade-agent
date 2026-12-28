"""
src/portfolio.py
Read model for the dashboard's Portfolio and Pending orders panels: what each sleeve holds right now, what it is
worth, its gain/loss, and which buys and sells are queued. Reads the ledger only (no broker or network calls), so
the public static site can build it too.

Values use the shares actually filled (filled_qty) at the latest daily close the pipeline stored (last_price), and
cost uses the broker's average fill price. That differs slightly from the Performance panel, which measures the
planned notional against SPY.
"""

from __future__ import annotations

import json

from datetime import date, datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from src import config, database as db

SLEEVE_ORDER = ("STANDARD", "HIGH", "INSIDER", "DANELFIN", "LOBBYING", "REJECTED")
SHORT_LABELS = {"DANELFIN": "Danelfin"}


def _sleeve(tier: Optional[str]) -> str:
    return tier if tier in config.TIERS else "STANDARD"


def _r(n: Optional[float], digits: int = 2) -> Optional[float]:
    return None if n is None else round(n, digits)


def _pct(num: Optional[float], den: Optional[float]) -> Optional[float]:
    return round(num / den * 100, 2) if num is not None and den else None


def _days_since(ts: Optional[str], today: date) -> Optional[int]:
    if not ts:
        return None
    try:
        return (today - date.fromisoformat(str(ts)[:10])).days
    except ValueError:
        return None


def _holding(p: Dict[str, Any], today: date) -> Dict[str, Any]:
    qty = p.get("filled_qty") or 0.0
    filled = p.get("entry_price") is not None and qty > 0
    cost = qty * p["entry_price"] if filled else None
    price = p.get("last_price")
    value = qty * price if filled and price is not None else None
    gain = value - cost if value is not None and cost is not None else None
    return {
        "id": p["id"], "ticker": p["ticker"], "sleeve": _sleeve(p.get("signal_tier")),
        "filer": p.get("member_name") or p["member_slug"], "filer_type": p.get("filer_type") or "congress",
        "shares": _r(qty, 6) if filled else None, "avg_cost": p.get("entry_price"), "planned": p["notional_amount"],
        "cost": _r(cost), "price": price, "price_date": p.get("last_price_date"), "value": _r(value),
        "gain": _r(gain), "gain_pct": _pct(gain, cost), "opened_at": p["opened_at"],
        "days_held": _days_since(p.get("filled_at") or p["opened_at"], today),
        "hold_days": p.get("time_stop_days") or config.TIME_STOP_DAYS,
        "pending_exit": p.get("pending_exit_reason"), "filled": filled,
    }


def _realized(p: Dict[str, Any]) -> Optional[float]:
    """Closed position P&L from actual fills: shares sold x exit price - shares bought x entry price."""
    if p.get("exit_price") is None or p.get("entry_price") is None or not p.get("filled_qty"):
        return None
    return (p.get("exit_qty") or p["filled_qty"]) * p["exit_price"] - p["filled_qty"] * p["entry_price"]


def _signal_date(row: Dict[str, Any]) -> str:
    """Same rule as main.signal_date (disclosure date, or the catch-up date for re-queued rows), kept here with the
    standard library only: importing src.main pulls in alpaca-py, which the public site's Netlify build doesn't install."""
    ctx = row.get("signal_context")
    if isinstance(ctx, str):
        try:
            ctx = json.loads(ctx)
        except ValueError:
            ctx = None
    return (ctx.get("catchup_on") if isinstance(ctx, dict) else None) or row["disclosure_date"]


def _planned_size(row: Dict[str, Any], tier: str) -> Optional[float]:
    """The size the next buy run would use. main needs the trading libraries, which the static site build lacks."""
    try:
        from src.main import position_size
    except ImportError:
        return None
    try:
        return position_size(row, tier)
    except Exception:
        return None


def pending_buys(today: date) -> List[Dict[str, Any]]:
    rows = []
    for f in db.get_filings_by_status("PENDING"):
        tier = _sleeve(f.get("signal_tier"))
        try:
            expires = (date.fromisoformat(_signal_date(f)) + timedelta(days=config.PENDING_SIGNAL_TTL_DAYS)).isoformat()
        except (ValueError, TypeError):
            expires = None
        price = f.get("latest_price")
        warning = (f"last close ${price:,.2f} is under the ${config.MIN_SHARE_PRICE:,.0f} price floor: "
                   "likely skipped as illiquid at buy time") if price is not None and price < config.MIN_SHARE_PRICE else None
        rows.append({
            "trade_uid": f["trade_uid"], "ticker": f["ticker"], "sleeve": tier,
            "filer": f["member_name"], "filer_type": f.get("filer_type") or "congress",
            "score": f.get("confidence_score"), "amount_range": f.get("amount_range"),
            "disclosure_date": f["disclosure_date"], "approved_at": f.get("created_at"), "expires": expires,
            "planned": _planned_size(f, tier), "price": price, "price_date": f.get("latest_price_date"),
            "note": f.get("execution_note") or "waiting for the next open-market run", "warning": warning,
        })
    rows.sort(key=lambda r: (-(r["score"] or 0), r["disclosure_date"]))
    return rows


def portfolio(now: Optional[datetime] = None) -> Dict[str, Any]:
    today = (now or datetime.now(timezone.utc)).date()
    raw = db.positions_with_filings()
    open_rows = [p for p in raw if p["status"] == "OPEN"]
    holdings = [_holding(p, today) for p in open_rows]
    holdings.sort(key=lambda h: (SLEEVE_ORDER.index(h["sleeve"]), -(h["value"] or h["planned"] or 0)))

    sleeves: Dict[str, Dict[str, Any]] = {}
    for key in SLEEVE_ORDER:
        mine = [h for h in holdings if h["sleeve"] == key]
        priced = [h for h in mine if h["value"] is not None]
        closed = [p for p in raw if p["status"] == "CLOSED" and _sleeve(p.get("signal_tier")) == key]
        realized = [x for x in (_realized(p) for p in closed) if x is not None]
        cost = sum(h["cost"] for h in priced)
        value = sum(h["value"] for h in priced)
        unrealized = value - cost
        exposure = sum(p["notional_amount"] for p in open_rows if _sleeve(p.get("signal_tier")) == key)
        cap = config.SLEEVE_CAPS[key]
        sleeves[key] = {
            "label": config.SLEEVE_LABELS.get(key, key), "cap": cap, "exposure": _r(exposure),
            "room": _r(max(cap - exposure, 0)), "holdings": len(mine), "unpriced": len(mine) - len(priced),
            "cost": _r(cost), "value": _r(value), "unrealized": _r(unrealized), "unrealized_pct": _pct(unrealized, cost),
            "closed": len(closed), "realized": _r(sum(realized)), "realized_unpriced": len(closed) - len(realized),
            "total_pnl": _r(unrealized + sum(realized)),
        }
    keys = ("exposure", "cost", "value", "unrealized", "realized", "total_pnl", "cap", "room")
    # The total row leaves out the benchmark sleeves (config.COMBINED_EXCLUDED_SLEEVES, Danelfin since 2026-12-22).
    counted = {k: v for k, v in sleeves.items() if k not in config.COMBINED_EXCLUDED_SLEEVES}
    left_out = ", ".join(SHORT_LABELS.get(k, k) for k in SLEEVE_ORDER if k in config.COMBINED_EXCLUDED_SLEEVES)
    total = {k: _r(sum(s[k] for s in counted.values())) for k in keys}
    total.update(holdings=sum(s["holdings"] for s in counted.values()), closed=sum(s["closed"] for s in counted.values()),
                 unrealized_pct=_pct(total["unrealized"], total["cost"]),
                 label=f"All sleeves excl. {left_out}" if left_out else "All sleeves")

    sells = [{"id": h["id"], "ticker": h["ticker"], "sleeve": h["sleeve"], "filer": h["filer"],
              "filer_type": h["filer_type"], "shares": h["shares"], "value": h["value"], "gain": h["gain"],
              "gain_pct": h["gain_pct"], "reason": h["pending_exit"]} for h in holdings if h["pending_exit"]]
    unfilled = [{"id": h["id"], "ticker": h["ticker"], "sleeve": h["sleeve"], "filer": h["filer"],
                 "filer_type": h["filer_type"], "planned": h["planned"], "opened_at": h["opened_at"]}
                for h in holdings if not h["filled"]]
    dates = [h["price_date"] for h in holdings if h["price_date"]]
    return {"sleeves": sleeves, "total": total, "holdings": holdings,
            "pending_buys": pending_buys(today), "pending_sells": sells, "awaiting_fill": unfilled,
            "prices_as_of": max(dates) if dates else None, "ttl_days": config.PENDING_SIGNAL_TTL_DAYS}
