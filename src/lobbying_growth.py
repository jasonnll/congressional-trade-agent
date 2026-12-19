"""
src/lobbying_growth.py
Lobbying Spending Growth screen (2026-12-19, owner's request; the idea behind Quiver's strategy of the same name:
equal-weight the 10 companies whose federal lobbying grew most quarter over quarter, rebalanced monthly).

READ-ONLY REPORT. Writes reports/lobbying_growth.md / .json and trades nothing. Quiver ranks every public company;
this ranks only the companies the bot has already seen in a Congress or insider filing (the Senate LDA API is
rate-limited and has no ticker field), so it is a screen over the bot's own universe, not a market-wide one.
Company names are matched exactly after normalization (src/govdata.py), so companies the match misses are simply
absent. Lookups are cached in the ledger's `meta` for 30 days (the trading pipeline's convergence lookups warm the
same cache); this report does not commit the ledger, so a standalone run re-reads what it needs.

Turning this into a traded sleeve is deliberately a later step: read the first reports, check that the names and
dollar figures look right against lda.senate.gov, then decide.

Run: python -m src.lobbying_growth [--max-lookups 400] [--top 10]   (or the "Lobbying Growth Report" workflow)
"""

from __future__ import annotations

import argparse
import json
import logging
import os
from datetime import date
from typing import Any, Dict, List, Optional

from src import config, database as db, govdata

logger = logging.getLogger("LOBBYING_GROWTH")
REPORT_MD = os.path.join("reports", "lobbying_growth.md")
REPORT_JSON = os.path.join("reports", "lobbying_growth.json")


def universe() -> List[Dict[str, str]]:
    """Distinct companies seen in Congress and insider filings: [{ticker, name}], one per normalized name."""
    rows = db._rows(  # noqa: SLF001 - read-only query on the ledger
        "SELECT ticker, asset_description FROM processed_filings WHERE filer_type IN ('congress', 'insider') "
        "AND ticker IS NOT NULL AND asset_description IS NOT NULL GROUP BY ticker ORDER BY ticker")
    seen, out = set(), []
    for r in rows:
        norm = govdata.normalize_name(r["asset_description"])
        if norm and norm not in seen and r["ticker"] not in config.INDEX_ETFS_AND_CASH:
            seen.add(norm)
            out.append({"ticker": r["ticker"], "name": r["asset_description"]})
    return out


def rank(entries: List[Dict[str, Any]], top: int) -> List[Dict[str, Any]]:
    """Companies with a growth percentage and real lobbying in the latest quarter, biggest growth first
    (ties: bigger latest spend, then ticker, so the order is deterministic)."""
    ok = [e for e in entries
          if e["lobbying"] and e["lobbying"].get("growth_pct") is not None
          and e["lobbying"]["latest_usd"] >= config.GOVDATA_MIN_LOBBYING_USD]
    ok.sort(key=lambda e: (-e["lobbying"]["growth_pct"], -e["lobbying"]["latest_usd"], e["ticker"]))
    return ok[:top]


def build(today: date, max_lookups: int, top: int) -> Dict[str, Any]:
    govdata.failures.clear()
    names = universe()
    entries: List[Dict[str, Any]] = []
    looked_up = skipped = 0
    for c in names:
        key = f"govdata_lobbying:{govdata.normalize_name(c['name'])}"
        cached = govdata._cache_get(key, today) is not None  # noqa: SLF001
        if not cached and looked_up >= max_lookups:
            skipped += 1
            continue
        spend = govdata.lobbying(c["name"], today)
        looked_up += 0 if cached else 1
        entries.append({"ticker": c["ticker"], "name": c["name"],
                        "lobbying": govdata.lobbying_growth(spend, today) if spend else None})
    with_data = [e for e in entries if e["lobbying"]]
    return {"generated": today.isoformat(), "quarters": govdata.last_complete_quarters(today, 2),
            "companies_in_universe": len(names), "checked": len(entries), "with_lobbying_data": len(with_data),
            "skipped_by_cap": skipped, "lookup_failures": list(govdata.failures[:20]),
            "top": rank(entries, top)}


def render(report: Dict[str, Any]) -> str:
    q = report["quarters"]
    lines = [f"# Lobbying Spending Growth screen ({report['generated']})", "",
             f"Latest complete quarter {q[0]} vs {q[1]}. Read-only report, nothing is traded.", "",
             f"- Companies seen in Congress/insider filings: {report['companies_in_universe']}",
             f"- Checked: {report['checked']} ({report['with_lobbying_data']} with lobbying data); "
             f"{report['skipped_by_cap']} skipped (lookup cap)",
             f"- Lookup failures: {len(report['lookup_failures'])}", ""]
    if report["top"]:
        lines += [f"| # | Ticker | Company | {q[1]} | {q[0]} | Growth |", "|---|---|---|---:|---:|---:|"]
        for i, e in enumerate(report["top"], 1):
            g = e["lobbying"]
            lines.append(f"| {i} | {e['ticker']} | {e['name']} | ${g['prior_usd']:,} | ${g['latest_usd']:,} | "
                         f"{g['growth_pct']:+.0f}% |")
    else:
        lines.append("No company qualified yet (needs lobbying in both quarters and a prior quarter of at least "
                     f"${config.GOVDATA_MIN_LOBBYING_USD:,}).")
    if report["lookup_failures"]:
        lines += ["", "## Lookup failures (first 20)"] + [f"- {f}" for f in report["lookup_failures"]]
    lines += ["", "Check a few rows against https://lda.senate.gov before trusting the screen: names are matched "
              "exactly, and a company that lobbies under a subsidiary or trade-group name is missed."]
    return "\n".join(lines) + "\n"


def main(argv: Optional[List[str]] = None) -> None:
    logging.basicConfig(level=logging.INFO, format=config.LOG_FORMAT)
    parser = argparse.ArgumentParser(description="Lobbying spending growth screen (read-only)")
    parser.add_argument("--max-lookups", type=int, default=400, help="new LDA lookups per run (cached ones are free)")
    parser.add_argument("--top", type=int, default=10)
    args = parser.parse_args(argv)
    db.init_db()
    report = build(date.today(), args.max_lookups, args.top)
    os.makedirs("reports", exist_ok=True)
    with open(REPORT_JSON, "w") as fh:
        json.dump(report, fh, indent=2)
    with open(REPORT_MD, "w") as fh:
        fh.write(render(report))
    print(render(report))


if __name__ == "__main__":
    main()
