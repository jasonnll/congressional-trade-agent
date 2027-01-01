"""
src/score_test.py
Read-out of the score test that started 2026-12-03 (rules version config.SCORE_TEST_START_VERSION): do buys the AI
scored 6 do worse than 7s and 8+s? Read-only; changes no trading rule.

  python -m src.score_test          writes reports/score_test.md (and prints it)

Two views, split by filer group (Congress / insiders & executive) and AI score band:
  positions  every position opened under the test rules: real fills, marked to the latest close or the exit,
             against the same dollars in SPY over the same dates (performance._position_metrics)
  decisions  every AI decision under the test rules, approved or rejected, from signal_outcomes: what the stock
             did from the decision date against SPY, so rejected 5s and lower can be compared with traded 6s
Small groups are labelled; with fewer than MIN_GROUP results a difference is noise, not a finding.
"""

from __future__ import annotations

import statistics
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from src import config, database as db, performance

REPORT_PATH = Path("reports/score_test.md")
MIN_GROUP = 20
GROUPS = [("Congress", ("congress",)), ("Insiders & executive", ("insider", "executive"))]
POSITION_BANDS = [("6", 6, 6), ("7", 7, 7), ("8+", 8, 10)]
DECISION_BANDS = [("5 or lower (rejected)", 0, 5), ("6", 6, 6), ("7", 7, 7), ("8+", 8, 10)]


def _band(score: Optional[int], bands) -> Optional[str]:
    for label, lo, hi in bands:
        if score is not None and lo <= score <= hi:
            return label
    return None


def _test_rows(sql: str) -> List[Dict[str, Any]]:
    return db._rows(sql, (config.SCORE_TEST_START_VERSION,))


def positions() -> List[Dict[str, Any]]:
    return _test_rows(
        """SELECT a.*, f.confidence_score, COALESCE(f.filer_type, 'congress') AS filer_type
           FROM active_positions a JOIN processed_filings f ON f.trade_uid = a.trade_uid
           WHERE a.rules_version >= ? AND a.entry_price IS NOT NULL
             AND COALESCE(a.signal_tier, '') != 'REJECTED'  -- the AI-rejected sleeve is not an approved-score band""")


def decisions() -> List[Dict[str, Any]]:
    return _test_rows(
        """SELECT o.*, f.confidence_score, f.should_trade, COALESCE(f.filer_type, 'congress') AS filer_type
           FROM signal_outcomes o JOIN processed_filings f ON f.trade_uid = o.trade_uid
           WHERE f.rules_version >= ? AND f.ai_evaluated = 1""")


def _pct(x: Optional[float]) -> str:
    return "-" if x is None else f"{x:+.2f}%"


def _n(n: int) -> str:
    return f"{n}" if n >= MIN_GROUP else f"{n} (too few)"


def position_table(rows: Iterable[Dict[str, Any]]) -> List[str]:
    out = ["| Group | Score | Positions | Invested | Closed | P&L | Return | SPY same $ | vs SPY | Beat SPY |",
           "|---|---|---|---|---|---|---|---|---|---|"]
    rows = list(rows)
    for name, types in GROUPS:
        for label, lo, hi in POSITION_BANDS:
            ms = []
            for p in rows:
                if p["filer_type"] in types and _band(p["confidence_score"], POSITION_BANDS) == label:
                    m = performance._position_metrics(p)
                    if m:
                        ms.append((p["notional_amount"], m))
            if not ms:
                out.append(f"| {name} | {label} | 0 | | | | | | | |")
                continue
            invested = sum(n for n, _ in ms)
            pnl = sum(m["pnl"] for _, m in ms)
            spy = [m for _, m in ms if m["spy_pnl"] is not None]
            spy_pnl = sum(m["spy_pnl"] for m in spy)
            ret, spy_ret = pnl / invested * 100, (spy_pnl / invested * 100 if spy else None)
            beat = [m for m in spy if m["excess_pct"] > 0]
            out.append(f"| {name} | {label} | {_n(len(ms))} | ${invested:,.2f} | {sum(m['closed'] for _, m in ms)} | "
                       f"${pnl:+,.2f} | {_pct(ret)} | {_pct(spy_ret)} | "
                       f"{'-' if spy_ret is None else f'{ret - spy_ret:+.2f} pts'} | "
                       f"{f'{len(beat) / len(spy):.0%}' if spy else '-'} |")
    return out


def decision_table(rows: Iterable[Dict[str, Any]]) -> List[str]:
    out = ["| Group | Score | Decisions | Approved | Priced | Avg vs SPY | Median vs SPY | Beat SPY |",
           "|---|---|---|---|---|---|---|---|"]
    rows = list(rows)
    for name, types in GROUPS:
        for label, lo, hi in DECISION_BANDS:
            sel = [r for r in rows if r["filer_type"] in types and _band(r["confidence_score"], DECISION_BANDS) == label]
            ex = [r["return_pct"] - r["spy_return_pct"] for r in sel
                  if r["return_pct"] is not None and r["spy_return_pct"] is not None]
            approved = sum(1 for r in sel if r["should_trade"])
            if not ex:
                out.append(f"| {name} | {label} | {len(sel)} | {approved} | 0 | - | - | - |")
                continue
            out.append(f"| {name} | {label} | {len(sel)} | {approved} | {_n(len(ex))} | {statistics.mean(ex):+.2f} pts | "
                       f"{statistics.median(ex):+.2f} pts | {sum(e > 0 for e in ex) / len(ex):.0%} |")
    return out


def report(now: Optional[datetime] = None) -> str:
    now = now or datetime.now(timezone.utc)
    pos, dec = positions(), decisions()
    lines = [
        "# Score test: AI 6 vs 7 vs 8+",
        "",
        f"Generated {now:%Y-%m-%d %H:%M} UTC. Test rules from version `{config.SCORE_TEST_START_VERSION}` "
        f"(2026-12-03); planned review {config.SCORE_TEST_REVIEW}. Paper trading.",
        "",
        "Rules under test: Congress buys trade from AI score 6 (insiders and executive still need 7). Sizes scale "
        "with the score: x0.5 at 6, x1 at 7, x1.5 at 8+ (cap $"
        f"{config.MAX_NOTIONAL_PER_TRADE:,.0f} per trade), in every sleeve until 2027-01-21 and for Congress only "
        "since (rules `2027-01-21.1`). The scoring rubric did not change.",
        "",
        "## Positions opened under the test rules",
        "Real fills, marked to the latest close (open) or exit (closed). SPY = the same dollars in SPY over the "
        "same dates. Return and vs SPY are dollar-weighted, so they compare bands fairly despite different sizes.",
        "",
        *position_table(pos),
        "",
        "## Every AI decision under the test rules (approved or not)",
        "Stock return from the first close on/after the decision date, minus SPY over the same dates. This is the "
        "fairer score comparison: it includes rejected signals and ignores size, budget and liquidity limits.",
        "",
        *decision_table(dec),
        "",
        f"Groups under {MIN_GROUP} results are marked *too few*: differences there are noise. Holds run 90-180 "
        "days, so early numbers mostly reflect a few weeks of price moves.",
    ]
    return "\n".join(lines) + "\n"


def write(now: Optional[datetime] = None) -> str:
    text = report(now)
    REPORT_PATH.parent.mkdir(parents=True, exist_ok=True)
    REPORT_PATH.write_text(text)
    return text


if __name__ == "__main__":
    print(write())
