"""AI-rejected sleeve (2026-12-11): buys the AI said no to are still bought, in their own REJECTED sleeve."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import src.main as main_module
from src import ai_analyst, broker, config, database as db, performance
from src.main import run_pipeline
from tests.conftest import FakeAI, FakeBroker, good_eval, make_filing

NOW = datetime.now(timezone.utc)
TODAY = (NOW - timedelta(hours=5)).date()
FRESH = (TODAY - timedelta(days=1)).isoformat()
TRADED = (TODAY - timedelta(days=9)).isoformat()


def no(score: int = 5, index_or_cash: bool = False) -> FakeAI:
    return FakeAI(ai_analyst.TradeEvaluation(should_trade=False, confidence_score=score, committee_match=False,
                                             is_index_or_cash=index_or_cash, rationale="Weak signal."))


def congress(uid="c1", ticker="NVDA", **kw):
    kw.setdefault("disclosure_date", FRESH)
    kw.setdefault("transaction_date", TRADED)
    return make_filing(trade_uid=uid, ticker=ticker, **kw)


def insider(uid="i1", ticker="AMD"):
    return make_filing(trade_uid=uid, member_slug=f"ceo-{uid}", filer_type="insider", ticker=ticker,
                       disclosure_date=FRESH, transaction_date=FRESH, amount_range="$500,000", amount_min=500000,
                       signal_context={"is_officer": True, "is_director": False, "is_10b5_1": False})


def test_a_congress_rejection_is_bought_in_the_rejected_sleeve():
    fb = FakeBroker()
    broker.set_trading_client(fb)
    run_pipeline(filings=[congress()], ai_client=no(4), now=NOW)
    row = db.get_filing("c1")
    assert row["should_trade"] == 0 and row["signal_tier"] == "REJECTED"  # still counted as an AI rejection
    [pos] = db.get_all_open_positions()
    assert pos["signal_tier"] == "REJECTED" and pos["time_stop_days"] == config.TIERS["STANDARD"]["time_stop_days"] == 180
    assert len(fb.orders) == 1 and fb.orders[0].notional == config.REJECTED_NOTIONAL
    performance.record_new_decisions()
    assert [o["decision"] for o in db.all_outcomes()] == ["REJECTED"]


def test_an_insider_rejection_gets_the_insider_hold():
    broker.set_trading_client(FakeBroker())
    run_pipeline(filings=[insider()], ai_client=no(6), now=NOW)
    [pos] = db.get_all_open_positions()
    assert pos["signal_tier"] == "REJECTED" and pos["time_stop_days"] == 180


def test_refusals_and_index_calls_are_not_mirrored():
    fb = FakeBroker()
    broker.set_trading_client(fb)
    run_pipeline(filings=[congress()], ai_client=FakeAI(good_eval(), stop_reason="refusal"), now=NOW)
    run_pipeline(filings=[congress(uid="c2", ticker="MSFT")], ai_client=no(2, index_or_cash=True), now=NOW)
    assert fb.orders == []
    assert db.get_filing("c2")["execution_status"] == "REJECTED"


def test_approved_buys_are_not_in_the_rejected_sleeve():
    broker.set_trading_client(FakeBroker())
    run_pipeline(filings=[congress()], ai_client=FakeAI(good_eval(8)), now=NOW)
    assert [p["signal_tier"] for p in db.get_all_open_positions()] != ["REJECTED"]


def test_the_sleeve_has_its_own_cap_and_no_sector_cap(monkeypatch):
    monkeypatch.setattr(config, "MAX_AI_EVALUATIONS_PER_RUN", 1000)
    checked = []
    monkeypatch.setattr(main_module, "sector_problem", lambda t, s: checked.append(t) or None)
    broker.set_trading_client(FakeBroker(cash=100_000))
    fits = int(config.SLEEVE_CAPS["REJECTED"] // config.REJECTED_NOTIONAL)
    filings = [congress(uid=f"r{i}", ticker=f"R{i:03d}", transaction_date=(TODAY - timedelta(days=2 + i % 10)).isoformat())
               for i in range(fits + 2)]
    run_pipeline(filings=filings, ai_client=no(5), now=NOW)
    assert db.get_open_exposure("REJECTED") == config.SLEEVE_CAPS["REJECTED"]
    assert len(db.get_filings_by_status("PENDING")) == 2 and checked == []
    # A full REJECTED sleeve doesn't block an approved buy.
    run_pipeline(filings=[congress(uid="ok", ticker="OK1")], ai_client=FakeAI(good_eval(8)), now=NOW)
    assert db.get_filing("ok")["execution_status"] == "EXECUTED" and checked == ["OK1"]


def test_rejected_positions_do_not_count_toward_the_sector_cap(monkeypatch):
    from src import sectors
    monkeypatch.setattr(sectors, "sector", lambda t: "Tech")
    db.record_filing(congress(uid="big"), "EXECUTED")
    db.record_position_opened("big", "nancy-pelosi", "BIG", "o1", 100_000, 1, signal_tier="REJECTED")
    assert main_module.sector_problem("NEW", 100) is None


def test_a_filer_sale_exits_the_rejected_position():
    broker.set_trading_client(FakeBroker())
    run_pipeline(filings=[congress()], ai_client=no(5), now=NOW)
    sale = congress(uid="sell1", action="SELL", disclosure_date=TODAY.isoformat())
    run_pipeline(filings=[sale], ai_client=no(5), now=NOW + timedelta(days=1))
    pos = db._rows("SELECT * FROM active_positions")[0]
    assert pos["exit_reason"] == "POLITICIAN_SELL" or pos["pending_exit_reason"] == "POLITICIAN_SELL"


def test_switched_off_rejections_stay_rejected(monkeypatch):
    monkeypatch.setattr(config, "REJECTED_SLEEVE_ENABLED", False)
    fb = FakeBroker()
    broker.set_trading_client(fb)
    run_pipeline(filings=[congress()], ai_client=no(5), now=NOW)
    assert db.get_filing("c1")["execution_status"] == "REJECTED" and fb.orders == []


def test_restarts_keep_the_rejected_label_on_insider_buys():
    """Until 2026-12-15 init_db moved AI-rejected insider buys into the INSIDER sleeve on the next run."""
    db.init_db()
    broker.set_trading_client(FakeBroker())
    run_pipeline(filings=[insider()], ai_client=no(6), now=NOW)
    db.init_db()
    assert db.get_filing("i1")["signal_tier"] == "REJECTED"
    assert [p["signal_tier"] for p in db.get_all_open_positions()] == ["REJECTED"]


def test_a_rejected_insider_buy_queued_overnight_stays_flat_sized():
    closed, fb = FakeBroker(market_open=False), FakeBroker()
    broker.set_trading_client(closed)
    run_pipeline(filings=[insider()], ai_client=no(6), now=NOW)
    assert db.get_filing("i1")["execution_status"] == "PENDING"
    broker.set_trading_client(fb)
    run_pipeline(filings=[], ai_client=no(6), now=NOW)  # the next run starts with init_db
    assert fb.orders[0].notional == config.REJECTED_NOTIONAL
    assert db.get_all_open_positions()[0]["signal_tier"] == "REJECTED"


def test_mislabeled_rejections_are_repaired_and_approved_buys_are_not_touched():
    broker.set_trading_client(FakeBroker())
    run_pipeline(filings=[insider()], ai_client=no(5), now=NOW)
    run_pipeline(filings=[insider(uid="i2", ticker="INTC")], ai_client=FakeAI(good_eval(8)), now=NOW)
    with db.get_db_connection() as conn:  # the damage the old migration did
        conn.execute("UPDATE processed_filings SET signal_tier = 'INSIDER'")
        conn.execute("UPDATE active_positions SET signal_tier = 'INSIDER'")
    db.init_db()
    assert {p["ticker"]: p["signal_tier"] for p in db.get_all_open_positions()} == {"AMD": "REJECTED", "INTC": "INSIDER"}


def test_open_congress_rejections_are_extended_with_their_twin():
    broker.set_trading_client(FakeBroker())
    run_pipeline(filings=[congress(), insider()], ai_client=no(4), now=NOW)
    with db.get_db_connection() as conn:  # opened under the old 90-day Congress hold
        conn.execute("UPDATE active_positions SET time_stop_days = 90 WHERE trade_uid = 'c1'")
    db.init_db()
    holds = {p["trade_uid"]: p["time_stop_days"] for p in db.get_all_open_positions()}
    assert holds["c1"] == config.TIERS["STANDARD"]["time_stop_days"] == 180
    assert all(v == 180 for v in holds.values())
