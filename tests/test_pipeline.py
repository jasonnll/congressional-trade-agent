"""End-to-end pipeline runs against mocked Tracefour data, a mocked Claude client and a fake Alpaca client."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

from src import broker, config, database as db
from src.main import run_pipeline
from tests.conftest import FakeAI, FakeBroker, good_eval, make_filing

NOW = datetime.now(timezone.utc)
TODAY = (NOW - timedelta(hours=5)).date()  # close enough to ET for date math in fixtures
FRESH = (TODAY - timedelta(days=1)).isoformat()


def fresh_buy(**kw):
    kw.setdefault("transaction_date", (TODAY - timedelta(days=9)).isoformat())
    return make_filing(disclosure_date=FRESH, **kw)


def test_full_run_executes_and_is_idempotent():
    fb = FakeBroker()
    broker.set_trading_client(fb)
    ai = FakeAI(good_eval(8))
    stale = make_filing(trade_uid="old", ticker="AAPL", disclosure_date="2024-01-05", transaction_date="2023-12-10")
    filings = [fresh_buy(), stale]

    stats = run_pipeline(filings=filings, ai_client=ai, now=NOW)
    assert stats["new"] == 2 and stats["stale"] == 1 and stats["evaluated"] == 1 and stats["opened"] == 1
    assert len(fb.orders) == 1 and fb.orders[0].symbol == "NVDA"
    assert db.get_filing("old")["execution_status"] == "STALE"
    assert db.get_open_exposure() == config.MAX_NOTIONAL_PER_TRADE

    journal = Path(config.JOURNAL_PATH).read_text()
    assert "EXECUTED BUY" in journal and "PAPER" in journal

    stats2 = run_pipeline(filings=filings, ai_client=ai, now=NOW)
    assert stats2["new"] == 0 and stats2["opened"] == 0
    assert len(fb.orders) == 1 and len(ai.calls) == 1


def test_market_closed_keeps_signal_pending_then_executes():
    fb = FakeBroker(market_open=False)
    broker.set_trading_client(fb)
    run_pipeline(filings=[fresh_buy()], ai_client=FakeAI(good_eval()), now=NOW)
    assert db.get_filing(fresh_buy()["trade_uid"])["execution_status"] == "PENDING" and fb.orders == []

    fb.market_open = True
    stats = run_pipeline(filings=[fresh_buy()], ai_client=FakeAI(good_eval()), now=NOW)
    assert stats["opened"] == 1 and len(fb.orders) == 1


def test_low_score_is_rejected(monkeypatch):
    monkeypatch.setattr(config, "REJECTED_SLEEVE_ENABLED", False)  # the REJECTED sleeve is tested in test_rejected_sleeve.py
    fb = FakeBroker()
    broker.set_trading_client(fb)
    run_pipeline(filings=[fresh_buy()], ai_client=FakeAI(good_eval(5)), now=NOW)
    assert db.get_filing(fresh_buy()["trade_uid"])["execution_status"] == "REJECTED" and fb.orders == []


def test_missing_ai_key_defers_without_losing_signal(monkeypatch):
    monkeypatch.setattr(config, "ANTHROPIC_API_KEY", "")
    broker.set_trading_client(FakeBroker())
    run_pipeline(filings=[fresh_buy()], now=NOW)
    assert db.get_filing(fresh_buy()["trade_uid"])["execution_status"] == "AI_RETRY"


def test_politician_sell_exits_mirror_position_with_pdt_guard():
    fb = FakeBroker(equity=10000)
    broker.set_trading_client(fb)
    run_pipeline(filings=[fresh_buy()], ai_client=FakeAI(good_eval()), now=NOW)

    sell = fresh_buy(trade_uid="pelosi-sell", action="SELL")
    run_pipeline(filings=[sell], ai_client=FakeAI(good_eval()), now=NOW)
    pos = db.get_all_open_positions()[0]
    assert pos["pending_exit_reason"] == "POLITICIAN_SELL" and fb.closed == []  # opened today, equity < $25k

    with db.get_db_connection() as conn:
        conn.execute("UPDATE active_positions SET opened_at = datetime('now', '-2 day')")
    stats = run_pipeline(filings=[sell], ai_client=FakeAI(good_eval()), now=NOW)
    assert stats["pol_exits"] == 1 and fb.closed == ["NVDA"] and db.get_all_open_positions() == []


def test_time_stop_closes_old_positions():
    fb = FakeBroker()
    broker.set_trading_client(fb)
    standard = good_eval(8).model_copy(update={"committee_match": False})  # STANDARD tier hold
    run_pipeline(filings=[fresh_buy()], ai_client=FakeAI(standard), now=NOW)
    hold = config.TIERS["STANDARD"]["time_stop_days"]
    with db.get_db_connection() as conn:
        conn.execute("UPDATE active_positions SET opened_at = datetime('now', ?)", (f"-{hold - 1} day",))
    assert run_pipeline(filings=[], now=NOW)["time_exits"] == 0  # still inside the hold
    with db.get_db_connection() as conn:
        conn.execute("UPDATE active_positions SET opened_at = datetime('now', ?)", (f"-{hold + 1} day",))
    stats = run_pipeline(filings=[], now=NOW)
    assert stats["time_exits"] == 1 and fb.closed == ["NVDA"]


def test_exposure_cap_stops_new_buys():
    fb = FakeBroker(cash=100000)
    broker.set_trading_client(fb)
    cap = int(config.MAX_SLEEVE_EXPOSURE // config.MAX_NOTIONAL_PER_TRADE)
    filings = [fresh_buy(trade_uid=f"uid-{i}", ticker=f"T{chr(65 + i)}",
                         transaction_date=(TODAY - timedelta(days=2 + i % 10)).isoformat()) for i in range(cap + 3)]
    stats = run_pipeline(filings=filings, ai_client=FakeAI(good_eval()), now=NOW)
    assert stats["opened"] == cap
    assert db.get_open_exposure() <= config.MAX_SLEEVE_EXPOSURE
    assert len(db.get_filings_by_status("PENDING")) == 3


def test_no_broker_keys_skips_trading_gracefully(monkeypatch):
    monkeypatch.setattr(config, "ALPACA_API_KEY", "")
    stats = run_pipeline(filings=[fresh_buy()], ai_client=FakeAI(good_eval()), now=NOW)
    assert stats["opened"] == 0
    assert db.get_filing(fresh_buy()["trade_uid"])["execution_status"] == "PENDING"


def test_one_unreadable_stock_is_deferred_and_the_run_finishes(monkeypatch):
    """2026-12-01: an asset the Alpaca library couldn't parse (TXSE) aborted the run after two buys had filled."""
    fb = FakeBroker()
    real_asset = fb.get_asset

    def get_asset(symbol):
        if symbol == "ET":
            raise ValueError("1 validation error for Asset\nexchange ...")
        return real_asset(symbol)

    fb.get_asset = get_asset
    broker.set_trading_client(fb)
    filings = [fresh_buy(trade_uid="bad", ticker="ET", amount_range="$1,000,001 - $5,000,000", amount_min=1000001),
               fresh_buy(trade_uid="good", ticker="NVDA")]
    stats = run_pipeline(filings=filings, ai_client=FakeAI(good_eval(8)), now=NOW)
    assert stats["opened"] == 1 and [o.symbol for o in fb.orders] == ["NVDA"]
    bad = db.get_filing("bad")
    assert bad["execution_status"] == "PENDING" and "unexpected error" in bad["execution_note"]
    journal = Path(config.JOURNAL_PATH).read_text()
    assert "ET (unexpected error: ValueError: 1 validation error for Asset)" in journal


def test_unexpected_error_in_buy_checks_is_contained(monkeypatch):
    from src import main
    broker.set_trading_client(FakeBroker())
    real = main.liquidity_problem
    monkeypatch.setattr(main, "liquidity_problem", lambda t, *a: (_ for _ in ()).throw(RuntimeError("boom")) if t == "ET" else real(t, *a))
    filings = [fresh_buy(trade_uid="bad", ticker="ET", amount_range="$1,000,001 - $5,000,000", amount_min=1000001),
               fresh_buy(trade_uid="good", ticker="NVDA")]
    stats = run_pipeline(filings=filings, ai_client=FakeAI(good_eval(8)), now=NOW)
    assert stats["opened"] == 1 and db.get_filing("bad")["execution_status"] == "PENDING"
    assert "ET (unexpected error, will retry: RuntimeError: boom)" in Path(config.JOURNAL_PATH).read_text()


def test_unexpected_error_selling_keeps_the_position_queued():
    fb = FakeBroker()
    broker.set_trading_client(fb)
    run_pipeline(filings=[fresh_buy()], ai_client=FakeAI(good_eval()), now=NOW)
    fb.close_position = lambda symbol: (_ for _ in ()).throw(ValueError("unparseable response"))
    sell = fresh_buy(trade_uid="s1", action="SELL", amount_range="$1,001 - $15,000", amount_min=1001)
    run_pipeline(filings=[sell], ai_client=FakeAI(good_eval()), now=NOW + timedelta(days=1))
    [pos] = db.get_all_open_positions()
    assert pos["pending_exit_reason"]
    assert "Exit failed, will retry*: NVDA (unexpected error: ValueError" in Path(config.JOURNAL_PATH).read_text()
