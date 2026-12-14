"""
src/desk.py
The trading desk (2026-12-13, owner's request): Scout, News, Charts and the Skeptic (src/desk_bots.py) working one
DESK sleeve of stocks and crypto, hourly around the clock.

  python -m src.desk             one desk run (the "Trading Desk" GitHub workflow runs it every hour)
  python -m src.desk --no-trade  scan and argue, but send no orders

Each run, in order:
  1. Fills: entry and exit orders are re-read until Alpaca reports them done; a dead order with no fill is CANCELLED.
  2. Exits, built to keep long-term winners (owner, 2026-12-13): a position at/below its stop is sold (stocks only
     while the market is open; PDT safeguard for stocks). Hitting the target is not a sale: the stop trails up
     (never below entry) and a new target is set. Every DESK_REVIEW_DAYS the Skeptic re-argues the position and
     only a SELL verdict exits it; HOLD is the default. No fixed holding period.
  3. Scout flags unusual volume (stocks during market hours, crypto always). The biggest DESK_MAX_IDEAS_PER_RUN spikes
     not in cooldown go to News, then Charts, then the Skeptic.
  4. A BUY is sent only if code agrees: reward:risk, sleeve cap, daily buy limit, desk loss limit, cash, not already
     held by the desk, stocks only while the market is open. When the desk budget is full, a BUY with Skeptic conviction
     DESK_ROTATION_MIN_CONVICTION+ sells the weakest holding first (desk.rotate_out). It runs independently of the other sleeves: it may buy
     a stock they hold, and each sleeve sells only its own shares.

The desk keeps its own SQLite ledger (config.DESK_DB_PATH) so its hourly commits never collide with data/ledger.db.
src/main.py reads it (held_by_symbol / holds) so the ledger-vs-broker check counts desk shares and the other sleeves
sell only their own shares of a stock the desk also holds.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from src import broker, config
from src.desk_store import (broker_symbol, execute, exposure, holds, init_db, open_positions, pnl, rows,
                            set_meta, update_position)
from src import desk_bots as bots
from src.desk_bots import Bar, Flag

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    from backports.zoneinfo import ZoneInfo  # type: ignore

logger = logging.getLogger("DESK")
ET = ZoneInfo("America/New_York")

# ------------------------------------------------------------------ market data (Alpaca; replaced in tests)

class AlpacaData:
    """Free Alpaca data: IEX stock bars and screener, crypto bars, Benzinga news. Needs the Alpaca keys."""

    def __init__(self) -> None:
        if not (config.ALPACA_API_KEY and config.ALPACA_SECRET_KEY):
            raise broker.BrokerUnavailable("ALPACA_API_KEY / ALPACA_SECRET_KEY are not set")
        self.key, self.secret = config.ALPACA_API_KEY, config.ALPACA_SECRET_KEY

    def stock_candidates(self) -> List[str]:
        from alpaca.data.historical.screener import ScreenerClient
        from alpaca.data.requests import MarketMoversRequest, MostActivesRequest

        sc = ScreenerClient(self.key, self.secret)
        out: List[str] = []
        actives = sc.get_most_actives(MostActivesRequest(top=config.DESK_STOCK_SCAN_TOP))
        out += [a.symbol for a in actives.most_actives]
        movers = sc.get_market_movers(MarketMoversRequest(top=20))
        out += [m.symbol for m in movers.gainers] + [m.symbol for m in movers.losers]
        names = self._stock_names()
        seen: Dict[str, None] = {}
        for s in out:
            # plain common-stock tickers (no warrants/units/preferreds) of operating companies, not ETFs or funds
            if s.isalpha() and s.isupper() and len(s) <= 5 and bots.is_operating_company(names.get(s, "")):
                seen.setdefault(s, None)
        return list(seen)

    def _stock_names(self) -> Dict[str, str]:
        from alpaca.trading.enums import AssetClass, AssetStatus
        from alpaca.trading.requests import GetAssetsRequest

        assets = broker.get_trading_client().get_all_assets(
            GetAssetsRequest(asset_class=AssetClass.US_EQUITY, status=AssetStatus.ACTIVE))
        return {a.symbol: str(a.name or "") for a in assets}

    def crypto_universe(self) -> List[str]:
        try:
            from alpaca.trading.enums import AssetClass, AssetStatus
            from alpaca.trading.requests import GetAssetsRequest

            assets = broker.get_trading_client().get_all_assets(
                GetAssetsRequest(asset_class=AssetClass.CRYPTO, status=AssetStatus.ACTIVE))
            coins = sorted(a.symbol for a in assets if a.tradable and str(a.symbol).endswith("/USD"))
            return coins or list(config.DESK_CRYPTO_FALLBACK)
        except Exception as e:
            logger.warning("Crypto asset list unavailable, using the fallback list: %s", e)
            return list(config.DESK_CRYPTO_FALLBACK)

    def daily_bars(self, symbols: List[str], asset: str, days: int) -> Dict[str, List[Bar]]:
        from alpaca.data.timeframe import TimeFrame

        start = datetime.now(timezone.utc) - timedelta(days=int(days * 1.6) + 5)
        return self._bars(symbols, asset, TimeFrame.Day, start)

    def hourly_bars(self, symbols: List[str], days: int) -> Dict[str, List[Bar]]:
        from alpaca.data.timeframe import TimeFrame

        return self._bars(symbols, "crypto", TimeFrame.Hour, datetime.now(timezone.utc) - timedelta(days=days))

    def _bars(self, symbols: List[str], asset: str, tf: Any, start: datetime) -> Dict[str, List[Bar]]:
        if not symbols:
            return {}
        if asset == "crypto":
            from alpaca.data.historical import CryptoHistoricalDataClient
            from alpaca.data.requests import CryptoBarsRequest

            data = CryptoHistoricalDataClient(self.key, self.secret).get_crypto_bars(
                CryptoBarsRequest(symbol_or_symbols=symbols, timeframe=tf, start=start)).data or {}
        else:
            from alpaca.data.enums import DataFeed
            from alpaca.data.historical import StockHistoricalDataClient
            from alpaca.data.requests import StockBarsRequest

            data = StockHistoricalDataClient(self.key, self.secret).get_stock_bars(
                StockBarsRequest(symbol_or_symbols=symbols, timeframe=tf, start=start, feed=DataFeed.IEX)).data or {}
        return {s: [Bar(b.timestamp, float(b.open), float(b.high), float(b.low), float(b.close), float(b.volume or 0))
                    for b in rs] for s, rs in data.items()}

    def latest_prices(self, symbols: List[str], asset: str) -> Dict[str, float]:
        if not symbols:
            return {}
        if asset == "crypto":
            from alpaca.data.historical import CryptoHistoricalDataClient
            from alpaca.data.requests import CryptoLatestTradeRequest

            data = CryptoHistoricalDataClient(self.key, self.secret).get_crypto_latest_trade(
                CryptoLatestTradeRequest(symbol_or_symbols=symbols))
        else:
            from alpaca.data.enums import DataFeed
            from alpaca.data.historical import StockHistoricalDataClient
            from alpaca.data.requests import StockLatestTradeRequest

            data = StockHistoricalDataClient(self.key, self.secret).get_stock_latest_trade(
                StockLatestTradeRequest(symbol_or_symbols=symbols, feed=DataFeed.IEX))
        return {s: float(t.price) for s, t in (data or {}).items() if t is not None and t.price}

    def news(self, symbol: str, asset: str, hours: int) -> List[Dict[str, Any]]:
        from alpaca.data.historical.news import NewsClient
        from alpaca.data.requests import NewsRequest

        res = NewsClient(self.key, self.secret).get_news(NewsRequest(
            symbols=broker_symbol(symbol), start=datetime.now(timezone.utc) - timedelta(hours=hours), limit=15,
            exclude_contentless=False))
        items = getattr(res, "data", {}).get("news", []) if not isinstance(res, dict) else res.get("news", [])
        out = []
        for n in items:
            get = (lambda k: n.get(k)) if isinstance(n, dict) else (lambda k: getattr(n, k, None))
            created = get("created_at")
            when = created.astimezone(ET).strftime("%m-%d %H:%M ET") if isinstance(created, datetime) else str(created or "")
            out.append({"headline": str(get("headline") or ""), "summary": str(get("summary") or ""),
                        "source": str(get("source") or ""), "time": when, "url": str(get("url") or "")})
        return [o for o in out if o["headline"]]


_market: Optional[bots.MarketData] = None


def set_market_data(md: Optional[bots.MarketData]) -> None:
    """Test hook."""
    global _market
    _market = md


def market_data() -> bots.MarketData:
    return _market or AlpacaData()


# ------------------------------------------------------------------ orders

def buy(symbol: str, asset: str, uid: str, notional: float) -> broker.OrderResult:
    """Guarded notional market buy. Stocks: DAY order (market must be open). Crypto: GTC (24/7)."""
    from alpaca.common.exceptions import APIError
    from alpaca.trading.enums import OrderSide, TimeInForce
    from alpaca.trading.requests import MarketOrderRequest

    if notional <= 0 or notional > config.MAX_NOTIONAL_PER_TRADE:
        return broker.OrderResult(False, reason=f"order size ${notional:.2f} outside the "
                                                f"${config.MAX_NOTIONAL_PER_TRADE:.2f} per-trade cap")
    if exposure() + notional > config.DESK_SLEEVE_EXPOSURE:
        return broker.OrderResult(False, reason=f"desk cap: ${exposure():,.2f} open + ${notional:.2f} > "
                                                f"${config.DESK_SLEEVE_EXPOSURE:,.2f}", retryable=True)
    client = broker.get_trading_client()
    try:
        acct = broker.get_account_snapshot()
        cash_power = min(acct["cash"], acct["non_marginable_buying_power"])  # cash only, never margin
        if cash_power < notional:
            return broker.OrderResult(False, reason=f"insufficient cash (${cash_power:.2f})", retryable=True)
        asset_info = broker.with_retry(lambda: client.get_asset(broker_symbol(symbol)), "asset")  # "SOLUSD": a slash breaks the URL
        if not asset_info.tradable or (asset == "stock" and not asset_info.fractionable):
            return broker.OrderResult(False, reason=f"{symbol} not tradable/fractionable on Alpaca")
        req = MarketOrderRequest(symbol=symbol, notional=round(notional, 2), side=OrderSide.BUY,
                                 time_in_force=TimeInForce.GTC if asset == "crypto" else TimeInForce.DAY,
                                 client_order_id=broker.client_order_id("desk|" + uid, "buy"))
        order = broker.with_retry(lambda: client.submit_order(order_data=req), "submit buy")
        logger.info("Desk BUY %s $%.2f, order %s", symbol, notional, order.id)
        return broker.OrderResult(True, order_id=str(order.id), notional=notional)
    except APIError as e:
        code = broker._status(e)
        if code == 422 and "client_order_id" in str(e).lower():
            return broker._existing_buy(client, symbol, "desk|" + uid, notional)
        return broker.OrderResult(False, reason=broker.describe_error(e), retryable=code in (429, None) or (code or 0) >= 500)
    except broker.BrokerUnavailable:
        raise
    except Exception as e:
        return broker.OrderResult(False, reason=f"unexpected error: {type(e).__name__}: {str(e)[:160]}", retryable=True)


def sell(pos: Dict[str, Any]) -> broker.OrderResult:
    """Sells this position's own quantity (never more than Alpaca holds), so other sleeves' shares are untouched."""
    from alpaca.common.exceptions import APIError
    from alpaca.trading.enums import OrderSide, TimeInForce
    from alpaca.trading.requests import MarketOrderRequest

    client = broker.get_trading_client()
    try:
        try:
            held = float(broker.with_retry(lambda: client.get_open_position(pos["broker_symbol"]), "position").qty or 0)
        except APIError as e:
            if broker._status(e) == 404 or "position does not exist" in str(e).lower():
                return broker.OrderResult(True, order_id="MANUAL_CLOSE", reason="no broker position")
            raise
        qty = min(float(pos["qty"] or 0), held)
        qty = int(qty * 1e9) / 1e9  # round down to Alpaca's 9 decimals
        if qty <= 0:
            return broker.OrderResult(True, order_id="MANUAL_CLOSE", reason="no broker position")
        req = MarketOrderRequest(symbol=pos["symbol"], qty=qty, side=OrderSide.SELL,
                                 time_in_force=TimeInForce.GTC if pos["asset"] == "crypto" else TimeInForce.DAY,
                                 client_order_id=broker.client_order_id("desk|" + pos["idea_uid"], "sell"))
        order = broker.with_retry(lambda: client.submit_order(order_data=req), "submit sell")
        return broker.OrderResult(True, order_id=str(order.id), filled_qty=qty)
    except broker.BrokerUnavailable:
        raise
    except APIError as e:
        return broker.OrderResult(False, reason=broker.describe_error(e), retryable=True)
    except Exception as e:
        return broker.OrderResult(False, reason=f"unexpected error: {type(e).__name__}: {str(e)[:160]}", retryable=True)


# ------------------------------------------------------------------ the run

def reconcile(log: List[str]) -> None:
    for p in rows("SELECT * FROM desk_positions WHERE status = 'OPEN' AND COALESCE(fill_final, 0) = 0"):
        try:
            order = broker.with_retry(lambda: broker.get_trading_client().get_order_by_id(p["entry_order_id"]), "order")
        except broker.BrokerUnavailable:
            raise
        except Exception as e:
            log.append(f"  - *Fill not read*: {p['symbol']} ({type(e).__name__})")
            continue
        if not broker.fill_is_final(order):
            continue
        qty, price = float(order.filled_qty or 0), float(order.filled_avg_price or 0)
        if qty <= 0 or price <= 0:
            update_position(p["id"], status="CANCELLED", fill_final=1, closed_at=_now_iso(),
                            exit_reason=f"ENTRY_{broker._order_status(order).upper()}")
            log.append(f"- **DESK BUY CANCELLED**: {p['symbol']} (order {broker._order_status(order)}, nothing filled)")
            continue
        if p["asset"] == "crypto":  # Alpaca takes the crypto fee out of the coins received: record what is held
            try:
                held = float(broker.get_trading_client().get_open_position(p["broker_symbol"]).qty or 0)
                if 0 < held < qty:
                    qty = held
            except Exception:
                pass
        update_position(p["id"], qty=qty, entry_price=price, fill_final=1)
        log.append(f"- Desk fill: {p['symbol']} {qty:g} @ {price:g}")
    for p in rows("SELECT * FROM desk_positions WHERE status = 'CLOSED' AND exit_order_id IS NOT NULL "
                  "AND exit_order_id != 'MANUAL_CLOSE' AND COALESCE(exit_fill_final, 0) = 0"):
        try:
            fill = broker.get_order_fill(p["exit_order_id"])
        except broker.BrokerUnavailable:
            raise
        except Exception:
            continue
        if fill:
            update_position(p["id"], exit_price=fill["price"], exit_fill_final=1)


def check_exits(md: bots.MarketData, now: datetime, stocks_open: bool, trade: bool, log: List[str]) -> int:
    """Stops sell; targets don't: a winner's stop trails up and it keeps running (owner, 2026-12-13)."""
    held = [p for p in open_positions() if p["fill_final"]]
    prices: Dict[str, float] = {}
    for asset in ("stock", "crypto"):
        syms = [p["symbol"] for p in held if p["asset"] == asset]
        try:
            prices.update(md.latest_prices(syms, asset))
        except Exception as e:
            log.append(f"- **DESK PRICES FAILED** ({asset}): {type(e).__name__}: {str(e)[:120]}")
    for p in held:
        price = prices.get(p["symbol"])
        if not price:
            continue
        fields: Dict[str, Any] = {"last_price": price, "last_price_at": now.isoformat(timespec="seconds")}
        high = max(p["high_water"] or p["entry_price"], price)
        fields["high_water"] = high
        atr = p["atr"] or 0
        if price >= p["target"] and atr > 0:
            # Target hit: keep the winner, lock in gains with a trailing stop, set the next target.
            new_stop = max(p["stop"], p["entry_price"], high - config.DESK_TRAIL_ATR * atr)
            fields.update(trailing=1, stop=bots._px(new_stop), target=bots._px(price + 3 * atr))
            log.append(f"- **DESK TARGET HIT, HOLDING**: {p['symbol']} at {price:g} (target {p['target']:g}); "
                       f"stop raised to {fields['stop']:g}, next target {fields['target']:g}")
        elif p["trailing"] and atr > 0:
            new_stop = max(p["stop"], high - config.DESK_TRAIL_ATR * atr)
            if new_stop > p["stop"]:
                fields["stop"] = bots._px(new_stop)
        update_position(p["id"], **fields)
        if not p["pending_exit_reason"] and price <= fields.get("stop", p["stop"]):
            reason = "TRAILING_STOP" if p["trailing"] else "STOP"
            update_position(p["id"], pending_exit_reason=reason)
            log.append(f"- **DESK EXIT QUEUED ({reason})**: {p['symbol']} at {price:g} (stop {fields.get('stop', p['stop']):g})")
    return execute_exits(now, stocks_open, trade, prices, log)


def execute_exits(now: datetime, stocks_open: bool, trade: bool, prices: Dict[str, float], log: List[str]) -> int:
    if not trade:
        return 0
    equity = None
    sold = 0
    for p in [p for p in open_positions() if p["pending_exit_reason"]]:
        reason, price = p["pending_exit_reason"], prices.get(p["symbol"]) or p["last_price"]
        if p["asset"] == "stock":
            if not stocks_open:
                continue
            if equity is None:
                equity = broker.get_account_snapshot()["equity"]
            opened_et = datetime.fromisoformat(p["opened_at"]).astimezone(ET).date()
            if equity < config.PDT_EQUITY_THRESHOLD and opened_et == now.astimezone(ET).date():
                log.append(f"  - *Desk exit deferred (PDT safeguard, opened today)*: {p['symbol']}")
                continue
        res = sell(p)
        if not res.ok:
            log.append(f"  - *Desk exit failed, will retry*: {p['symbol']} ({res.reason})")
            continue
        update_position(p["id"], status="CLOSED", exit_reason=reason, exit_order_id=res.order_id,
                        closed_at=now.isoformat(timespec="seconds"),
                        exit_price=price if res.order_id == "MANUAL_CLOSE" else None,
                        exit_fill_final=1 if res.order_id == "MANUAL_CLOSE" else 0)
        sold += 1
        log.append(f"- **DESK EXIT ({reason})**: {p['symbol']} {p['qty']:g} @ ~{price or '?'}")
    return sold


def review_positions(md: bots.MarketData, now: datetime, client: Optional[Any], log: List[str]) -> int:
    """Every DESK_REVIEW_DAYS the Skeptic re-argues each open position. HOLD is the default: no key, an error or an
    unclear answer keeps the position; only a SELL queues an exit. Returns reviews done."""
    due = [p for p in open_positions() if p["fill_final"] and not p["pending_exit_reason"] and p["next_review_at"]
           and datetime.fromisoformat(p["next_review_at"]) <= now]
    due = sorted(due, key=lambda p: p["next_review_at"])[:config.DESK_MAX_REVIEWS_PER_RUN]
    done = 0
    for p in due:
        nxt = (now + timedelta(days=config.DESK_REVIEW_DAYS)).isoformat(timespec="seconds")
        if client is None:
            update_position(p["id"], next_review_at=nxt)
            log.append(f"- Desk review skipped (no Claude key), holding {p['symbol']}")
            continue
        price = p["last_price"] or p["entry_price"]
        try:
            bars = md.daily_bars([p["symbol"]], p["asset"], 90).get(p["symbol"]) or []
            plan = bots.chart_plan(bars, price)
        except Exception:
            plan = None
        try:
            read = bots.news(md, Flag(p["symbol"], p["asset"], 0.0, 0.0, price), client)
        except Exception as e:
            read = {"driver": f"News unavailable ({type(e).__name__}).", "items": []}
        idea = rows("SELECT argument FROM desk_ideas WHERE uid = ?", (p["idea_uid"],))
        try:
            call = bots.review(p, price, plan, read, idea[0]["argument"] if idea else None, client)
        except Exception as e:
            log.append(f"- Desk review failed for {p['symbol']} ({type(e).__name__}); holding, retry next run")
            continue
        done += 1
        fields: Dict[str, Any] = {"next_review_at": nxt, "review_json": json.dumps(
            {"at": now.isoformat(timespec="seconds"), **call, "price": price})}
        if call["verdict"] == "SELL":
            fields["pending_exit_reason"] = "REVIEW_SELL"
        update_position(p["id"], **fields)
        log.append(f"- **DESK REVIEW {p['symbol']}: {call['verdict']}**: {call['argument']}")
    return done


def rotations_today(now: datetime) -> int:
    start = datetime.combine(now.astimezone(ET).date(), datetime.min.time(), tzinfo=ET).astimezone(timezone.utc)
    return len(rows("SELECT id FROM desk_positions WHERE exit_reason = 'ROTATED_OUT' AND closed_at >= ?",
                    (start.isoformat(timespec="seconds"),)))


def weakest_position(now: datetime, stocks_open: bool) -> Optional[Dict[str, Any]]:
    """The holding to give up for a stronger idea: lowest return among filled positions held
    DESK_ROTATION_MIN_HELD_DAYS+, not a running winner (trailing stop), no exit queued, sellable now."""
    cutoff = now - timedelta(days=config.DESK_ROTATION_MIN_HELD_DAYS)
    candidates = []
    for p in open_positions():
        if (not p["fill_final"] or p["trailing"] or p["pending_exit_reason"] or not p["entry_price"]
                or datetime.fromisoformat(p["opened_at"]) > cutoff or (p["asset"] == "stock" and not stocks_open)):
            continue
        price = p["last_price"] or p["entry_price"]
        candidates.append((price / p["entry_price"] - 1, p))
    return min(candidates, key=lambda c: c[0])[1] if candidates else None


def rotate_out(flag: Flag, conviction: int, now: datetime, stocks_open: bool, log: List[str]) -> bool:
    """Full desk: sell the weakest holding to make room for a high-conviction BUY. True when room was made."""
    if rotations_today(now) >= config.DESK_MAX_ROTATIONS_PER_DAY:
        log.append(f"  - *Desk rotation skipped*: daily limit of {config.DESK_MAX_ROTATIONS_PER_DAY} reached")
        return False
    weak = weakest_position(now, stocks_open)
    if not weak:
        log.append(f"  - *Desk rotation skipped*: no holding is {config.DESK_ROTATION_MIN_HELD_DAYS}+ days old, "
                   "lagging and sellable now")
        return False
    res = sell(weak)
    if not res.ok:
        log.append(f"  - *Desk rotation sell failed*: {weak['symbol']} ({res.reason})")
        return False
    price = weak["last_price"] or weak["entry_price"]
    update_position(weak["id"], status="CLOSED", exit_reason="ROTATED_OUT", exit_order_id=res.order_id,
                    closed_at=now.isoformat(timespec="seconds"),
                    exit_price=price if res.order_id == "MANUAL_CLOSE" else None,
                    exit_fill_final=1 if res.order_id == "MANUAL_CLOSE" else 0)
    log.append(f"- **DESK EXIT (ROTATED_OUT)**: {weak['symbol']} ({(price / weak['entry_price'] - 1) * 100:+.1f}%) "
               f"to make room for {flag.symbol} (Skeptic conviction {conviction})")
    return True


def in_cooldown(symbol: str, now: datetime) -> bool:
    last = rows("SELECT verdict, flagged_at FROM desk_ideas WHERE symbol = ? ORDER BY id DESC LIMIT 1", (symbol,))
    if not last:
        return False
    hours = config.DESK_COOLDOWN_HOURS.get(last[0]["verdict"] or "BLOCKED", 6)
    return now - datetime.fromisoformat(last[0]["flagged_at"]) < timedelta(hours=hours)


def buys_today(now: datetime) -> int:
    start = datetime.combine(now.astimezone(ET).date(), datetime.min.time(), tzinfo=ET).astimezone(timezone.utc)
    return len(rows("SELECT id FROM desk_positions WHERE opened_at >= ?", (start.isoformat(timespec="seconds"),)))


def buy_block(flag: Flag, now: datetime, stocks_open: bool) -> Optional[str]:
    """Why code won't buy this BUY call, or None."""
    if holds(flag.symbol):
        return "desk already holds it"
    if flag.asset == "stock" and not stocks_open:
        return "market closed"
    if buys_today(now) >= config.DESK_MAX_BUYS_PER_DAY:
        return f"daily limit of {config.DESK_MAX_BUYS_PER_DAY} desk buys reached"
    loss = pnl()["total"]
    if loss <= -config.DESK_MAX_LOSS:
        return f"desk loss limit: P&L ${loss:,.0f} (pauses at -${config.DESK_MAX_LOSS:,.0f})"
    return None


def argue(md: bots.MarketData, flags: List[Flag], now: datetime, stocks_open: bool, trade: bool,
          client: Optional[Any], log: List[str]) -> int:
    """News, Charts and the Skeptic on the biggest fresh flags; buys what survives. Returns buys sent."""
    fresh = [f for f in flags if not in_cooldown(f.symbol, now) and not holds(f.symbol)]
    fresh = fresh[:config.DESK_MAX_IDEAS_PER_RUN]
    if not fresh:
        return 0
    daily: Dict[str, List[Bar]] = {}
    for asset in ("stock", "crypto"):
        syms = [f.symbol for f in fresh if f.asset == asset]
        if syms:
            try:
                daily.update(md.daily_bars(syms, asset, 90))
            except Exception as e:
                log.append(f"- **CHARTS DATA FAILED** ({asset}): {type(e).__name__}: {str(e)[:120]}")
    bought = 0
    for f in fresh:
        uid = f"{f.symbol}|{now.isoformat(timespec='minutes')}"
        idea: Dict[str, Any] = {"uid": uid, "symbol": f.symbol, "asset": f.asset,
                                "flagged_at": now.isoformat(timespec="seconds"), "rel_volume": f.rel_volume,
                                "change_pct": f.change_pct, "price": f.price, "rules_version": config.RULES_VERSION,
                                "action": "NONE"}
        plan = bots.chart_plan(daily.get(f.symbol) or [], f.price)
        idea["plan_json"] = json.dumps(plan) if plan else None
        if not plan:
            idea.update(verdict="BLOCKED", argument="Charts: not enough daily history for a plan.")
        elif client is None:
            idea.update(verdict="BLOCKED", argument="Skeptic unavailable (no Claude key): nothing is bought unargued.")
        else:
            try:
                read = bots.news(md, f, client)
            except Exception as e:  # News failing doesn't block the argument; the Skeptic is told
                read = {"driver": f"News unavailable ({type(e).__name__}).", "items": []}
            idea["news_json"] = json.dumps(read)
            try:
                call = bots.skeptic(f, read, plan, client)
                idea.update(verdict=call["verdict"], argument=call["argument"], conviction=call["conviction"])
            except Exception as e:
                idea.update(verdict="BLOCKED", argument=f"Skeptic unavailable: {type(e).__name__}: {str(e)[:120]}")
        if idea["verdict"] == "BUY":
            block = buy_block(f, now, stocks_open) or (None if trade else "--no-trade run")
            if block:
                idea.update(action="NOT_BOUGHT", action_note=block)
            else:
                size = min(config.DESK_NOTIONAL, config.MAX_NOTIONAL_PER_TRADE)
                res = buy(f.symbol, f.asset, uid, size)
                if (not res.ok and res.reason.startswith("desk cap")
                        and (idea.get("conviction") or 0) >= config.DESK_ROTATION_MIN_CONVICTION
                        and rotate_out(f, idea["conviction"], now, stocks_open, log)):
                    res = buy(f.symbol, f.asset, uid, size)
                if res.ok:
                    execute("INSERT INTO desk_positions (idea_uid, symbol, broker_symbol, asset, entry_order_id, "
                            "notional, target, stop, reward_risk, atr, opened_at, next_review_at, rules_version) "
                            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (uid, f.symbol, broker_symbol(f.symbol), f.asset, res.order_id, res.notional,
                             plan["target"], plan["stop"], plan["reward_risk"], plan["atr"],
                             now.isoformat(timespec="seconds"),
                             (now + timedelta(days=config.DESK_REVIEW_DAYS)).isoformat(timespec="seconds"),
                             config.RULES_VERSION))
                    idea.update(action="BOUGHT", action_note=f"${res.notional:.2f} order {res.order_id}")
                    bought += 1
                else:
                    idea.update(action="NOT_BOUGHT", action_note=res.reason)
        cols = ", ".join(idea)
        execute(f"INSERT OR IGNORE INTO desk_ideas ({cols}) VALUES ({', '.join('?' * len(idea))})",
                tuple(idea.values()))
        p = plan or {}
        log.append(f"- **{f.symbol}** {f.rel_volume:.1f}x vol, {f.change_pct:+.1f}% | News: "
                   f"{(json.loads(idea['news_json'])['driver'] if idea.get('news_json') else '-')} | Charts: "
                   + (f"entry {p['entry']:g}, target {p['target']:g}, stop {p['stop']:g}, R:R {p['reward_risk']}"
                      if p else "no plan")
                   + f" | Skeptic: **{idea['verdict']}**: {idea['argument']}"
                   + (f" | {idea['action']}: {idea.get('action_note')}" if idea["action"] != "NONE" else ""))
    return bought


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _claude() -> Optional[Any]:
    if not config.ANTHROPIC_API_KEY:
        return None
    import anthropic

    return anthropic.Anthropic(api_key=config.ANTHROPIC_API_KEY, max_retries=4)


def run(trade: bool = True, now: Optional[datetime] = None, client: Optional[Any] = "auto") -> Dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    init_db()
    from src import ai_analyst

    ai_analyst.USAGE.clear()
    log: List[str] = [f"- Rules version {config.RULES_VERSION}"]
    stats: Dict[str, Any] = {"flagged": 0, "argued": 0, "bought": 0, "sold": 0}
    if not config.DESK_ENABLED:
        log.append("- Desk disabled (DESK_ENABLED=false).")
        write_journal(log, stats, now)
        return stats
    try:
        stocks_open = broker.is_market_open()
    except broker.BrokerUnavailable as e:
        log.append(f"- **BROKER UNAVAILABLE**: {e}. Crypto scan only, no orders.")
        stocks_open, trade = False, False
    try:
        md = market_data()
    except broker.BrokerUnavailable as e:
        log.append(f"- **DESK IDLE**: no market data ({e}).")
        write_journal(log, stats, now)
        return stats
    if trade:
        try:
            reconcile(log)
        except broker.BrokerUnavailable as e:
            log.append(f"- **BROKER UNAVAILABLE**: {e}. No orders this run.")
            trade = False
    ai = _claude() if client == "auto" else client
    stats["sold"] = check_exits(md, now, stocks_open, trade, log)
    if review_positions(md, now, ai, log):
        stats["sold"] += execute_exits(now, stocks_open, trade, {}, log)
    scan = bots.scout(md, now, stocks_open, log)
    stats["flagged"] = len(scan["flagged"])
    checked = sorted(scan["checked"], key=lambda f: -f.rel_volume)[:40]
    execute("INSERT INTO desk_runs (ran_at, stocks_open, checked_json, flagged_json, errors_json) VALUES (?, ?, ?, ?, ?)",
            (now.isoformat(timespec="seconds"), int(stocks_open), json.dumps([bots.flag_dict(f) for f in checked]),
             json.dumps([bots.flag_dict(f) for f in scan["flagged"]]), json.dumps(scan["errors"])))
    execute("DELETE FROM desk_runs WHERE id NOT IN (SELECT id FROM desk_runs ORDER BY id DESC LIMIT 500)")
    before = len(rows("SELECT id FROM desk_ideas"))
    stats["bought"] = argue(md, scan["flagged"], now, stocks_open, trade, ai, log)
    stats["argued"] = len(rows("SELECT id FROM desk_ideas")) - before
    p = pnl()
    log.append(f"- Desk: {len(open_positions())} open, ${exposure():,.2f} of ${config.DESK_SLEEVE_EXPOSURE:,.0f} used; "
               f"P&L ${p['total']:+,.2f} (realized ${p['realized']:+,.2f}, open ${p['open']:+,.2f})")
    log.append(f"- **AI usage this run**: {ai_analyst.usage_line()}")
    set_meta("last_run", json.dumps({"at": now.isoformat(timespec="seconds"), "stats": stats,
                                     "stocks_open": stocks_open, "errors": scan["errors"]}))
    write_journal(log, stats, now)
    return stats


JOURNAL_KEEP_RUNS = 300


def write_journal(log: List[str], stats: Dict[str, Any], now: datetime) -> None:
    path = Path(config.DESK_JOURNAL_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = (f"# Desk run - {now.strftime('%Y-%m-%d %H:%M UTC')} ({'PAPER' if config.ALPACA_PAPER else 'LIVE'})\n"
             f"Flagged {stats.get('flagged', 0)}, argued {stats.get('argued', 0)}, bought {stats.get('bought', 0)}, "
             f"sold {stats.get('sold', 0)}\n\n" + "\n".join(log) + "\n")
    old = path.read_text().split("\n---\n") if path.exists() else []
    old = [e for e in old if e.strip()][-(JOURNAL_KEEP_RUNS - 1):]
    path.write_text("\n---\n".join(old + [entry]) + "\n---\n")


def main() -> None:
    logging.basicConfig(level=logging.INFO, format=config.LOG_FORMAT)
    parser = argparse.ArgumentParser(description="Trading desk: Scout, News, Charts, Skeptic")
    parser.add_argument("--no-trade", action="store_true", help="scan and argue, send no orders")
    args = parser.parse_args()
    stats = run(trade=not args.no_trade)
    logger.info("Desk run complete: %s", stats)
    out = os.getenv("GITHUB_OUTPUT")
    if out:  # the workflow rebuilds the public dashboard only when the desk traded
        with open(out, "a") as fh:
            fh.write(f"traded={'true' if stats.get('bought') or stats.get('sold') else 'false'}\n")


if __name__ == "__main__":
    main()
