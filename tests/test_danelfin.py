"""Danelfin AI sleeve (2026-12-04): AI Score 10 picks bought pick for pick, $200 each, own $5k budget, no filters."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

from src import broker, config, danelfin, database as db
from src import main as main_module
from src.main import run_pipeline
from tests.conftest import FakeAI, FakeBroker, good_eval

NOW = datetime(2026, 12, 7, 16, 0, tzinfo=timezone.utc)  # a Monday, 11:00 ET
TODAY = NOW.date()


class FakeDanelfin:
    """Stands in for requests: answers /ranking by date; days not in `by_date` have no ranking (HTTP 400)."""

    def __init__(self, by_date=None, status=200):
        self.by_date = by_date or {}
        self.status = status
        self.calls = []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append((url, dict(params or {}), dict(headers or {})))
        if self.status != 200:
            return SimpleNamespace(status_code=self.status, json=lambda: {})
        data = self.by_date.get(params["date"])
        if data is None:
            return SimpleNamespace(status_code=400, json=lambda: {})
        return SimpleNamespace(status_code=200, json=lambda: data)


def scores(n, start=0, strength=7):
    return {f"T{i:03d}": {"aiscore": 10, "fundamental": strength, "technical": strength, "sentiment": strength,
                          "low_risk": strength} for i in range(start, start + n)}


@pytest.fixture
def api(monkeypatch):
    monkeypatch.setattr(config, "DANELFIN_API_KEY", "test-danelfin")
    monkeypatch.setattr(config, "DANELFIN_NEW_BUYS_ENABLED", True)  # off since 2027-01-21; these test the buying path
    monkeypatch.setattr(danelfin, "_sleep", lambda s: None)
    fake = FakeDanelfin({TODAY.isoformat(): scores(3)})
    monkeypatch.setattr(danelfin, "_http", fake)
    return fake


def danelfin_positions():
    return [p for p in db.get_all_open_positions() if p["signal_tier"] == "DANELFIN"]


def test_picks_are_bought_at_200_in_their_own_sleeve_without_any_ai_call(api):
    fb = FakeBroker(cash=100_000)
    broker.set_trading_client(fb)
    ai = FakeAI(good_eval(9))
    stats = run_pipeline(filings=[], ai_client=ai, now=NOW)
    held = danelfin_positions()
    assert sorted(p["ticker"] for p in held) == ["T000", "T001", "T002"]
    assert all(p["notional_amount"] == 200 and p["time_stop_days"] == 90 for p in held)
    assert ai.calls == [] and stats["danelfin_queued"] == 3
    assert api.calls[0][1] == {"date": TODAY.isoformat(), "aiscore": 10, "asset": "stock"}
    assert api.calls[0][2]["x-api-key"] == "test-danelfin"
    row = db.get_filing(f"danelfin|{TODAY.isoformat()}|T000")
    assert row["filer_type"] == "danelfin" and row["rules_version"] == config.RULES_VERSION
    assert db.get_open_exposure("STANDARD") == 0  # never touches the Congress budgets


def test_the_ranking_is_fetched_once_per_day(api):
    broker.set_trading_client(FakeBroker(cash=100_000))
    run_pipeline(filings=[], now=NOW, ai_client=FakeAI(good_eval()))
    run_pipeline(filings=[], now=NOW + timedelta(hours=3), ai_client=FakeAI(good_eval()))
    assert len(api.calls) == 1
    assert len(danelfin_positions()) == 3  # the second run doesn't buy the same picks again


def test_falls_back_to_the_latest_ranking_when_todays_is_not_out(api):
    friday = (TODAY - timedelta(days=3)).isoformat()
    api.by_date = {friday: scores(2)}
    broker.set_trading_client(FakeBroker(cash=100_000))
    run_pipeline(filings=[], now=NOW, ai_client=FakeAI(good_eval()))
    assert [c[1]["date"] for c in api.calls] == [TODAY.isoformat(), friday]  # the weekend is skipped
    assert db.get_filing(f"danelfin|{friday}|T000")["transaction_date"] == friday
    # Later the same day, today's ranking is tried again (one call), the cached Friday ranking is not re-fetched.
    run_pipeline(filings=[], now=NOW + timedelta(hours=3), ai_client=FakeAI(good_eval()))
    assert [c[1]["date"] for c in api.calls][2:] == [TODAY.isoformat()]


def test_the_sleeve_never_queues_past_its_5000_budget(api):
    api.by_date = {TODAY.isoformat(): scores(40)}
    broker.set_trading_client(FakeBroker(cash=100_000))
    run_pipeline(filings=[], now=NOW, ai_client=FakeAI(good_eval()))
    assert len(danelfin_positions()) == 25 and db.get_open_exposure("DANELFIN") == 5000
    pending = [r for r in db.get_filings_by_status("PENDING") if r["signal_tier"] == "DANELFIN"]
    assert pending == []  # the other 15 wait for room instead of piling up as expiring rows


def test_best_sub_scores_are_queued_first_when_there_is_no_room_for_all(api, monkeypatch):
    monkeypatch.setattr(config, "DANELFIN_SLEEVE_EXPOSURE", 400.0)
    api.by_date = {TODAY.isoformat(): {**scores(3, strength=5), "BEST": {"aiscore": 10, "fundamental": 9,
                                                                         "technical": 9, "sentiment": 9,
                                                                         "low_risk": 9}}}
    broker.set_trading_client(FakeBroker(cash=100_000))
    run_pipeline(filings=[], now=NOW, ai_client=FakeAI(good_eval()))
    assert sorted(p["ticker"] for p in danelfin_positions()) == ["BEST", "T000"]


def test_portfolio_filters_do_not_apply_to_danelfin(api, monkeypatch):
    calls = []
    monkeypatch.setattr(main_module, "liquidity_problem", lambda t: calls.append(t) or "illiquid")
    monkeypatch.setattr(main_module, "sector_problem", lambda t, s: calls.append(t) or "sector cap")
    db.set_meta("risk_state", json.dumps({"paused": True, "excess_pct": -20.0}))
    broker.set_trading_client(FakeBroker(cash=100_000))
    run_pipeline(filings=[], now=NOW, ai_client=FakeAI(good_eval()))
    assert len(danelfin_positions()) == 3 and calls == []


def test_danelfin_positions_sell_at_90_days_without_extension(api):
    broker.set_trading_client(FakeBroker(cash=100_000))
    run_pipeline(filings=[], now=NOW, ai_client=FakeAI(good_eval()))
    pos = danelfin_positions()[0]
    later = main_module._parse_ts(pos["opened_at"]) + timedelta(days=91)  # opened_at is the real clock, not NOW
    # A newer Congress buy of the same stock would extend a Congress position; not this one.
    monkeypatch_support = main_module.still_supported
    try:
        main_module.still_supported = lambda p, now: {"member_name": "X", "member_slug": "x",
                                                      "disclosure_date": "2026-12-20"}
        main_module.queue_time_stops(later, [])
    finally:
        main_module.still_supported = monkeypatch_support
    reasons = {p["ticker"]: p["pending_exit_reason"] for p in db.get_all_open_positions()}
    assert reasons[pos["ticker"]] == "TIME_STOP_90D"


def test_a_stock_the_broker_refused_is_not_retried(api):
    broker.set_trading_client(FakeBroker(cash=100_000))
    run_pipeline(filings=[], now=NOW, ai_client=FakeAI(good_eval()))
    pos = danelfin_positions()[0]
    db.record_position_closed(pos["id"], exit_reason="MANUAL_CLOSE", exit_order_id="x")
    db.record_filing({"trade_uid": "danelfin|old|EUR1", "member_slug": "danelfin-ai", "member_name": "Danelfin AI", "ticker": "EUR1",
                      "action": "BUY", "transaction_date": "2026-12-01", "disclosure_date": "2026-12-01",
                      "filer_type": "danelfin"}, "SKIPPED", "asset not tradable")
    assert "EUR1" in danelfin._waiting_or_held()
    assert pos["ticker"] not in danelfin._waiting_or_held()  # a closed pick may be bought again while rated 10


def test_no_key_leaves_the_sleeve_idle(monkeypatch):
    monkeypatch.setattr(config, "DANELFIN_API_KEY", "")
    fake = FakeDanelfin({TODAY.isoformat(): scores(3)})
    monkeypatch.setattr(danelfin, "_http", fake)
    broker.set_trading_client(FakeBroker(cash=100_000))
    run_pipeline(filings=[], now=NOW, ai_client=FakeAI(good_eval()))
    assert fake.calls == [] and danelfin_positions() == []


def test_a_refused_key_is_a_source_failure_not_an_empty_ranking(api):
    api.status = 403
    broker.set_trading_client(FakeBroker(cash=100_000))
    run_pipeline(filings=[], now=NOW, ai_client=FakeAI(good_eval()))
    health = json.loads(db.get_meta("source_health"))
    assert health["danelfin"]["ok"] is False and "DANELFIN_API_KEY" in health["danelfin"]["errors"][0]
    assert danelfin_positions() == []
    assert "SOURCE FAILED: danelfin" in open(config.JOURNAL_PATH).read()


def test_daily_call_cap(api, monkeypatch):
    monkeypatch.setattr(config, "DANELFIN_MAX_CALLS_PER_DAY", 2)
    api.by_date = {}
    log = []
    assert danelfin.queue_picks(TODAY, log) == 0
    assert len(api.calls) == 2 and "not readable" in log[-1]


def test_parse_ranking_accepts_both_documented_shapes():
    by_ticker = {"NVDA": {"aiscore": "10", "fundamental": "8"}, "bad ticker": {"aiscore": 10}}
    by_date = {"2026-12-04": by_ticker}
    assert danelfin.parse_ranking(by_ticker, "2026-12-04") == danelfin.parse_ranking(by_date, "2026-12-04")
    assert set(danelfin.parse_ranking(by_ticker, "2026-12-04")) == {"NVDA"}
    assert danelfin.parse_ranking(by_ticker, "2026-12-04")["NVDA"]["aiscore"] == 10.0


def test_no_new_picks_while_new_buys_are_off(api, monkeypatch):
    monkeypatch.setattr(config, "DANELFIN_NEW_BUYS_ENABLED", False)  # the default since 2027-01-21
    broker.set_trading_client(FakeBroker(cash=100_000))
    run_pipeline(filings=[], ai_client=FakeAI(good_eval(9)), now=NOW)
    assert danelfin_positions() == [] and api.calls == []
