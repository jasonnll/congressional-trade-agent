"""Track-record rule (2026-12-05): Congress members whose past buys clearly trailed SPY get no size boost.

Reads the per-member results of the monthly backtest (reports/backtest.json, "by_member_slug"). A member "lags SPY"
when they have at least config.TRACK_RECORD_MIN_TRADES backtested buys under the current entry rules and the whole
95% bootstrap range of their average excess return is below zero. Missing file or too little history = neutral.
"""

from __future__ import annotations

import json
import logging
from typing import Any, Dict, Optional

from src import config

logger = logging.getLogger(__name__)


def _by_member() -> Dict[str, Dict[str, Any]]:
    try:
        with open(config.TRACK_RECORD_PATH) as fh:
            return json.load(fh).get("by_member_slug") or {}
    except (OSError, ValueError) as e:
        logger.warning("Track record unavailable (%s); no member is treated as lagging SPY", e)
        return {}


def lagging_spy(member_slug: Optional[str]) -> Optional[Dict[str, Any]]:
    """The member's backtest stats when they clearly trailed SPY, else None."""
    s = _by_member().get(member_slug or "")
    if not s:
        return None
    ci = s.get("excess_ci95_pct")
    if s.get("trades", 0) >= config.TRACK_RECORD_MIN_TRADES and ci and ci[1] < 0:
        return s
    return None


def describe(s: Dict[str, Any]) -> str:
    lo, hi = s["excess_ci95_pct"]
    return (f"track record: {s['trades']} past buys trailed SPY by {s['avg_excess_pct']:+.2f} pts "
            f"(95% range {lo:+.2f} to {hi:+.2f}), so no size boost")
