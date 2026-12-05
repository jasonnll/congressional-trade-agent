"""
src/insider_backtest.py
Replays years of SEC Form 4 open-market insider purchases through the bot's insider rules, and tests insider
patterns (clusters, CEO/CFO buys, small companies, buying after a drop, big holding increases) against them.

  python -m src.insider_backtest     writes reports/insider_backtest.md and reports/insider_backtest.json

Data: the SEC's quarterly "Insider Transactions Data Sets" (Form 3/4/5 structured data,
https://www.sec.gov/data-research/sec-markets-data/insider-transactions-data-sets), INSIDER_BACKTEST_QUARTERS
quarters back. Tracefour (the live feed) keeps only 365 days and 500 rows per request, too little for a backtest.

How a trade is simulated (same conventions as src/backtest.py):
  signal  one Form 4 filing: code P (open-market purchase) rows for one issuer, summed
  entry   first daily close AFTER the filing date (the bot can only act once the filing is public)
  exit    the holding period (INSIDER tier: 180 days); still-open trades are marked to the latest close
  one position per stock: a later filing for a stock already held is skipped, like the bot (rule 14)
  return  exit close / entry close - 1, split/dividend-adjusted (Alpaca IEX); excess = minus SPY, same dates

Limits, stated in the report: no AI score (it can't be re-run on history); stocks that no longer trade have no
prices and drop out (survivorship bias, flatters results); "small company" uses IEX dollar volume as the size
proxy (no market caps in the data); fills are daily closes; no costs or taxes.
"""

from __future__ import annotations

import csv
import io
import json
import logging
import os
import re
import statistics
import zipfile
from bisect import bisect_right
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Protocol, Tuple

from src import config
from src.backtest import bootstrap_ci

logger = logging.getLogger("INSIDER_BACKTEST")
REPORT_DIR = Path(__file__).resolve().parent.parent / "reports"
CACHE_DIR = Path(os.getenv("INSIDER_BACKTEST_CACHE", str(Path(__file__).resolve().parent.parent / ".cache" / "form345")))
# The SEC moved newer quarters to a second folder (2026Q2 on), so both are tried.
SEC_URLS = ["https://www.sec.gov/files/structureddata/data/insider-transactions-data-sets/{y}q{q}_form345.zip",
            "https://www.sec.gov/files/datastandardsinnovation/data/insider-transactions-data-sets/{y}q{q}_form345.zip"]
SEC_HEADERS = {"User-Agent": "congressional-trade-agent research jason@nashvilleluxurylist.com"}
QUARTERS = int(os.getenv("INSIDER_BACKTEST_QUARTERS", "12"))
CLUSTER_MIN_VALUE = 10_000.00     # purchases that count toward a cluster (the live clusters feed uses $10k+)
DIP_LOOKBACK = 20                 # trading days
DIP_PCT = -0.10                   # "bought after a drop": down 10%+ over the prior 20 trading days
HOLDING_INCREASE = 0.10           # "raised holdings": the purchase added 10%+ to the insider's shares
BIG_PURCHASE_USD = 1_000_000.00
C_SUITE = re.compile(r"\b(CEO|CFO|CHIEF\s+EXECUTIVE|CHIEF\s+FINANCIAL)\b", re.I)
Bar = Tuple[str, float, float]    # (date, close, volume)
# Fairer yardsticks next to SPY (2026-12-05): equal-weight S&P 500 and the Russell 2000 small caps.
BENCHMARKS = {"ew": "RSP", "small": "IWM"}


# --- 1. SEC data ------------------------------------------------------------------------

def quarters_back(today: date, n: int) -> List[Tuple[int, int]]:
    y, q = today.year, (today.month - 1) // 3 + 1
    out = []
    for _ in range(n):
        out.append((y, q))
        y, q = (y, q - 1) if q > 1 else (y - 1, 4)
    return out


def _download(y: int, q: int) -> Optional[bytes]:
    import requests
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    path = CACHE_DIR / f"{y}q{q}_form345.zip"
    if path.exists() and path.stat().st_size > 0:
        return path.read_bytes()
    for url in SEC_URLS:
        resp = requests.get(url.format(y=y, q=q), headers=SEC_HEADERS, timeout=180)
        if resp.status_code == 404:
            continue
        resp.raise_for_status()
        path.write_bytes(resp.content)
        return resp.content
    logger.info("No SEC data set for %sQ%s yet", y, q)
    return None


def _rows(zf: zipfile.ZipFile, name: str) -> Iterable[Dict[str, str]]:
    member = next((n for n in zf.namelist() if n.upper().endswith(name)), None)
    if member is None:
        raise ValueError(f"{name} missing from SEC data set (files: {zf.namelist()[:10]})")
    with zf.open(member) as fh:
        reader = csv.reader(io.TextIOWrapper(fh, encoding="utf-8", errors="replace"), delimiter="\t",
                            quoting=csv.QUOTE_NONE)
        header = [h.strip().upper() for h in next(reader)]
        for values in reader:
            yield dict(zip(header, values))


def _date(text: str) -> Optional[str]:
    text = (text or "").strip()
    for fmt in ("%d-%b-%Y", "%Y-%m-%d", "%m/%d/%Y"):
        try:
            return datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    return None


def _num(text: str) -> float:
    try:
        return float((text or "").replace(",", "").strip() or 0)
    except ValueError:
        return 0.0


def _yes(text: str) -> bool:
    return (text or "").strip().upper() in {"1", "TRUE", "Y", "YES", "X"}


def parse_dataset(data: bytes) -> List[Dict[str, Any]]:
    """One purchase record per Form 4 filing (accession) from one quarterly data set."""
    zf = zipfile.ZipFile(io.BytesIO(data))
    subs = {}
    for r in _rows(zf, "SUBMISSION.TSV"):
        if (r.get("DOCUMENT_TYPE") or "").strip() not in {"4", "4/A"}:
            continue
        ticker = (r.get("ISSUERTRADINGSYMBOL") or "").strip().upper()
        filed = _date(r.get("FILING_DATE", ""))
        if not filed or not re.fullmatch(r"[A-Z]{1,5}", ticker):
            continue
        subs[r["ACCESSION_NUMBER"]] = {"ticker": ticker, "filed": filed, "plan": _yes(r.get("AFF10B5ONE", ""))}
    owners: Dict[str, Dict[str, Any]] = {}
    for r in _rows(zf, "REPORTINGOWNER.TSV"):
        acc = r.get("ACCESSION_NUMBER")
        if acc not in subs:
            continue
        rel = (r.get("RPTOWNER_RELATIONSHIP") or "").upper()
        o = owners.setdefault(acc, {"ciks": set(), "officer": False, "director": False, "titles": []})
        o["ciks"].add((r.get("RPTOWNERCIK") or "").strip())
        o["officer"] |= "OFFICER" in rel
        o["director"] |= "DIRECTOR" in rel
        if (r.get("RPTOWNER_TITLE") or "").strip():
            o["titles"].append(r["RPTOWNER_TITLE"].strip())
    buys: Dict[str, Dict[str, Any]] = {}
    for r in _rows(zf, "NONDERIV_TRANS.TSV"):
        acc = r.get("ACCESSION_NUMBER")
        if acc not in subs or (r.get("TRANS_CODE") or "").strip().upper() != "P":
            continue
        if (r.get("TRANS_ACQUIRED_DISP_CD") or "A").strip().upper() != "A":
            continue
        shares, price = _num(r.get("TRANS_SHARES", "")), _num(r.get("TRANS_PRICEPERSHARE", ""))
        if shares <= 0 or price <= 0:
            continue
        b = buys.setdefault(acc, {"value": 0.0, "shares": 0.0, "owned_after": 0.0, "trade_date": None})
        b["value"] += shares * price
        b["shares"] += shares
        b["owned_after"] = max(b["owned_after"], _num(r.get("SHRS_OWND_FOLWNG_TRANS", "")))
        b["trade_date"] = b["trade_date"] or _date(r.get("TRANS_DATE", ""))
    out = []
    for acc, b in buys.items():
        s, o = subs[acc], owners.get(acc) or {"ciks": set(), "officer": False, "director": False, "titles": []}
        before = b["owned_after"] - b["shares"]
        out.append({
            "accession": acc, "ticker": s["ticker"], "filed": s["filed"], "trade_date": b["trade_date"],
            "value": round(b["value"], 2), "plan": s["plan"], "officer": o["officer"], "director": o["director"],
            "insider": sorted(o["ciks"])[0] if o["ciks"] else acc, "title": "; ".join(o["titles"]),
            "c_suite": bool(C_SUITE.search(" ".join(o["titles"]))),
            "holding_increase": (b["shares"] / before) if before > 0 else None,
        })
    return out


def load_purchases(today: date, quarters: int = QUARTERS,
                   fetch: Callable[[int, int], Optional[bytes]] = _download) -> Tuple[List[Dict[str, Any]], List[str]]:
    """All purchase filings for the last `quarters` quarters, plus notes on data sets that couldn't be read."""
    purchases, notes = [], []
    for y, q in quarters_back(today, quarters):
        try:
            data = fetch(y, q)
            if data is None:
                notes.append(f"{y}Q{q}: not published yet")
                continue
            rows = parse_dataset(data)
            purchases.extend(rows)
            logger.info("%sQ%s: %d purchase filings", y, q, len(rows))
        except Exception as e:  # one bad quarter must not sink the whole report
            logger.warning("SEC data set %sQ%s unreadable: %s", y, q, e)
            notes.append(f"{y}Q{q}: unreadable ({type(e).__name__}: {str(e)[:120]})")
    seen, unique = set(), []
    for p in sorted(purchases, key=lambda p: p["filed"]):
        if p["accession"] not in seen:  # an accession appears once, but guard against overlapping sets
            seen.add(p["accession"])
            unique.append(p)
    return unique, notes


# --- 2. prices -------------------------------------------------------------------------

class BarSource(Protocol):
    def daily_bars(self, symbols: List[str], start: date) -> Dict[str, List[Bar]]: ...


class AlpacaBars:
    def __init__(self) -> None:
        from alpaca.data.historical import StockHistoricalDataClient
        if not (config.ALPACA_API_KEY and config.ALPACA_SECRET_KEY):
            raise RuntimeError("ALPACA_API_KEY / ALPACA_SECRET_KEY are not set")
        self.client = StockHistoricalDataClient(config.ALPACA_API_KEY, config.ALPACA_SECRET_KEY)

    def daily_bars(self, symbols: List[str], start: date) -> Dict[str, List[Bar]]:
        from alpaca.data.enums import Adjustment, DataFeed
        from alpaca.data.requests import StockBarsRequest
        from alpaca.data.timeframe import TimeFrame
        out: Dict[str, List[Bar]] = {}

        def fetch(batch: List[str]) -> bool:
            req = StockBarsRequest(symbol_or_symbols=batch, timeframe=TimeFrame.Day,
                                   start=datetime.combine(start, datetime.min.time(), tzinfo=timezone.utc),
                                   feed=DataFeed.IEX, adjustment=Adjustment.ALL)
            try:
                bars = self.client.get_stock_bars(req).data
            except Exception as e:
                logger.warning("Bars failed for %s: %s", batch if len(batch) < 5 else f"{len(batch)} symbols", e)
                return False
            for sym, rows in bars.items():
                out[sym] = [(b.timestamp.date().isoformat(), float(b.close), float(b.volume or 0)) for b in rows]
            return True

        for i in range(0, len(symbols), 50):
            batch = symbols[i:i + 50]
            if not fetch(batch) and len(batch) > 1:
                for sym in batch:
                    fetch([sym])
            if i and i % 1000 == 0:
                logger.info("Prices: %d of %d symbols", i, len(symbols))
        return out


def _after(series: List[Bar], day: str) -> Optional[int]:
    i = bisect_right(series, (day, float("inf"), float("inf")))
    return i if i < len(series) else None


def _on_or_before(series: List[Bar], day: str) -> Optional[int]:
    i = bisect_right(series, (day, float("inf"), float("inf"))) - 1
    return i if i >= 0 else None


# --- 3. features and simulation --------------------------------------------------------

def bot_rules(p: Dict[str, Any]) -> bool:
    """The live insider filters (rule 9): officers/directors, no 10b5-1 plan, $100k+ per filing."""
    return (p["officer"] or p["director"]) and not p["plan"] and p["value"] >= config.INSIDER_MIN_PURCHASE_USD


def add_features(purchases: List[Dict[str, Any]], bars: Dict[str, List[Bar]]) -> None:
    by_ticker: Dict[str, List[Dict[str, Any]]] = defaultdict(list)
    for p in purchases:
        if (p["officer"] or p["director"]) and not p["plan"] and p["value"] >= CLUSTER_MIN_VALUE:
            by_ticker[p["ticker"]].append(p)
    window = config.INSIDER_CLUSTER_WINDOW_DAYS
    for p in purchases:
        start = (date.fromisoformat(p["filed"]) - timedelta(days=window)).isoformat()
        p["cluster_size"] = len({o["insider"] for o in by_ticker.get(p["ticker"], [])
                                 if start <= o["filed"] <= p["filed"]} | {p["insider"]})
        series = bars.get(p["ticker"]) or []
        i = _on_or_before(series, p["filed"])
        p["dip"] = None
        p["dollar_volume"] = None
        if i is not None and i >= DIP_LOOKBACK and series[i - DIP_LOOKBACK][1] > 0:
            p["dip"] = series[i][1] / series[i - DIP_LOOKBACK][1] - 1
            window_bars = series[i - DIP_LOOKBACK + 1:i + 1]
            p["dollar_volume"] = sum(c * v for _, c, v in window_bars) / len(window_bars)


def simulate(p: Dict[str, Any], hold_days: int, bars: Dict[str, List[Bar]]) -> Optional[Dict[str, Any]]:
    px, spy = bars.get(p["ticker"]), bars.get("SPY")
    if not px or not spy:
        return None
    i = _after(px, p["filed"])
    if i is None:
        return None
    entry = px[i]
    j = _on_or_before(spy, entry[0])
    if j is None or entry[1] <= 0 or spy[j][1] <= 0:
        return None
    hold_end = (date.fromisoformat(entry[0]) + timedelta(days=hold_days)).isoformat()
    still_open = hold_end > px[-1][0]
    k = len(px) - 1 if still_open else _on_or_before(px, hold_end)
    m = _on_or_before(spy, px[k][0])
    if m is None:
        return None
    ret, spy_ret = px[k][1] / entry[1] - 1, spy[m][1] / spy[j][1] - 1
    out = {"ticker": p["ticker"], "entry_date": entry[0], "exit_date": px[k][0], "return": ret,
           "spy_return": spy_ret, "excess": ret - spy_ret, "open": still_open}
    for key, sym in BENCHMARKS.items():
        b = bars.get(sym) or []
        bi, bj = _on_or_before(b, entry[0]), _on_or_before(b, px[k][0])
        out[f"{key}_excess"] = (ret - (b[bj][1] / b[bi][1] - 1)) if bi is not None and bj is not None and b[bi][1] > 0 else None
    return out


def run_scenario(purchases: List[Dict[str, Any]], keep: Callable[[Dict[str, Any]], bool], hold_days: int,
                 bars: Dict[str, List[Bar]]) -> List[Dict[str, Any]]:
    """Signals passing `keep`, oldest first, one open position per stock (like the bot)."""
    held_until: Dict[str, str] = {}
    results = []
    for p in purchases:
        if not keep(p):
            continue
        if held_until.get(p["ticker"], "") >= p["filed"]:
            continue
        r = simulate(p, hold_days, bars)
        if r:
            held_until[p["ticker"]] = r["exit_date"]
            results.append(r)
    return results


def summarize(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    if not results:
        return {"trades": 0}
    excess = [r["excess"] for r in results]
    rets = [r["return"] for r in results]
    return {
        "trades": len(results), "open": sum(1 for r in results if r["open"]),
        "avg_return_pct": round(statistics.mean(rets) * 100, 2),
        "avg_spy_pct": round(statistics.mean(r["spy_return"] for r in results) * 100, 2),
        "avg_excess_pct": round(statistics.mean(excess) * 100, 2),
        "median_excess_pct": round(statistics.median(excess) * 100, 2),
        "win_rate_pct": round(100 * sum(1 for r in rets if r > 0) / len(rets)),
        "beat_spy_pct": round(100 * sum(1 for e in excess if e > 0) / len(excess)),
        "excess_ci95_pct": [round(x * 100, 2) for x in bootstrap_ci(excess)] if len(excess) >= 5 else None,
        **_benchmark_stats(results),
    }


def _benchmark_stats(results: List[Dict[str, Any]]) -> Dict[str, Any]:
    out: Dict[str, Any] = {}
    for key in BENCHMARKS:
        xs = [r.get(f"{key}_excess") for r in results]
        if xs and all(x is not None for x in xs):
            out[f"avg_excess_{key}_pct"] = round(statistics.mean(xs) * 100, 2)
            out[f"excess_{key}_ci95_pct"] = [round(x * 100, 2) for x in bootstrap_ci(xs)] if len(xs) >= 5 else None
    return out


def _vs(s: Dict[str, Any], key: str) -> str:
    avg, ci = s.get(f"avg_excess_{key}_pct"), s.get(f"excess_{key}_ci95_pct")
    if avg is None:
        return "–"
    return f"{avg:+.2f} ({ci[0]:+.2f} to {ci[1]:+.2f})" if ci else f"{avg:+.2f}"


def scenarios(small_cut: float, large_cut: float) -> Dict[str, Tuple[Callable[[Dict[str, Any]], bool], int]]:
    hold = config.TIERS["INSIDER"]["time_stop_days"]
    base = bot_rules
    small = lambda p: p["dollar_volume"] is not None and p["dollar_volume"] <= small_cut  # noqa: E731
    large = lambda p: p["dollar_volume"] is not None and p["dollar_volume"] >= large_cut  # noqa: E731
    cluster = lambda p: p["cluster_size"] >= config.INSIDER_CLUSTER_MIN_INSIDERS  # noqa: E731
    dip = lambda p: p["dip"] is not None and p["dip"] <= DIP_PCT  # noqa: E731
    raised = lambda p: (p["holding_increase"] or 0) >= HOLDING_INCREASE  # noqa: E731

    def strength(p: Dict[str, Any]) -> int:
        return sum(1 for f in (cluster, lambda q: q["c_suite"], small, dip, raised) if f(p))

    return {
        "Bot's insider rules (officer/director, no 10b5-1, $100k+)": (base, hold),
        "Wider net: officer/director buys $10k+": (
            lambda p: (p["officer"] or p["director"]) and not p["plan"] and p["value"] >= CLUSTER_MIN_VALUE, hold),
        "Hold 90 days": (base, 90),
        "Hold 365 days": (base, 365),
        f"Cluster: {config.INSIDER_CLUSTER_MIN_INSIDERS}+ insiders within {config.INSIDER_CLUSTER_WINDOW_DAYS} days":
            (lambda p: base(p) and cluster(p), hold),
        "Single insider (no cluster)": (lambda p: base(p) and not cluster(p), hold),
        "Cluster: 3+ insiders": (lambda p: base(p) and p["cluster_size"] >= 3, hold),
        "CEO or CFO bought": (lambda p: base(p) and p["c_suite"], hold),
        "Other officers and directors": (lambda p: base(p) and not p["c_suite"], hold),
        "Smallest third by trading volume": (lambda p: base(p) and small(p), hold),
        "Largest third by trading volume": (lambda p: base(p) and large(p), hold),
        "Bought after a 10%+ drop (20 days)": (lambda p: base(p) and dip(p), hold),
        "No prior drop": (lambda p: base(p) and p["dip"] is not None and not dip(p), hold),
        "Raised holdings 10%+": (lambda p: base(p) and raised(p), hold),
        "Raised holdings under 10%": (lambda p: base(p) and p["holding_increase"] is not None and not raised(p), hold),
        "$1M+ purchase": (lambda p: base(p) and p["value"] >= BIG_PURCHASE_USD, hold),
        "2+ of the patterns (cluster, CEO/CFO, small, drop, raised 10%+)": (lambda p: base(p) and strength(p) >= 2,
                                                                            hold),
        "3+ of the patterns": (lambda p: base(p) and strength(p) >= 3, hold),
        "None of the patterns": (lambda p: base(p) and strength(p) == 0, hold),
    }


def _tertiles(values: List[float]) -> Tuple[float, float]:
    values = sorted(values)
    if len(values) < 3:
        return float("-inf"), float("inf")
    return values[len(values) // 3], values[(2 * len(values)) // 3]


def run(today: Optional[date] = None, quarters: int = QUARTERS, source: Optional[BarSource] = None,
        fetch: Callable[[int, int], Optional[bytes]] = _download, write: bool = True) -> Dict[str, Any]:
    today = today or datetime.now(timezone.utc).date()
    purchases, notes = load_purchases(today, quarters, fetch)
    wide = [p for p in purchases if (p["officer"] or p["director"]) and not p["plan"]
            and p["value"] >= CLUSTER_MIN_VALUE]
    tickers = sorted({p["ticker"] for p in wide} | {"SPY", *BENCHMARKS.values()})
    start = (min((date.fromisoformat(p["filed"]) for p in wide), default=today) - timedelta(days=45))
    logger.info("%d purchase filings (%d officer/director $10k+ non-plan), %d tickers to price",
                len(purchases), len(wide), len(tickers))
    bars = (source or AlpacaBars()).daily_bars(tickers, start)
    add_features(wide, bars)
    small_cut, large_cut = _tertiles([p["dollar_volume"] for p in wide if bot_rules(p) and p["dollar_volume"]])
    out_scenarios = {name: summarize(run_scenario(wide, keep, hold, bars))
                     for name, (keep, hold) in scenarios(small_cut, large_cut).items()}
    by_year: Dict[str, Any] = {}
    for year in sorted({p["filed"][:4] for p in wide}):
        s = summarize(run_scenario(wide, lambda p, y=year: bot_rules(p) and p["filed"][:4] == y,
                                   config.TIERS["INSIDER"]["time_stop_days"], bars))
        if s["trades"]:
            by_year[year] = s
    base = [p for p in wide if bot_rules(p)]
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(), "rules_version": config.RULES_VERSION,
        "period": [min((p["filed"] for p in purchases), default=None), max((p["filed"] for p in purchases), default=None)],
        "quarters": quarters, "data_notes": notes,
        "purchase_filings": len(purchases), "eligible_wide": len(wide), "eligible_bot_rules": len(base),
        "tickers_priced": sum(1 for t in tickers if t in bars), "tickers": len(tickers),
        "bot_rule_signals_unpriced": sum(1 for p in base if p["ticker"] not in bars),
        "size_cutoffs_iex_dollar_volume": [round(x) if abs(x) != float("inf") else None for x in (small_cut, large_cut)],
        "scenarios": out_scenarios, "by_year": by_year,
    }
    if write:
        REPORT_DIR.mkdir(exist_ok=True)
        (REPORT_DIR / "insider_backtest.json").write_text(json.dumps(report, indent=1))
        (REPORT_DIR / "insider_backtest.md").write_text(render_markdown(report))
    return report


def _usd(x: Optional[float]) -> str:
    return f"${x:,.0f}" if x is not None else "n/a"


def render_markdown(report: Dict[str, Any]) -> str:
    lo, hi = report["period"]
    lines = [
        f"# Backtest: mirroring insider purchases (rules {report['rules_version']})", "",
        f"Generated {report['generated_at'][:16].replace('T', ' ')} UTC from SEC Form 4 data sets, "
        f"{report['quarters']} quarters ({lo} to {hi}): {report['purchase_filings']} open-market purchase filings, "
        f"{report['eligible_wide']} by officers/directors outside 10b5-1 plans at $10k+, "
        f"{report['eligible_bot_rules']} meeting the bot's $100k+ rule. "
        f"{report['tickers_priced']} of {report['tickers']} tickers had prices "
        f"({report['bot_rule_signals_unpriced']} bot-rule signals had none and are left out).", "",
        "Entry is the first close after the filing date; exit after the hold (180 days unless stated). One position "
        "per stock at a time. Excess = return minus the same dollars in SPY over the same dates. The last two "
        "columns measure against the equal-weight S&P 500 (RSP) and small caps (IWM) instead, with 95% ranges: "
        "fairer yardsticks when a few giant companies lead the market.", "",
        "**Not included:** the AI score; stocks that no longer trade (they have no prices, which flatters the "
        "results); costs and taxes. \"Small\"/\"large\" use IEX dollar volume as the size measure "
        f"(cutoffs {_usd(report['size_cutoffs_iex_dollar_volume'][0])} / "
        f"{_usd(report['size_cutoffs_iex_dollar_volume'][1])} per day on IEX).", "",
    ]
    if report["data_notes"]:
        lines += ["Data notes: " + "; ".join(report["data_notes"]), ""]
    lines += ["| Scenario | Trades (open) | Avg return | Avg SPY | Avg excess | Median excess | Beat SPY | 95% range "
              "| Vs equal-weight (RSP) | Vs small caps (IWM) |",
              "|---|---|---|---|---|---|---|---|---|---|"]
    for name, s in report["scenarios"].items():
        if not s.get("trades"):
            lines.append(f"| {name} | 0 | – | – | – | – | – | – | – | – |")
            continue
        ci = s.get("excess_ci95_pct")
        lines.append(f"| {name} | {s['trades']} ({s['open']}) | {s['avg_return_pct']:+.2f}% | {s['avg_spy_pct']:+.2f}% | "
                     f"{s['avg_excess_pct']:+.2f} pts | {s['median_excess_pct']:+.2f} pts | {s['beat_spy_pct']}% | "
                     f"{f'{ci[0]:+.2f} to {ci[1]:+.2f}' if ci else '–'} | {_vs(s, 'ew')} | {_vs(s, 'small')} |")
    if report["by_year"]:
        lines += ["", "## By year filed (bot's rules)", "",
                  "| | Trades | Avg excess | 95% range | Beat SPY | Vs equal-weight (RSP) | Vs small caps (IWM) |",
                  "|---|---|---|---|---|---|---|"]
        for y, s in report["by_year"].items():
            ci = s.get("excess_ci95_pct")
            lines.append(f"| {y} | {s['trades']} | {s['avg_excess_pct']:+.2f} pts | "
                         f"{f'{ci[0]:+.2f} to {ci[1]:+.2f}' if ci else '–'} | {s['beat_spy_pct']}% | "
                         f"{_vs(s, 'ew')} | {_vs(s, 'small')} |")
    lines += ["", "A pattern is worth turning on only if its 95% range sits clearly above the bot's rules and above "
              "zero, on enough trades (a few hundred). Small groups are noise."]
    return "\n".join(lines) + "\n"


def main() -> None:
    logging.basicConfig(level=logging.INFO, format=config.LOG_FORMAT)
    report = run()
    print(render_markdown(report))


if __name__ == "__main__":
    main()
