"""LOBBYING sleeve (2026-12-19): picks from the committed Lobbying Growth report, $200 each, off by default."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from src import broker, config, database as db, lobbying_sleeve
from src.main import run_pipeline
from tests.conftest import FakeAI, FakeBroker, good_eval

NOW = datetime(2026, 12, 21, 16, 0, tzinfo=timezone.utc)  # a Monday, 11:00 ET
TODAY = NOW.date()


def entry(ticker, pct, latest=900_000, prior=300_000):
    return {"ticker": ticker, "name": f"{ticker} Corp",
            "lobbying": {"latest": "2026Q3", "prior": "2026Q2", "latest_usd": latest, "prior_usd": prior,
                         "growth_pct": pct}}


@pytest.fixture
def report(tmp_path, monkeypatch):
    path = tmp_path / "lobbying_growth.json"
    monkeypatch.setattr(config, "LOBBYING_REPORT_PATH", str(path))
    monkeypatch.setattr(config, "LOBBYING_SLEEVE_ENABLED", True)

    def write(top, generated=None):
        path.write_text(json.dumps({"generated": (generated or TODAY).isoformat(), "top": top}))
    write([entry("AAA", 200.0), entry("BBB", 150.0), entry("CCC", 120.0)])
    return write


def held():
    return [p for p in db.get_all_open_positions() if p["signal_tier"] == "LOBBYING"]


def test_disabled_by_default_and_queues_nothing(report, monkeypatch):
    monkeypatch.setattr(config, "LOBBYING_SLEEVE_ENABLED", False)
    broker.set_trading_client(FakeBroker(cash=100_000))
    stats = run_pipeline(filings=[], ai_client=FakeAI(good_eval()), now=NOW)
    assert stats["lobbying_queued"] == 0 and held() == []


def test_the_shipped_default_is_off():
    assert config.LOBBYING_SLEEVE_ENABLED is False  # no fixture here: the real default


def test_picks_are_bought_at_200_with_a_90_day_hold_and_no_ai_call(report):
    broker.set_trading_client(FakeBroker(cash=100_000))
    ai = FakeAI(good_eval(9))
    stats = run_pipeline(filings=[], ai_client=ai, now=NOW)
    assert stats["lobbying_queued"] == 3 and ai.calls == []
    assert sorted(p["ticker"] for p in held()) == ["AAA", "BBB", "CCC"]
    assert all(p["notional_amount"] == 200 and p["time_stop_days"] == 90 for p in held())
    row = db.get_filing(f"lobbying|{TODAY.isoformat()}|AAA")
    assert row["filer_type"] == "lobbying" and row["rules_version"] == config.RULES_VERSION
    assert "+200%" in row["amount_range"]
    assert db.get_open_exposure("STANDARD") == 0  # its own budget


def test_the_same_report_is_never_bought_twice(report):
    broker.set_trading_client(FakeBroker(cash=100_000))
    run_pipeline(filings=[], ai_client=FakeAI(good_eval()), now=NOW)
    stats = run_pipeline(filings=[], ai_client=FakeAI(good_eval()), now=NOW + timedelta(hours=3))
    assert stats["lobbying_queued"] == 0 and len(held()) == 3


def test_a_stale_or_missing_report_queues_nothing_and_is_flagged(report):
    report([entry("AAA", 200.0)], generated=TODAY - timedelta(days=config.LOBBYING_REPORT_MAX_AGE_DAYS + 1))
    log, health = [], {}
    assert lobbying_sleeve.queue_picks(TODAY, log, health=health) == 0
    assert health["lobbying"]["ok"] is False and "no fresh report" in log[0]
    import os
    os.remove(config.LOBBYING_REPORT_PATH)
    assert lobbying_sleeve.queue_picks(TODAY, [], health={}) == 0


def test_a_future_dated_or_malformed_report_is_ignored(report):
    report([entry("AAA", 200.0)], generated=TODAY + timedelta(days=3))
    assert lobbying_sleeve.queue_picks(TODAY, [], health={}) == 0
    open(config.LOBBYING_REPORT_PATH, "w").write("{not json")
    assert lobbying_sleeve.queue_picks(TODAY, [], health={}) == 0


def test_never_queues_past_the_budget_and_biggest_growth_goes_first(report, monkeypatch):
    monkeypatch.setattr(config, "LOBBYING_SLEEVE_EXPOSURE", 400.0)
    monkeypatch.setitem(config.SLEEVE_CAPS, "LOBBYING", 400.0)
    broker.set_trading_client(FakeBroker(cash=100_000))
    run_pipeline(filings=[], ai_client=FakeAI(good_eval()), now=NOW)
    assert sorted(p["ticker"] for p in held()) == ["AAA", "BBB"]  # the report is already ranked, best first


def test_index_and_cash_tickers_are_never_picked(report):
    report([entry("SPY", 500.0), entry("AAA", 200.0)])
    assert lobbying_sleeve.queue_picks(TODAY, [], health={}) == 1


def test_adding_the_sleeve_does_not_change_the_sector_cap_of_the_others():
    assert "LOBBYING" in config.SECTOR_CAP_EXEMPT_SLEEVES
    # the cap is computed from the non-exempt sleeves only
    total = sum(cap for k, cap in config.SLEEVE_CAPS.items() if k not in config.SECTOR_CAP_EXEMPT_SLEEVES)
    assert set(k for k in config.SLEEVE_CAPS if k not in config.SECTOR_CAP_EXEMPT_SLEEVES) == {"STANDARD", "HIGH", "INSIDER"}
    assert total == config.SLEEVE_CAPS["STANDARD"] + config.SLEEVE_CAPS["HIGH"] + config.SLEEVE_CAPS["INSIDER"]
