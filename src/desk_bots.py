"""
src/desk_bots.py
The four trading-desk bots (2026-12-13). src/desk.py runs them in order every hour and trades what survives.

  Scout    unusual volume: each stock's volume today (pace-adjusted for the time of day) or each coin's last 24 hours
           against its own 20-day average. Pure code. Stocks: operating companies only (no ETFs or funds).
           Crypto: the top-performing established coins only (no meme coins or stablecoins).
  News     what's driving a flagged move: Alpaca's news feed (Benzinga, free with the Alpaca keys) read by Claude,
           each headline tagged Bullish / Bearish / Watch / Context. Without a key, the raw headlines.
  Charts   reads the daily bars and sets an exact entry (the current price), target (next resistance, or 3 ATR in open
           air) and stop (under recent support, kept between 1 and 2.5 ATR). Pure code, so the levels are reproducible.
  Skeptic  argues the trade from everything above and says BUY, WAIT or SKIP (Claude), judging the long-term case as
           well as the entry. It can only veto: code refuses a BUY whose reward:risk is under DESK_MIN_REWARD_RISK,
           and the desk's own limits still apply. Every DESK_REVIEW_DAYS it re-argues each open position: HOLD or SELL.

Market data and the Claude client are passed in, so tests run without network.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import asdict, dataclass
from datetime import datetime, time as dtime
from typing import Any, Dict, List, Literal, Optional, Protocol

import anthropic
from pydantic import BaseModel, Field

from src import ai_analyst, config

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    from backports.zoneinfo import ZoneInfo  # type: ignore

logger = logging.getLogger(__name__)
ET = ZoneInfo("America/New_York")
SESSION_OPEN, SESSION_MINUTES = dtime(9, 30), 390
MIN_SESSION_FRACTION = 0.25   # early in the day, pace volume as if a quarter of the session had passed (damps noise)


@dataclass
class Bar:
    t: datetime
    o: float
    h: float
    l: float
    c: float
    v: float


class MarketData(Protocol):
    def stock_candidates(self) -> List[str]: ...
    def crypto_universe(self) -> List[str]: ...
    def daily_bars(self, symbols: List[str], asset: str, days: int) -> Dict[str, List[Bar]]: ...
    def hourly_bars(self, symbols: List[str], days: int) -> Dict[str, List[Bar]]: ...
    def latest_prices(self, symbols: List[str], asset: str) -> Dict[str, float]: ...
    def news(self, symbol: str, asset: str, hours: int) -> List[Dict[str, Any]]: ...


# ------------------------------------------------------------------ Scout

@dataclass
class Flag:
    symbol: str          # order symbol: "AAPL" or "SOL/USD"
    asset: str           # "stock" | "crypto"
    rel_volume: float
    change_pct: float    # today vs the previous close (stocks) or vs 24 hours ago (crypto)
    price: float
    note: str = ""


def session_fraction(now: datetime) -> float:
    et = now.astimezone(ET)
    opened = datetime.combine(et.date(), SESSION_OPEN, tzinfo=ET)
    minutes = (et - opened).total_seconds() / 60
    return max(MIN_SESSION_FRACTION, min(1.0, minutes / SESSION_MINUTES))


def stock_rel_volume(bars: List[Bar], now: datetime) -> Optional[Flag]:
    """Today's bar against the 20 sessions before it. None when there is no bar for today or too little history."""
    if len(bars) < 11 or bars[-1].t.astimezone(ET).date() != now.astimezone(ET).date():
        return None
    today, prior = bars[-1], bars[-21:-1]
    avg = sum(b.v for b in prior) / len(prior)
    if avg <= 0:
        return None
    rel = today.v / (avg * session_fraction(now))
    prev_close = prior[-1].c
    return Flag("", "stock", round(rel, 2), round((today.c / prev_close - 1) * 100, 2) if prev_close else 0.0,
                today.c)


def crypto_rel_volume(hourly: List[Bar]) -> Optional[Flag]:
    """Last 24 hours against the average of the up to 20 24-hour windows before them."""
    if len(hourly) < 24 * 6:
        return None
    last = hourly[-24:]
    windows = [hourly[i - 24:i] for i in range(len(hourly) - 24, 23, -24)][:20]
    windows = [w for w in windows if len(w) == 24]
    avg = sum(sum(b.v for b in w) for w in windows) / len(windows) if windows else 0
    if avg <= 0:
        return None
    rel = sum(b.v for b in last) / avg
    ref = hourly[-25].c
    return Flag("", "crypto", round(rel, 2), round((last[-1].c / ref - 1) * 100, 2) if ref else 0.0, last[-1].c)


FUND_WORDS = re.compile(
    r"\b(etf|etn|etp|fund|ultrapro|ultrashort|leveraged|inverse|[2-5]x|-[1-5]x|proshares|direxion|ishares|spdr|"
    r"invesco|vanguard|wisdomtree|vaneck|graniteshares|tradr|defiance|yieldmax|roundhill|microsectors|"
    r"grayscale|bitwise|global x|first trust)\b", re.I)


def is_operating_company(name: str) -> bool:
    """A company's stock, not an ETF, ETN, fund, trust or leveraged/inverse product (Alpaca's asset name)."""
    return bool(name) and not FUND_WORDS.search(name)


def top_crypto(md: MarketData, log: List[str]) -> List[str]:
    """The DESK_CRYPTO_TOP_N established coins (DESK_CRYPTO_ALLOWLIST, tradable on Alpaca) with the best
    DESK_CRYPTO_RANK_DAYS return. Coins without enough history rank last."""
    allowed = {c.upper() for c in config.DESK_CRYPTO_ALLOWLIST}
    coins = [c for c in md.crypto_universe() if c.split("/")[0].upper() in allowed]
    bars = md.daily_bars(coins, "crypto", config.DESK_CRYPTO_RANK_DAYS + 5)
    perf: Dict[str, float] = {}
    for c in coins:
        rows = bars.get(c) or []
        if len(rows) > config.DESK_CRYPTO_RANK_DAYS // 2 and rows[0].c > 0:
            start = rows[-min(len(rows), config.DESK_CRYPTO_RANK_DAYS + 1)].c
            perf[c] = rows[-1].c / start - 1
    ranked = sorted(coins, key=lambda c: -perf.get(c, -9.0))[:config.DESK_CRYPTO_TOP_N]
    log.append("- Top crypto by " + f"{config.DESK_CRYPTO_RANK_DAYS}-day return: "
               + ", ".join(f"{c.split('/')[0]} {perf[c] * 100:+.0f}%" if c in perf else c for c in ranked))
    return ranked


def scout(md: MarketData, now: datetime, stocks_open: bool, log: List[str]) -> Dict[str, Any]:
    """Every symbol checked this run (for the dashboard's Scout tiles) and the ones flagged, biggest spike first."""
    checked: List[Flag] = []
    errors: List[str] = []
    if stocks_open:
        try:
            symbols = [s for s in md.stock_candidates() if s not in config.INDEX_ETFS_AND_CASH]
            bars = md.daily_bars(symbols, "stock", 45)
            for sym in symbols:
                rows = bars.get(sym) or []
                f = stock_rel_volume(rows, now)
                if not f or f.price < config.DESK_MIN_STOCK_PRICE:
                    continue
                avg_dollars = sum(b.v * b.c for b in rows[-21:-1]) / max(1, len(rows[-21:-1]))
                if avg_dollars < config.DESK_MIN_STOCK_DOLLAR_VOLUME:
                    continue
                f.symbol = sym
                checked.append(f)
        except Exception as e:  # one market failing must not stop the other
            errors.append(f"stocks: {type(e).__name__}: {str(e)[:160]}")
    try:
        coins = top_crypto(md, log)
        hourly = md.hourly_bars(coins, 22)
        for sym in coins:
            f = crypto_rel_volume(hourly.get(sym) or [])
            if f:
                f.symbol = sym
                checked.append(f)
    except Exception as e:
        errors.append(f"crypto: {type(e).__name__}: {str(e)[:160]}")
    flagged = sorted([f for f in checked if f.rel_volume >= config.DESK_MIN_REL_VOLUME],
                     key=lambda f: -f.rel_volume)
    for e in errors:
        log.append(f"- **SCOUT SOURCE FAILED**: {e}")
    log.append(f"- Scout checked {sum(f.asset == 'stock' for f in checked)} stocks"
               f"{'' if stocks_open else ' (market closed)'} and {sum(f.asset == 'crypto' for f in checked)} coins; "
               f"flagged {', '.join(f'{f.symbol} {f.rel_volume:.1f}x' for f in flagged[:8]) or 'nothing'}")
    return {"checked": checked, "flagged": flagged, "errors": errors}


# ------------------------------------------------------------------ Charts

def atr(bars: List[Bar], period: int = 14) -> float:
    trs = []
    for prev, b in zip(bars[-period - 1:-1], bars[-period:]):
        trs.append(max(b.h - b.l, abs(b.h - prev.c), abs(b.l - prev.c)))
    return sum(trs) / len(trs) if trs else 0.0


def chart_plan(bars: List[Bar], price: float) -> Optional[Dict[str, Any]]:
    """Entry, target and stop from daily bars. None without enough history (30 sessions)."""
    if len(bars) < 30 or price <= 0:
        return None
    a = atr(bars)
    if a <= 0:
        return None
    sma20 = sum(b.c for b in bars[-20:]) / 20
    support = min(b.l for b in bars[-10:])
    res20 = max(b.h for b in bars[-20:])
    res60 = max(b.h for b in bars[-60:])
    stop = support - 0.25 * a
    dist = min(max(price - stop, 1.0 * a), 2.5 * a)   # never tighter than 1 ATR (noise) or looser than 2.5 ATR
    stop = price - dist
    above = sorted(r for r in {res20, res60} if r >= price + a)
    if above:
        target, target_note = above[0], f"next resistance ({'20' if above[0] == res20 else '60'}-day high)"
    else:
        target, target_note = price + 3 * a, "open air above recent highs: 3 ATR"
    rr = (target - price) / dist
    return {
        "entry": _px(price), "target": _px(target), "stop": _px(stop), "atr": _px(a), "reward_risk": round(rr, 2),
        "sma20": _px(sma20), "support_10d": _px(support), "high_20d": _px(res20), "high_60d": _px(res60),
        "trend": "above" if price >= sma20 else "below",
        "pct_vs_sma20": round((price / sma20 - 1) * 100, 1),
        "change_5d_pct": round((price / bars[-6].c - 1) * 100, 1) if len(bars) > 6 and bars[-6].c else None,
        "target_note": target_note,
        "stop_note": "under 10-day support" if dist == price - (support - 0.25 * a) else "kept 1-2.5 ATR from entry",
        "recent_closes": [_px(b.c) for b in bars[-30:]],
    }


def _px(x: float) -> float:
    return round(x, 2) if x >= 1 else round(x, 6)


# ------------------------------------------------------------------ Claude helpers

_FALLBACK_MODELS = {"claude-sonnet-5-5", "claude-opus-5-5", "claude-opus-5", "claude-fable-5-1", "claude-fable-5-2"}


def _parse(client: Any, model: str, system: str, user: str, fmt: Any, max_tokens: int = 2000) -> Any:
    kwargs: Dict[str, Any] = {}
    if model in _FALLBACK_MODELS:
        kwargs = {"betas": ["server-side-fallback-2026-07-01"], "fallbacks": "default"}
    try:
        response = client.beta.messages.parse(model=model, max_tokens=max_tokens, system=system,
                                              messages=[{"role": "user", "content": user}], output_format=fmt,
                                              **kwargs)
    except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as e:
        raise ai_analyst.AnalystAuthError(f"Anthropic rejected ANTHROPIC_API_KEY (HTTP {e.status_code})") from e
    except anthropic.APIError as e:
        raise ai_analyst.AnalystUnavailable(f"{type(e).__name__}: {str(e)[:160]}") from e
    ai_analyst.record_usage(model, response)
    if getattr(response, "stop_reason", None) == "refusal" or response.parsed_output is None:
        raise ai_analyst.AnalystUnavailable(f"no structured output (stop_reason={response.stop_reason})")
    return response.parsed_output


# ------------------------------------------------------------------ News

class NewsItem(BaseModel):
    headline: str = Field(description="The headline, shortened to under 90 characters if needed.")
    time: str = Field(description="When it was published, as given (HH:MM ET or date).")
    source: str = Field(description="Kind of source: market news, on-chain, derivatives, earnings, filing, analyst...")
    tag: Literal["Bullish", "Bearish", "Watch", "Context"]


class NewsRead(BaseModel):
    driver: str = Field(description="One sentence: what is most likely driving the move, or that no news explains it.")
    items: List[NewsItem] = Field(description="Up to 4 headlines that matter most for this move, most relevant first.")


NEWS_SYSTEM = """You are the News desk on a small trading team. The Scout has flagged a stock or coin trading at unusual volume. From the headlines provided (and nothing else), say what is most likely driving the move and pick up to 4 headlines that matter, tagging each:
- Bullish: supports the price going up over the next days or weeks.
- Bearish: argues it goes down.
- Watch: could move it either way; worth monitoring (large transfers, pending decisions, rumors).
- Context: background, not a driver.
If no headline explains the move, say so plainly; volume without news is common (flows, index rebalancing, options expiry). Never invent a headline or a fact."""


def news(md: MarketData, flag: Flag, client: Optional[Any]) -> Dict[str, Any]:
    raw = md.news(flag.symbol, flag.asset, 48)[:15]
    if not raw:
        return {"driver": "No news in the last 48 hours: the volume may be flow-driven.", "items": [], "headlines": 0}
    if client is None:
        return {"driver": "Headlines not read (no Claude key).", "headlines": len(raw),
                "items": [{"headline": r["headline"][:120], "time": r.get("time", ""), "source": r.get("source", ""),
                           "tag": "Context"} for r in raw[:4]]}
    user = (f"Flagged: {flag.symbol} ({flag.asset}), {flag.rel_volume:.1f}x its usual volume, "
            f"{flag.change_pct:+.1f}% {'today' if flag.asset == 'stock' else 'in 24 hours'}.\n\nHeadlines, newest first:\n"
            + "\n".join(f"- [{r.get('time', '')}] ({r.get('source', '')}) {r['headline']}"
                        + (f" -- {r['summary'][:200]}" if r.get("summary") else "") for r in raw))
    read: NewsRead = _parse(client, config.DESK_NEWS_MODEL, NEWS_SYSTEM, user, NewsRead, 1500)
    return {"driver": read.driver, "items": [i.model_dump() for i in read.items[:4]], "headlines": len(raw)}


# ------------------------------------------------------------------ Skeptic

class SkepticCall(BaseModel):
    verdict: Literal["BUY", "WAIT", "SKIP"]
    argument: str = Field(description="One or two sentences: the strongest reason for the verdict, quoting the numbers.")
    conviction: int = Field(description="1-10: how sure you are of the verdict. When the desk budget is full, a BUY at 8+ "
                                        "sells the desk's weakest holding to make room, so reserve 8+ for clearly superior ideas.")


SKEPTIC_SYSTEM = """You are the Skeptic on a small trading desk. Your job is to argue against every trade before it happens and only let through the ones that survive. The desk is looking for long-term winners: companies (or coins) that can keep growing for years. Unusual volume is only the timing signal that brought this one to the table.

How the desk manages a position: it goes long, keeps a protective stop, and does NOT sell at the target. When the target is hit the stop trails up and the winner keeps running; every 30 days you review it again. So judge the trade on two things:
1. The long-term case: is this a business (or network) that can compound for years, with the news and the move pointing that way? A one-day pop with no lasting story is not a buy.
2. The entry: is this a sensible place to start, with a stop that won't be hit by ordinary noise? Reward:risk to the first target must be at least the desk minimum you are given.

Decide:
- BUY: a credible multi-year winner and a reasonable entry.
- WAIT: a good long-term candidate, but not here (extended far above the 20-day average, chasing a spike, news pending). The desk will look again if volume stays unusual.
- SKIP: no lasting story, speculative or low-quality, the volume is selling, the news is bearish, or the stop sits where stops get run.
Most flags should not be bought. Be specific and quote numbers. Never invent facts beyond the inputs; you may use your general knowledge of the company or project, labelled as such."""


def skeptic(flag: Flag, news_read: Dict[str, Any], plan: Dict[str, Any], client: Any,
            holding_elsewhere: bool = False) -> Dict[str, Any]:
    payload = {
        "symbol": flag.symbol, "asset": flag.asset, "scout": {"rel_volume": flag.rel_volume, "change_pct": flag.change_pct,
                                                              "price": flag.price},
        "news": {k: news_read.get(k) for k in ("driver", "items")},
        "charts": {k: v for k, v in plan.items()},
        "desk_min_reward_risk": config.DESK_MIN_REWARD_RISK,
        "review_every_days": config.DESK_REVIEW_DAYS,
    }
    call: SkepticCall = _parse(client, config.DESK_SKEPTIC_MODEL, SKEPTIC_SYSTEM, json.dumps(payload, default=str),
                               SkepticCall, 1500)
    return enforce(call.model_dump(), plan)


def enforce(call: Dict[str, Any], plan: Dict[str, Any]) -> Dict[str, Any]:
    """The Skeptic can veto, never force: a BUY under the desk's reward:risk minimum becomes SKIP."""
    if call["verdict"] == "BUY" and (plan.get("reward_risk") or 0) < config.DESK_MIN_REWARD_RISK:
        call = {**call, "verdict": "SKIP",
                "argument": f"[code] reward:risk {plan.get('reward_risk')} is under {config.DESK_MIN_REWARD_RISK}. "
                            + call["argument"]}
    return call


class ReviewCall(BaseModel):
    verdict: Literal["HOLD", "SELL"]
    argument: str = Field(description="One or two sentences: why, quoting the numbers.")


REVIEW_SYSTEM = """You are the Skeptic on a small trading desk, reviewing a position the desk already owns. The desk's goal is long-term winners that can grow for years, not quick trades, so HOLD is the default. Short-term dips, sideways stretches and a position not yet at its target are not reasons to sell, and taxes favor holding.

Say SELL only when the reason to own it is gone: the long-term story is broken (bad news that changes the business, guidance cut, thesis disproved), or it has clearly failed for months while the trend and news both point down. The protective stop already handles sudden drops, so don't sell just because it is down.

You get the original buy argument, the entry, the current price and return, a fresh chart read and recent headlines. Be specific and quote numbers. Never invent facts beyond the inputs; you may use general knowledge of the company or project, labelled as such."""


def review(pos: Dict[str, Any], price: float, plan: Optional[Dict[str, Any]], news_read: Dict[str, Any],
           original: Optional[str], client: Any) -> Dict[str, Any]:
    """HOLD or SELL for an open position (every DESK_REVIEW_DAYS). Errors propagate: the caller keeps holding."""
    entry = pos.get("entry_price") or 0
    payload = {
        "symbol": pos["symbol"], "asset": pos["asset"], "opened_at": pos["opened_at"], "entry": entry,
        "price": price, "return_pct": round((price / entry - 1) * 100, 1) if entry else None,
        "stop": pos["stop"], "target": pos["target"], "trailing_stop_active": bool(pos.get("trailing")),
        "original_buy_argument": original, "chart_now": plan, "news": {k: news_read.get(k) for k in ("driver", "items")},
    }
    call: ReviewCall = _parse(client, config.DESK_SKEPTIC_MODEL, REVIEW_SYSTEM, json.dumps(payload, default=str),
                              ReviewCall, 1200)
    return call.model_dump()


def flag_dict(f: Flag) -> Dict[str, Any]:
    return asdict(f)
