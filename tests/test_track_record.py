"""Track-record rule (2026-12-05): members clearly behind SPY in the backtest get no size boost."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from src import config, track_record
from src.main import assign_tier, position_size
from tests.conftest import make_filing

TODAY = (datetime.now(timezone.utc) - timedelta(hours=5)).date()


def buy(member="john-hickenlooper", amount_min=250001, lag=10, committee=False, score=7):
    return make_filing(trade_uid="u", member_slug=member, disclosure_date=(TODAY - timedelta(days=1)).isoformat(),
                       transaction_date=(TODAY - timedelta(days=1 + lag)).isoformat(),
                       amount_range="$250,001 - $500,000", amount_min=amount_min,
                       committee_match=committee, confidence_score=score)


@pytest.fixture
def history(tmp_path, monkeypatch):
    stats = {
        "john-hickenlooper": {"trades": 26, "avg_excess_pct": -18.67, "excess_ci95_pct": [-29.03, -8.56]},
        "few-trades": {"trades": 9, "avg_excess_pct": -20.0, "excess_ci95_pct": [-30.0, -10.0]},
        "noisy-member": {"trades": 64, "avg_excess_pct": -0.2, "excess_ci95_pct": [-4.7, 4.51]},
    }
    path = tmp_path / "bt.json"
    path.write_text(json.dumps({"by_member_slug": stats}))
    monkeypatch.setattr(config, "TRACK_RECORD_PATH", str(path))


def test_only_a_clear_laggard_with_enough_history_is_flagged(history):
    assert track_record.lagging_spy("john-hickenlooper")["trades"] == 26
    assert track_record.lagging_spy("few-trades") is None      # under 10 buys: not enough history
    assert track_record.lagging_spy("noisy-member") is None    # range includes zero: not clearly behind
    assert track_record.lagging_spy("unknown") is None


def test_laggard_never_goes_high_and_buys_the_smallest_size(history):
    row = buy(committee=True, score=9)  # would be HIGH: $250k+ with a committee match
    tier, note = assign_tier(row, committee_match=True, score=9)
    assert tier == "STANDARD" and "trailed SPY" in note
    assert position_size(row, "STANDARD") == config.CONGRESS_SIZE_BY_AMOUNT[-1][1]
    assert position_size(row, "HIGH") == config.CONGRESS_SIZE_BY_AMOUNT[-1][1]  # a HIGH row queued earlier


def test_laggard_leader_is_not_high(history, monkeypatch):
    import src.main as main_module
    monkeypatch.setattr(main_module, "load_leaders", lambda: {"john-hickenlooper": ["Chair"]})
    assert assign_tier(buy(), committee_match=False, score=7)[0] == "STANDARD"


def test_other_members_keep_their_boosts(history):
    row = buy(member="noisy-member", committee=True, score=9)
    assert assign_tier(row, committee_match=True, score=9) == ("HIGH", "")
    # Flat $15,001+ size since 2027-01-21 (the committee step no longer lifts a $15,001+ buy); HIGH is the boost left.
    assert position_size(dict(row, amount_min=50001), "STANDARD") == 100
    assert position_size(dict(row, amount_min=50001), "HIGH") == 250


def test_missing_backtest_is_neutral(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "TRACK_RECORD_PATH", str(tmp_path / "missing.json"))
    assert track_record.lagging_spy("john-hickenlooper") is None


def test_insiders_are_not_affected(history):
    row = make_filing(trade_uid="i", member_slug="john-hickenlooper", filer_type="insider")
    assert assign_tier(row, committee_match=False, score=7)[0] == "INSIDER"
