"""
src/scorecard.py
"Members vs S&P 500" dashboard data (2026-12-12): read from the backtest report (reports/backtest.json), which the
pipeline refreshes once per market day after the close (`python -m src.backtest --daily`). Read-only, no network,
no trading rule reads it.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict

from src import config

logger = logging.getLogger(__name__)


def scorecard() -> Dict[str, Any]:
    try:
        with open(config.TRACK_RECORD_PATH) as fh:
            report = json.load(fh)
    except (OSError, ValueError) as e:
        logger.warning("Backtest report unavailable for the scorecard: %s", e)
        return {"available": False}
    sc = report.get("scorecard")
    if not sc:
        return {"available": False, "generated_at": report.get("generated_at")}
    members = [dict(m, slug=slug) for slug, m in (sc.get("members") or {}).items()]
    members.sort(key=lambda m: -(m.get("avg_excess_pct") or 0))
    return {"available": True, "generated_at": report.get("generated_at"), "period": report.get("period"),
            "rules_version": report.get("rules_version"), "stake_per_buy": sc.get("stake_per_buy"),
            "last_close": sc.get("last_close"), "min_trades": config.TRACK_RECORD_MIN_TRADES,
            "all": sc.get("all") or {}, "members": members}
