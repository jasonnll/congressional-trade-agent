"""
src/backtest.py
Replays every Congress buy in the ledger through the bot's rules and measures what mirroring it would have
returned against the same dollars in SPY over the same dates.

  python -m src.backtest            writes reports/backtest.md and reports/backtest.json

How a trade is simulated:
  entry   first daily close AFTER the disclosure date (the bot can only act once a filing is public)
  exit    the earlier of: the holding period, or the first close after the same member discloses a full,
          non-batch sale of the stock (the bot's exit rule). Trades still inside their hold are marked to the
          latest close and counted as open.
  return  exit close / entry close - 1 (split/dividend-adjusted daily closes, Alpaca IEX feed)

Limits, stated in the report: the AI score and committee match can't be replayed without re-running the model on
history, so the "current rules" set uses every deterministic rule but not the AI filter; leaders and chairs are
today's list applied to past trades; fills are daily closes, not real fills; no costs or taxes.
"""

from __future__ import annotations

import json
import logging
import statistics
from bisect import bisect_right
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from src import config, database as db, performance
from src.house_clerk import NON_DISCRETIONARY, load_leaders

logger = logging.getLogger("BACKTEST")
REPORT_DIR = Path(__file__).resolve().parent.parent / "reports"
# Equal-weight S&P 500 fund (2026-12-05): a fairer yardstick than SPY when a handful of giant companies lead the
# market, since mirrored trades spread money evenly. Reported next to the SPY numbers; SPY stays the main benchmark.
EQUAL_WEIGHT = "RSP"


def benchmark_return(closes: Dict[str, "Series"], symbol: str, start_day: str, end_day: str) -> Optional[float]:
    """Return of `symbol` from its close on/before start_day to its close on/before end_day."""
    series = closes.get(symbol)
    if not series:
        return None
    i = bisect_right(series, (start_day, float("inf"))) - 1
    j = bisect_right(series, (end_day, float("inf"))) - 1
    if i < 0 or j < 0 or series[i][1] <= 0:
        return None
    return series[j][1] / series[i][1] - 1
Series = List[Tuple[str, float]]


def _ctx(row: Dict[str, Any]) -> Dict[str, Any]:
    try:
        ctx = json.loads(row.get("signal_context") or "{}")
    except (TypeError, ValueError):
        ctx = {}
    return ctx if isinstance(ctx, dict) else {}


def _amount(row: Dict[str, Any]) -> float:
    import re
    m = re.search(r"\$([\d,]+)", str(row.get("amount_range") or ""))
    return float(m.group(1).replace(",", "")) if m else 0.0


def _lag(row: Dict[str, Any]) -> int:
    return (date.fromisoformat(row["disclosure_date"]) - date.fromisoformat(row["transaction_date"])).days


def load_trades() -> List[Dict[str, Any]]:
    """Congress stock rows from the ledger, with batch sizes and sale types attached."""
    rows = db._rows(
        "SELECT trade_uid, member_slug, member_name, ticker, action, amount_range, transaction_date, disclosure_date, "
        "owner, asset_type, signal_context FROM processed_filings WHERE filer_type = 'congress' "
        "AND transaction_date IS NOT NULL AND disclosure_date IS NOT NULL")
    per_day: Dict[Tuple[str, str], int] = {}
    for r in rows:
        per_day[(r["member_slug"], r["transaction_date"])] = per_day.get((r["member_slug"], r["transaction_date"]), 0) + 1
    out = []
    for r in rows:
        if (r.get("asset_type") or "Stock") not in ("Stock", "ST") or not r.get("ticker"):
            continue
        if r["ticker"] in config.INDEX_ETFS_AND_CASH:
            continue
        ctx = _ctx(r)
        out.append({**r, "amount": _amount(r), "lag": _lag(r),
                    "batch": per_day[(r["member_slug"], r["transaction_date"])] >= config.BATCH_FILING_MIN_TRADES,
                    "partial": "partial" in str(ctx.get("tx_code") or "").lower(),
                    "non_discretionary": bool(NON_DISCRETIONARY.search(ctx.get("description") or ""))})
    return out


def _close_after(series: Series, day: str) -> Optional[Tuple[str, float]]:
    """First close strictly after `day`."""
    i = bisect_right(series, (day, float("inf")))
    return series[i] if i < len(series) else None


def _close_on_or_before(series: Series, day: str) -> Optional[Tuple[str, float]]:
    i = bisect_right(series, (day, float("inf"))) - 1
    return series[i] if i >= 0 else None


def simulate(buy: Dict[str, Any], hold_days: int, sales: Dict[Tuple[str, str], List[Dict[str, Any]]],
             closes: Dict[str, Series], follow_sales: bool = True) -> Optional[Dict[str, Any]]:
    px, spy = closes.get(buy["ticker"]), closes.get("SPY")
    if not px or not spy:
        return None
    entry = _close_after(px, buy["disclosure_date"])
    if not entry:
        return None
    spy_entry = _close_on_or_before(spy, entry[0])
    if not spy_entry:
        return None
    hold_end = (date.fromisoformat(entry[0]) + timedelta(days=hold_days)).isoformat()
    exit_day, reason = hold_end, "time"
    if follow_sales:
        for s in sales.get((buy["member_slug"], buy["ticker"]), []):
            if entry[0] <= s["disclosure_date"] < exit_day and not s["batch"] and not s["partial"]:
                exit_day, reason = s["disclosure_date"], "member_sale"
                break
    last_day = px[-1][0]
    if exit_day > last_day:
        exit_px, still_open = px[-1], True
    else:
        exit_px = _close_after(px, exit_day) if reason == "member_sale" else _close_on_or_before(px, exit_day)
        still_open = False
    spy_exit = _close_on_or_before(spy, exit_px[0]) if exit_px else None
    if not exit_px or not spy_exit or entry[1] <= 0 or spy_entry[1] <= 0:
        return None
    ret = exit_px[1] / entry[1] - 1
    spy_ret = spy_exit[1] / spy_entry[1] - 1
    ew = benchmark_return(closes, EQUAL_WEIGHT, entry[0], exit_px[0])
    return {"ticker": buy["ticker"], "member": buy["member_slug"], "entry_date": entry[0], "exit_date": exit_px[0],
            "return": ret, "spy_return": spy_ret, "excess": ret - spy_ret, "open": still_open, "exit": reason,
            "amount": buy["amount"], "lag": buy["lag"], "ew_excess": ret - ew if ew is not None else None,
            "entry_px": entry[1], "spy_entry_px": spy_entry[1]}


def size_of(buy: Dict[str, Any], leaders: Dict[str, List[str]]) -> float:
    if buy["member_slug"] in leaders:
        return config.TIERS["HIGH"]["notional"]
    return next(s for floor, s in config.CONGRESS_SIZE_BY_AMOUNT if buy["amount"] >= floor)


def bootstrap_ci(values: List[float], n: int = 2000, seed: int = 7) -> Tuple[float, float]:
    """95% confidence interval for the mean (percentile bootstrap, fixed seed so reports are reproducible)."""
    import random
    rng = random.Random(seed)
    k = len(values)
    means = sorted(sum(rng.choice(values) for _ in range(k)) / k for _ in range(n))
    return means[int(0.025 * n)], means[int(0.975 * n) - 1]


def summarize(results: List[Dict[str, Any]], sizes: Optional[List[float]] = None) -> Dict[str, Any]:
    if not results:
        return {"trades": 0}
    excess = [r["excess"] for r in results]
    rets = [r["return"] for r in results]
    sizes = sizes or [1.0] * len(results)
    invested = sum(sizes)
    pnl = sum(s * r["return"] for s, r in zip(sizes, results))
    spy_pnl = sum(s * r["spy_return"] for s, r in zip(sizes, results))
    return {
        "trades": len(results),
        "open": sum(1 for r in results if r["open"]),
        "avg_return_pct": round(statistics.mean(rets) * 100, 2),
        "avg_spy_pct": round(statistics.mean(r["spy_return"] for r in results) * 100, 2),
        "avg_excess_pct": round(statistics.mean(excess) * 100, 2),
        "median_excess_pct": round(statistics.median(excess) * 100, 2),
        "win_rate_pct": round(100 * sum(1 for r in rets if r > 0) / len(rets)),
        "beat_spy_pct": round(100 * sum(1 for e in excess if e > 0) / len(excess)),
        "sized_return_pct": round(pnl / invested * 100, 2),
        "sized_spy_pct": round(spy_pnl / invested * 100, 2),
        "member_sale_exits": sum(1 for r in results if r["exit"] == "member_sale"),
        "excess_ci95_pct": [round(x * 100, 2) for x in bootstrap_ci(excess)] if len(excess) >= 5 else None,
        **equal_weight_stats(results),
    }


def equal_weight_stats(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Average excess over the equal-weight S&P 500 (RSP), when it was priced for every trade."""
    ew = [r["ew_excess"] for r in results if r.get("ew_excess") is not None]
    if not ew:  # RSP's price history doesn't reach the oldest trades; those are left out of this column
        return {}
    return {"avg_excess_ew_pct": round(statistics.mean(ew) * 100, 2), "ew_trades": len(ew),
            "excess_ew_ci95_pct": [round(x * 100, 2) for x in bootstrap_ci(ew)] if len(ew) >= 5 else None}


def current_rules(buy: Dict[str, Any], leaders: Dict[str, List[str]]) -> bool:
    """The deterministic entry rules (everything except the AI score and committee match)."""
    if buy["batch"] or buy["non_discretionary"] or buy["amount"] < config.CONGRESS_MIN_AMOUNT_USD:
        return False
    leader = buy["member_slug"] in leaders
    big = buy["amount"] >= config.HIGH_CONVICTION_MIN_AMOUNT_USD
    max_lag = config.TIERS["HIGH"]["max_lag_days"] if (leader or big) else config.TIERS["STANDARD"]["max_lag_days"]
    return buy["lag"] <= max_lag


def hold_for(buy: Dict[str, Any], leaders: Dict[str, List[str]]) -> int:
    leader_or_big = buy["member_slug"] in leaders or buy["amount"] >= config.HIGH_CONVICTION_MIN_AMOUNT_USD
    return config.TIERS["HIGH" if leader_or_big else "STANDARD"]["time_stop_days"]


# --- Members vs S&P 500 over time (2026-12-12, owner's request; drawn on the dashboard) -----------------------
CURVE_STAKE = 100.0          # each mirrored buy counts as $100, so lines show what copying every buy would have made
RECENT_DAYS = 365            # "last 12 months" column: buys entered within this many days of the latest close


def _month_ends(first: str, last: str) -> List[str]:
    """The last calendar day of every month from `first` to `last`, plus `last` itself."""
    out, y, m = [], int(first[:4]), int(first[5:7])
    while True:
        nxt = date(y + (m == 12), m % 12 + 1, 1)
        end = (nxt - timedelta(days=1)).isoformat()
        if end >= last:
            break
        out.append(end)
        y, m = nxt.year, nxt.month
    return out + [last]


def curve(results: List[Dict[str, Any]], closes: Dict[str, Series]) -> List[Dict[str, Any]]:
    """Month by month: dollars put in ($100 per buy entered so far), what they were worth (closed buys at their
    exit, open ones at that day's close) and what the same dollars in SPY over the same dates were worth."""
    spy = closes.get("SPY") or []
    results = [r for r in results if closes.get(r["ticker"]) and r.get("entry_px")]
    if not results or not spy:
        return []
    points = []
    for day in _month_ends(min(r["entry_date"] for r in results), spy[-1][0]):
        invested = value = spy_value = 0.0
        n = 0
        for r in results:
            if r["entry_date"] > day:
                continue
            end = min(day, r["exit_date"])
            px, sp = _close_on_or_before(closes[r["ticker"]], end), _close_on_or_before(spy, end)
            if not px or not sp:
                continue
            invested += CURVE_STAKE
            value += CURVE_STAKE * px[1] / r["entry_px"]
            spy_value += CURVE_STAKE * sp[1] / r["spy_entry_px"]
            n += 1
        if n:
            points.append({"date": day, "buys": n, "invested": round(invested, 2),
                           "pnl": round(value - invested, 2), "spy_pnl": round(spy_value - invested, 2)})
    return points


def verdict(s: Dict[str, Any]) -> str:
    """'beating' / 'lagging' when the whole 95% range of the average excess is above / below zero."""
    ci = s.get("excess_ci95_pct")
    if s.get("trades", 0) < config.TRACK_RECORD_MIN_TRADES or not ci:
        return "unproven"
    return "beating" if ci[0] > 0 else "lagging" if ci[1] < 0 else "unproven"


def recent_stats(results: List[Dict[str, Any]], last_close: str) -> Dict[str, Any]:
    cutoff = (date.fromisoformat(last_close) - timedelta(days=RECENT_DAYS)).isoformat()
    recent = [r for r in results if r["entry_date"] >= cutoff]
    if not recent:
        return {"recent_trades": 0}
    return {"recent_trades": len(recent),
            "recent_avg_excess_pct": round(statistics.mean(r["excess"] for r in recent) * 100, 2),
            "recent_beat_spy_pct": round(100 * sum(1 for r in recent if r["excess"] > 0) / len(recent))}


def run(closes: Optional[Dict[str, Series]] = None, leaders: Optional[Dict[str, List[str]]] = None,
        write: bool = True) -> Dict[str, Any]:
    db.init_db()
    trades = load_trades()
    buys = [t for t in trades if t["action"] == "BUY"]
    sales: Dict[Tuple[str, str], List[Dict[str, Any]]] = {}
    for t in sorted((t for t in trades if t["action"] == "SELL"), key=lambda t: t["disclosure_date"]):
        sales.setdefault((t["member_slug"], t["ticker"]), []).append(t)
    leaders = leaders if leaders is not None else load_leaders()
    if closes is None:
        start = date.fromisoformat(min(t["disclosure_date"] for t in buys)) - timedelta(days=7) if buys else date.today()
        closes = performance._prices().daily_closes(sorted({t["ticker"] for t in buys} | {"SPY", EQUAL_WEIGHT}), start)

    def scenario(select: Callable[[Dict[str, Any]], bool], hold: Callable[[Dict[str, Any]], int],
                 sized: bool = False, follow_sales: bool = True) -> Dict[str, Any]:
        chosen = [b for b in buys if select(b)]
        results, sizes = [], []
        for b in chosen:
            r = simulate(b, hold(b), sales, closes, follow_sales)
            if r:
                results.append(r)
                sizes.append(size_of(b, leaders) if sized else 1.0)
        out = summarize(results, sizes if sized else None)
        out["candidates"] = len(chosen)
        return out

    rules = lambda b: current_rules(b, leaders)  # noqa: E731
    min_amt = lambda b: b["amount"] >= config.CONGRESS_MIN_AMOUNT_USD and not b["non_discretionary"]  # noqa: E731
    scenarios = {
        "Current rules (sized, rule-based holds)": scenario(rules, lambda b: hold_for(b, leaders), sized=True),
        "Every Congress stock buy, 90-day hold": scenario(lambda b: not b["non_discretionary"], lambda b: 90),
        "Hold 30 days (current entry rules)": scenario(rules, lambda b: 30),
        "Hold 60 days (current entry rules)": scenario(rules, lambda b: 60),
        "Hold 90 days (current entry rules)": scenario(rules, lambda b: 90),
        "Hold 180 days (current entry rules)": scenario(rules, lambda b: 180),
        "Hold 180 days, ignore member sales": scenario(rules, lambda b: 180, follow_sales=False),
        "Leaders & committee chairs only": scenario(lambda b: rules(b) and b["member_slug"] in leaders, lambda b: 180),
        "Rank-and-file members only": scenario(lambda b: rules(b) and b["member_slug"] not in leaders, lambda b: 90),
        "Batch-filing buys only (what the filter removes)": scenario(lambda b: min_amt(b) and b["batch"], lambda b: 90),
        "$15k-$50k disclosed": scenario(lambda b: rules(b) and b["amount"] < 50_001, lambda b: 90),
        "$50k-$250k disclosed": scenario(lambda b: rules(b) and 50_001 <= b["amount"] < 250_001, lambda b: 90),
        "$250k+ disclosed": scenario(lambda b: rules(b) and b["amount"] >= 250_001, lambda b: 90),
        "Filed within 15 days": scenario(lambda b: min_amt(b) and not b["batch"] and b["lag"] <= 15, lambda b: 90),
        "Filed 16-30 days after trade": scenario(lambda b: min_amt(b) and not b["batch"] and 16 <= b["lag"] <= 30,
                                                 lambda b: 90),
        "Filed 31+ days after trade": scenario(lambda b: min_amt(b) and not b["batch"] and b["lag"] > 30, lambda b: 90),
    }
    def breakdown(key: Callable[[Dict[str, Any]], str], min_trades: int = 10) -> Dict[str, Any]:
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for b in buys:
            if rules(b):
                groups.setdefault(key(b), []).append(b)
        out = {}
        for name, members in sorted(groups.items()):
            results = [r for r in (simulate(b, hold_for(b, leaders), sales, closes) for b in members) if r]
            if len(results) >= min_trades:
                out[name] = summarize(results)
        return out

    by_member = breakdown(lambda b: b["member_name"] or b["member_slug"])
    # Keyed by slug for the track-record rule (src/track_record.py): names vary between filings, slugs don't.
    names = {b["member_slug"]: b["member_name"] or b["member_slug"] for b in buys}
    by_member_slug = {slug: dict(s, name=names.get(slug, slug))
                      for slug, s in breakdown(lambda b: b["member_slug"]).items()}
    by_year = breakdown(lambda b: b["disclosure_date"][:4], min_trades=5)
    # Members vs S&P over time: every buy the deterministic rules allow, $100 each, with each member's own line.
    rule_results = [r for r in (simulate(b, hold_for(b, leaders), sales, closes) for b in buys if rules(b)) if r]
    last_close = (closes.get("SPY") or [(date.today().isoformat(), 0)])[-1][0]
    members_out = {}
    for slug, st in by_member_slug.items():
        mine = [r for r in rule_results if r["member"] == slug]
        members_out[slug] = {**st, **recent_stats(mine, last_close), "verdict": verdict(st), "curve": curve(mine, closes)}
    scorecard = {"stake_per_buy": CURVE_STAKE, "last_close": last_close,
                 "all": {**summarize(rule_results), **recent_stats(rule_results, last_close),
                         "curve": curve(rule_results, closes)},
                 "members": members_out}
    span = (min(t["transaction_date"] for t in buys), max(t["disclosure_date"] for t in buys)) if buys else (None, None)
    report = {"generated_at": datetime.now(timezone.utc).isoformat(), "rules_version": config.RULES_VERSION,
              "congress_buys_in_ledger": len(buys), "tickers_priced": sum(1 for t in {b["ticker"] for b in buys}
                                                                         if t in closes),
              "period": span, "scenarios": scenarios, "by_member": by_member,
              "by_member_slug": by_member_slug, "by_year": by_year, "scorecard": scorecard}
    if write:
        REPORT_DIR.mkdir(exist_ok=True)
        (REPORT_DIR / "backtest.json").write_text(json.dumps(report, indent=1))
        (REPORT_DIR / "backtest.md").write_text(render_markdown(report))
    return report


def render_markdown(report: Dict[str, Any]) -> str:
    lines = [f"# Backtest: mirroring Congress buys (rules {report['rules_version']})", "",
             f"Generated {report['generated_at'][:16]} UTC from {report['congress_buys_in_ledger']} Congress stock buys "
             f"in the ledger ({report['period'][0]} to {report['period'][1]}); {report['tickers_priced']} tickers had "
             "price data.", "",
             "Entry is the first close after the disclosure date; exit is the holding period or the member's next "
             "full, non-batch sale. Excess = return minus the same dollars in SPY over the same dates. Trades still "
             "inside their hold are marked to the latest close.", "",
             "**Not included:** the AI score and committee match (they'd need the model re-run on history), real "
             "fills, costs and taxes. Leaders/chairs are today's list applied to past trades.", "",
             "| Scenario | Trades (open) | Avg return | Avg SPY | Avg excess | Median excess | Win rate | "
             "Beat SPY | Sized return vs SPY |",
             "|---|---|---|---|---|---|---|---|---|"]
    for name, s in report["scenarios"].items():
        if not s.get("trades"):
            lines.append(f"| {name} | 0 | – | – | – | – | – | – | – |")
            continue
        lines.append(f"| {name} | {s['trades']} ({s['open']}) | {s['avg_return_pct']:+.2f}% | {s['avg_spy_pct']:+.2f}% | "
                     f"{s['avg_excess_pct']:+.2f} pts | {s['median_excess_pct']:+.2f} pts | {s['win_rate_pct']}% | "
                     f"{s['beat_spy_pct']}% | {s['sized_return_pct']:+.2f}% vs {s['sized_spy_pct']:+.2f}% |")
    lines += ["", "**95% range for the average excess** (bootstrap): if the range includes 0, the scenario hasn't "
              "shown it beats SPY yet. The last two columns measure against the equal-weight S&P 500 (RSP) instead, a fairer "
              "yardstick when a few giant companies lead the market.", "",
              "| Scenario | Avg excess | 95% range | Vs equal-weight (RSP) | RSP 95% range | Trades with RSP prices |",
              "|---|---|---|---|---|---|"]
    for name, s in report["scenarios"].items():
        if s.get("excess_ci95_pct"):
            lo, hi = s["excess_ci95_pct"]
            ew, ew_ci = s.get("avg_excess_ew_pct"), s.get("excess_ew_ci95_pct")
            lines.append(f"| {name} | {s['avg_excess_pct']:+.2f} pts | {lo:+.2f} to {hi:+.2f} | "
                         f"{f'{ew:+.2f} pts' if ew is not None else '–'} | "
                         f"{f'{ew_ci[0]:+.2f} to {ew_ci[1]:+.2f}' if ew_ci else '–'} | {s.get('ew_trades', 0)} |")
    for title, key in (("By member (current rules, 10+ trades)", "by_member"), ("By year disclosed (current rules)", "by_year")):
        rows = report.get(key) or {}
        if rows:
            lines += ["", f"## {title}", "", "| | Trades | Avg return | Avg excess | 95% range | Beat SPY |",
                      "|---|---|---|---|---|---|"]
            for name, s in rows.items():
                ci = s.get("excess_ci95_pct")
                lines.append(f"| {name} | {s['trades']} | {s['avg_return_pct']:+.2f}% | {s['avg_excess_pct']:+.2f} pts | "
                             f"{f'{ci[0]:+.2f} to {ci[1]:+.2f}' if ci else '–'} | {s['beat_spy_pct']}% |")
    lagging = [(slug, s) for slug, s in (report.get("by_member_slug") or {}).items()
               if s["trades"] >= config.TRACK_RECORD_MIN_TRADES and s.get("excess_ci95_pct")
               and s["excess_ci95_pct"][1] < 0]
    lines += ["", "## Track-record rule", "",
              f"Members with {config.TRACK_RECORD_MIN_TRADES}+ buys whose whole 95% range is below SPY get no size "
              "boost (never HIGH, smallest Congress size):", ""]
    lines += [f"- {s['name']} (`{slug}`): {s['trades']} buys, {s['avg_excess_pct']:+.2f} pts, 95% range "
              f"{s['excess_ci95_pct'][0]:+.2f} to {s['excess_ci95_pct'][1]:+.2f}" for slug, s in lagging] or ["- none"]
    lines += ["", "Small samples (under ~30 trades) are noise; read them as hints, not results."]
    return "\n".join(lines) + "\n"


def due_today(now: Optional[datetime] = None) -> bool:
    """--daily (weekly since 2026-12-12, owner: filings lag up to 45 days, so fresher adds nothing): refresh after
    Friday's close (the 5:17 PM ET pipeline run), or after any weekday close once the report is 7+ days old (a
    Friday holiday). Never more than once a day."""
    from zoneinfo import ZoneInfo

    tz = ZoneInfo("America/New_York")
    et = (now or datetime.now(timezone.utc)).astimezone(tz)
    if et.weekday() >= 5 or (et.hour, et.minute) < (16, 30):
        return False
    try:
        generated = json.loads((REPORT_DIR / "backtest.json").read_text())["generated_at"]
        last = datetime.fromisoformat(generated).astimezone(tz).date()
    except (OSError, ValueError, KeyError):
        return True
    if last >= et.date():
        return False
    return et.weekday() == 4 or (et.date() - last).days >= 7


def main() -> None:
    import sys

    logging.basicConfig(level=logging.INFO, format=config.LOG_FORMAT)
    if "--daily" in sys.argv and not due_today():
        logger.info("Weekly backtest: not due (runs after Friday's close, or once the report is a week old)")
        return
    report = run()
    print(render_markdown(report))


if __name__ == "__main__":
    main()
