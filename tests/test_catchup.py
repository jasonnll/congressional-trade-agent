"""One-time Congress catch-up (2026-12-02): recent STALE Congress buys re-checked and sent to the AI once."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from src import broker, config, database as db
from src.main import congress_catchup, run_pipeline
from tests.conftest import FakeAI, FakeBroker, good_eval, make_filing

NOW = datetime.now(timezone.utc)
TODAY = (NOW - timedelta(hours=5)).date()


def d(n: int) -> str:
    return (TODAY - timedelta(days=n)).isoformat()


def stale(uid, disclosed=20, traded=45, amount_min=50001, amount="$50,001 - $100,000", **kw):
    f = make_filing(trade_uid=uid, disclosure_date=d(disclosed), transaction_date=d(traded),
                    amount_range=amount, amount_min=amount_min, ticker=kw.pop("ticker", uid.upper()[:4]), **kw)
    db.record_filing(f, "STALE", "old")
    return f


def test_catchup_requeues_eligible_rows_once_and_they_trade():
    stale("ok")                                   # 20d since disclosure, traded 45d ago (lag 25): eligible
    stale("old", disclosed=40, traded=55)         # disclosed too long ago
    stale("ancient", disclosed=10, traded=70)     # trade older than 60 days (and lag 60 > 45)
    stale("tiny", amount_min=1001, amount="$1,001 - $15,000", owner="Dependent")  # fails today's minimum
    log = []
    assert congress_catchup(TODAY, log) == 1
    assert db.get_filing("ok")["execution_status"] == "AWAITING_AI"
    assert {db.get_filing(u)["execution_status"] for u in ("old", "ancient", "tiny")} == {"STALE"}
    assert congress_catchup(TODAY, log) == 0      # one time only

    fb = FakeBroker()
    broker.set_trading_client(fb)
    run_pipeline(filings=[], ai_client=FakeAI(good_eval(8)), now=NOW)
    row = db.get_filing("ok")
    assert row["execution_status"] == "EXECUTED" and len(fb.orders) == 1
    assert row["rules_version"] == config.RULES_VERSION


def test_catchup_skips_batch_rebalances():
    for i in range(config.BATCH_FILING_MIN_TRADES):
        stale(f"b{i}", ticker=f"T{i}")
    assert congress_catchup(TODAY, []) == 0


def test_catchup_signal_expiry_counts_from_catchup_date():
    stale("ok")
    congress_catchup(TODAY, [])
    later = NOW + timedelta(days=config.PENDING_SIGNAL_TTL_DAYS - 1)
    fb = FakeBroker()
    broker.set_trading_client(fb)
    run_pipeline(filings=[], ai_client=FakeAI(good_eval(8)), now=later)
    assert db.get_filing("ok")["execution_status"] == "EXECUTED"
