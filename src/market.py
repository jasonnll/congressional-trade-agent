"""
src/market.py
Market overview for the top of the dashboard: how the major US indexes and the VIX moved during the latest
trading session. Display only: no trading rule reads it.

  indexes   ETF stand-ins, priced on the free Alpaca IEX feed (the bot's plan has no index data; Alpaca's index
            endpoint answers 403): SPY = S&P 500, DIA = Dow Jones Industrial Average, QQQ = Nasdaq-100,
            IWM = Russell 2000. 5-minute bars of the latest regular session (9:30-16:00 ET); the change is
            measured from the previous session's last bar.
  VIX       Cboe's own delayed index data (cdn.cboe.com, about 15 minutes late): the quote (level, change,
            previous close) and the intraday chart. VIX has no ETF equivalent, so it is the real index.

update() runs at the end of each pipeline run (4 a day) and stores the result in meta 'market_overview', so the
public static site can show it without keys or network. overview() only reads that row (standard library only).
A source that fails is recorded in the payload's 'errors' and shown as unavailable, never as a flat market.
"""

from __future__ import annotations

import json
import logging
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from src import config, database as db

try:
    from zoneinfo import ZoneInfo
except ImportError:  # Python 3.8
    from backports.zoneinfo import ZoneInfo  # type: ignore

logger = logging.getLogger(__name__)

ET = ZoneInfo("America/New_York")
META_KEY = "market_overview"
SESSION_OPEN, SESSION_CLOSE = time(9, 30), time(16, 0)
LOOKBACK_DAYS = 7  # enough to find the previous session across a long weekend

# (symbol shown, index it stands for)
INDEX_ETFS: List[Tuple[str, str]] = [
    ("SPY", "S&P 500"),
    ("DIA", "Dow Jones"),
    ("QQQ", "Nasdaq-100"),
    ("IWM", "Russell 2000"),
]
CBOE_QUOTE_URL = "https://cdn.cboe.com/api/global/delayed_quotes/quotes/_VIX.json"
CBOE_CHART_URL = "https://cdn.cboe.com/api/global/delayed_quotes/charts/intraday/_VIX.json"
CBOE_SOURCE_URL = "https://www.cboe.com/tradable_products/vix/"

Point = Tuple[str, float]  # (HH:MM ET, price)
Bars = Dict[str, List[Tuple[datetime, float]]]  # symbol -> [(bar start, close)] ascending
BarSource = Callable[[List[str], datetime, datetime], Bars]
JsonSource = Callable[[str], Any]


# ---------------------------------------------------------------- data sources (replaceable in tests)

def alpaca_bars(symbols: List[str], start: datetime, end: datetime) -> Bars:
    """5-minute IEX bars. Raises when the keys are missing or rejected."""
    from alpaca.data.enums import DataFeed
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.requests import StockBarsRequest
    from alpaca.data.timeframe import TimeFrame, TimeFrameUnit

    if not (config.ALPACA_API_KEY and config.ALPACA_SECRET_KEY):
        raise RuntimeError("ALPACA_API_KEY / ALPACA_SECRET_KEY are not set")
    client = StockHistoricalDataClient(config.ALPACA_API_KEY, config.ALPACA_SECRET_KEY)
    req = StockBarsRequest(symbol_or_symbols=symbols, timeframe=TimeFrame(5, TimeFrameUnit.Minute),
                           start=start, end=end, feed=DataFeed.IEX)
    data = client.get_stock_bars(req).data or {}
    return {sym: [(b.timestamp, float(b.close)) for b in rows] for sym, rows in data.items()}


def http_json(url: str) -> Any:
    import requests

    r = requests.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0 (congress-mirror dashboard)",
                                               "Accept": "application/json"})
    r.raise_for_status()
    return r.json()


# ---------------------------------------------------------------- building the snapshot

def _session_points(rows: List[Tuple[datetime, float]]) -> Dict[date, List[Point]]:
    """Regular-session bars grouped by ET trading date."""
    out: Dict[date, List[Point]] = {}
    for ts, close in rows:
        local = (ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)).astimezone(ET)
        if SESSION_OPEN <= local.time() < SESSION_CLOSE:
            out.setdefault(local.date(), []).append((local.strftime("%H:%M"), close))
    return out


def _series(name: str, symbol: str, session: Optional[date], points: List[Point],
            prev_close: Optional[float], **extra: Any) -> Dict[str, Any]:
    # Fallbacks (e.g. from a quote) used only when there are no bars.
    fb = {k: extra.pop(k, None) for k in ("last", "high", "low", "as_of")}
    last = points[-1][1] if points else fb["last"]
    change = (last - prev_close) if last is not None and prev_close else None
    high = max([p for _, p in points] + ([fb["high"]] if fb["high"] is not None else [])) if points else fb["high"]
    low = min([p for _, p in points] + ([fb["low"]] if fb["low"] is not None else [])) if points else fb["low"]
    item = {
        "symbol": symbol, "name": name, "session": session.isoformat() if session else None,
        "last": round(last, 4) if last is not None else None,
        "prev_close": round(prev_close, 4) if prev_close else None,
        "change": round(change, 4) if change is not None else None,
        "change_pct": round(change / prev_close * 100, 3) if change is not None else None,
        "high": round(high, 4) if high is not None else None,
        "low": round(low, 4) if low is not None else None,
        "as_of": points[-1][0] if points else fb["as_of"],
        "points": [[t, round(p, 4)] for t, p in points],
    }
    item.update(extra)
    return item


def index_series(bars: Bars, now: datetime) -> List[Dict[str, Any]]:
    today = now.astimezone(ET).date()
    out = []
    for symbol, name in INDEX_ETFS:
        by_day = {d: pts for d, pts in _session_points(bars.get(symbol) or []).items() if d <= today}
        days = sorted(by_day)
        if not days:
            out.append(_series(name, symbol, None, [], None, proxy=True, error="no bars returned"))
            continue
        session = days[-1]
        prev_close = by_day[days[-2]][-1][1] if len(days) > 1 else None
        out.append(_series(name, symbol, session, by_day[session], prev_close, proxy=True))
    return out


def _num(v: Any) -> Optional[float]:
    try:
        f = float(v)
        return f if f == f else None  # drop NaN
    except (TypeError, ValueError):
        return None


def vix_series(quote: Any, chart: Any) -> Dict[str, Any]:
    """Parses Cboe's delayed-quote JSON. Every field is optional; anything missing just isn't shown."""
    q = (quote or {}).get("data") if isinstance(quote, dict) else None
    q = q if isinstance(q, dict) else {}
    rows = (chart or {}).get("data") if isinstance(chart, dict) else None
    by_day: Dict[date, List[Point]] = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, dict):
            continue
        price = row.get("price")
        close = _num(price.get("close") if isinstance(price, dict) else row.get("close", price))
        try:
            ts = datetime.fromisoformat(str(row.get("datetime") or row.get("date")).replace("Z", "+00:00"))
        except ValueError:
            continue
        if close is None:
            continue
        local = ts.astimezone(ET) if ts.tzinfo else ts  # Cboe's chart times are Eastern
        if SESSION_OPEN <= local.time() <= SESSION_CLOSE:
            by_day.setdefault(local.date(), []).append((local.strftime("%H:%M"), close))
    session = max(by_day) if by_day else None
    points = by_day.get(session, []) if session else []
    prev_close = _num(q.get("prev_day_close") or q.get("previous_close"))
    as_of = None
    stamp = q.get("last_trade_time") or (quote or {}).get("timestamp") if isinstance(quote, dict) else None
    if stamp:
        try:
            ts = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
            as_of = (ts.astimezone(ET) if ts.tzinfo else ts).strftime("%H:%M")
        except ValueError:
            pass
    quote_last = _num(q.get("current_price") or q.get("last"))
    if session is None and stamp:
        try:
            session = datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).date()
        except ValueError:
            pass
    item = _series("VIX", "VIX", session, points, prev_close, proxy=False, source_url=CBOE_SOURCE_URL,
                   last=quote_last, high=_num(q.get("high")), low=_num(q.get("low")), as_of=as_of)
    if quote_last is not None:  # the quote is fresher than the last chart point
        item["last"] = round(quote_last, 4)
        if prev_close:
            item["change"] = round(quote_last - prev_close, 4)
            item["change_pct"] = round((quote_last - prev_close) / prev_close * 100, 3)
        if as_of:
            item["as_of"] = as_of
    if item["last"] is None:
        item["error"] = "Cboe returned no VIX value"
    return item


def snapshot(now: Optional[datetime] = None, bars: Optional[BarSource] = None,
             fetch_json: Optional[JsonSource] = None) -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    bars, fetch_json = bars or alpaca_bars, fetch_json or http_json
    errors: Dict[str, str] = {}
    try:
        raw = bars([s for s, _ in INDEX_ETFS], now - timedelta(days=LOOKBACK_DAYS), now)
    except Exception as e:
        logger.warning("Index prices not fetched: %s", e)
        errors["indexes"] = f"{type(e).__name__}: {e}"[:200]
        raw = {}
    items = index_series(raw, now)
    if "indexes" in errors:
        for it in items:
            it["error"] = "price feed unavailable"

    quote = chart = None
    for name, url in (("vix_quote", CBOE_QUOTE_URL), ("vix_chart", CBOE_CHART_URL)):
        try:
            data = fetch_json(url)
        except Exception as e:
            logger.warning("VIX %s not fetched: %s", name, e)
            errors[name] = f"{type(e).__name__}: {e}"[:200]
            continue
        if name == "vix_quote":
            quote = data
        else:
            chart = data
    items.append(vix_series(quote, chart))
    return {"updated_at": now.isoformat(timespec="seconds"), "items": items, "errors": errors}


def update(now: datetime, log: Optional[List[str]] = None) -> Dict[str, Any]:
    snap = snapshot(now)
    db.set_meta(META_KEY, json.dumps(snap))
    if log is not None:
        shown = [f"{i['symbol']} {i['change_pct']:+.2f}%" for i in snap["items"] if i.get("change_pct") is not None]
        line = "- Market overview: " + (", ".join(shown) or "no prices")
        if snap["errors"]:
            line += f" (unavailable: {', '.join(sorted(snap['errors']))})"
        log.append(line)
    return snap


def overview() -> Dict[str, Any]:
    """The last stored snapshot (standard library only, for the dashboard and the static site)."""
    try:
        return json.loads(db.get_meta(META_KEY) or "{}") or {"items": []}
    except ValueError:
        return {"items": []}
