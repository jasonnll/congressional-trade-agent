"""
src/catchup_preview.py
Read-only preview of the one-time Congress catch-up: scores the buys it would re-queue and shows the tier and size
each would get. Writes nothing to the ledger and places no orders. Usage: python -m src.catchup_preview
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone

from src import config
from src.ai_analyst import evaluate_filing_signal, usage_line
from src.house_clerk import load_committees
from src.ingestion import load_committee_overrides
from src.main import ET, _amount_low, _lag_days, assign_tier, catchup_eligible, position_size


def main() -> None:
    logging.basicConfig(level=logging.WARNING, format=config.LOG_FORMAT)
    today = datetime.now(timezone.utc).astimezone(ET).date()
    committees = {**load_committees(), **load_committee_overrides()}
    rows = catchup_eligible(today)
    results = []
    for row in rows:
        filing = dict(row, committees=committees.get(row["member_slug"], []))
        try:
            ev = evaluate_filing_signal(filing)
        except Exception as e:  # preview only: report and keep going
            results.append((row, None, None, None, f"error: {e}"[:120]))
            continue
        tier, note = assign_tier(row, ev.committee_match, ev.confidence_score) if ev.should_trade else (None, "")
        scored = dict(row, committee_match=int(ev.committee_match), confidence_score=ev.confidence_score)
        size = position_size(scored, tier) if tier else None
        results.append((row, ev, tier, size, ev.rationale.replace("|", "/").replace("\n", " ")))
    results.sort(key=lambda r: (-(r[1].confidence_score if r[1] else -1), -_amount_low(r[0])))
    approved = [r for r in results if r[2]]
    lines = [f"## Congress catch-up preview ({today}, rules {config.RULES_VERSION})", "",
             f"{len(rows)} buys re-checked; {len(approved)} would be approved for "
             f"${sum(r[3] for r in approved):,.0f} total (one position per stock per sleeve still applies).", "",
             "| Score | Buy? | Tier | Size | Ticker | Member | Owner | Amount | Traded | Lag | Rationale |",
             "|---|---|---|---|---|---|---|---|---|---|---|"]
    for row, ev, tier, size, why in results:
        lines.append(f"| {ev.confidence_score if ev else '-'} | {'yes' if tier else 'no'} | {tier or ''} | "
                     f"{f'${size:,.0f}' if size else ''} | {row['ticker']} | {row['member_name']} | {row['owner']} | "
                     f"{row['amount_range']} | {row['transaction_date']} | {_lag_days(row)}d | {why} |")
    lines += ["", f"AI usage: {usage_line()}"]
    text = "\n".join(lines)
    print(text)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a") as fh:
            fh.write(text + "\n")


if __name__ == "__main__":
    main()
