"""Long-hold exits (2026-11-28): winners held for long-term gains, losers harvested, sells only on strong signals."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from src import broker, config, database as db
from src.main import run_pipeline
from tests.conftest import FakeAI, FakeBroker, good_eval, make_filing

NOW = datetime.now(timezone.utc)
TODAY = (NOW - timedelta(hours=5)).date()
AI = FakeAI(good_eval(8).model_copy(update={"committee_match": False}))


def d(n: int) -> str:
    return (TODAY - timedelta(days=n)).isoformat()


def hold(ticker="NVDA", days=3):
    fb = FakeBroker(cash=100_000)
    broker.set_trading_client(fb)
    run_pipeline(filings=[make_filing(trade_uid="b", ticker=ticker, disclosure_date=d(1), transaction_date=d(8),
                                      amount_range="$15,001 - $50,000", amount_min=15001)], ai_client=AI, now=NOW)
    with db.get_db_connection() as conn:
        conn.execute("UPDATE active_positions SET opened_at = datetime('now', ?)", (f"-{days} day",))
    return fb


def set_prices(entry, last):
    with db.get_db_connection() as conn:
        conn.execute("UPDATE active_positions SET entry_price = ?, last_price = ?", (entry, last))


def full_sale(uid, member, ticker="NVDA", day=6, amount="$1,001 - $15,000", amount_min=1001, tx_code="S"):
    return make_filing(trade_uid=uid, member_slug=member, member_name=member, ticker=ticker, action="SELL",
                       disclosure_date=d(1), transaction_date=d(day), amount_range=amount, amount_min=amount_min,
                       signal_context={"tx_code": tx_code, "description": ""})


def test_three_members_selling_is_a_cluster_exit():
    fb = hold()
    sales = [full_sale("s1", "member-a"), full_sale("s2", "member-b", day=20)]
    assert run_pipeline(filings=sales, now=NOW)["pol_exits"] == 0 and fb.closed == []
    stats = run_pipeline(filings=[full_sale("s3", "member-c", day=40)], now=NOW)
    assert stats["pol_exits"] == 1 and fb.closed == ["NVDA"]
    assert db.all_positions()[0]["exit_reason"] == "CONGRESS_CLUSTER_SELL"


def test_partial_and_out_of_window_sales_do_not_make_a_cluster():
    fb = hold()
    sales = [full_sale("s1", "member-a", day=6), full_sale("s2", "member-b", day=8, tx_code="S (partial)"),
             full_sale("s3", "member-c", day=6 + config.CLUSTER_SELL_WINDOW_DAYS + 5)]
    assert run_pipeline(filings=sales, now=NOW)["pol_exits"] == 0 and fb.closed == []


def test_winner_at_its_hold_is_extended_to_long_term(monkeypatch):
    import src.performance as performance
    monkeypatch.setattr(performance, "update", lambda now, log=None: {})  # keep the prices the test sets
    fb = hold(days=config.TIME_STOP_DAYS + 1)
    set_prices(100.0, 130.0)
    stats = run_pipeline(filings=[], now=NOW)
    assert stats["time_exits"] == 0 and fb.closed == []
    assert db.get_all_open_positions()[0]["time_stop_days"] == config.LONG_TERM_HOLD_DAYS


def test_long_term_winner_rides_until_it_falls_below_entry(monkeypatch):
    import src.performance as performance
    monkeypatch.setattr(performance, "update", lambda now, log=None: {})
    fb = hold(days=config.LONG_TERM_HOLD_DAYS + 30)
    with db.get_db_connection() as conn:
        conn.execute("UPDATE active_positions SET time_stop_days = ?", (config.LONG_TERM_HOLD_DAYS,))
    set_prices(100.0, 140.0)
    assert run_pipeline(filings=[], now=NOW)["time_exits"] == 0
    set_prices(100.0, 95.0)
    assert run_pipeline(filings=[], now=NOW)["time_exits"] == 1 and fb.closed == ["NVDA"]


def test_rotation_skips_short_term_winners(monkeypatch):
    import src.performance as performance
    from src.main import rotation_allowed
    monkeypatch.setattr(performance, "update", lambda now, log=None: {})
    hold(days=30)
    set_prices(100.0, 120.0)
    pos = db.get_all_open_positions()[0]
    assert not rotation_allowed(pos, TODAY)
    set_prices(100.0, 90.0)
    assert rotation_allowed(db.get_all_open_positions()[0], TODAY)
    with db.get_db_connection() as conn:
        conn.execute("UPDATE active_positions SET opened_at = datetime('now', ?), last_price = 120",
                     (f"-{config.LONG_TERM_HOLD_DAYS + 1} day",))
    assert rotation_allowed(db.get_all_open_positions()[0], TODAY)


def test_old_rules_still_available(monkeypatch):
    monkeypatch.setattr(config, "LONG_HOLD_EXITS", False)
    fb = hold()
    assert run_pipeline(filings=[full_sale("s1", "nancy-pelosi")], now=NOW)["pol_exits"] == 1
    assert fb.closed == ["NVDA"]


def test_backtest_long_hold_scenario_runs():
    from datetime import date as _date
    from src import backtest
    db.init_db()
    db.record_filing(make_filing(trade_uid="bt", ticker="NVDA", disclosure_date=d(400), transaction_date=d(410),
                                 amount_range="$15,001 - $50,000", amount_min=15001), "EXECUTED")
    days = [(_date.fromisoformat(d(i))).isoformat() for i in range(420, -1, -1)]
    closes = {"NVDA": [(x, 100.0 + i * 0.1) for i, x in enumerate(days)], "SPY": [(x, 100.0) for x in days]}
    s = backtest.run(closes=closes, leaders={}, write=False)["scenarios"]["Long-hold exits (2026-11-28 rules)"]
    assert s["trades"] == 1 and s["open"] == 1   # a steady winner is still held past a year


# --- big winners are protected (2026-11-28.2) ----------------------------------------------------------------

def big_sale(uid, member="nancy-pelosi"):
    return full_sale(uid, member, amount="$50,001 - $100,000", amount_min=50001)


def test_filer_sale_keeps_a_big_winner_and_alerts():
    fb = hold()
    set_prices(100.0, 140.0)
    stats = run_pipeline(filings=[big_sale("s1")], now=NOW)
    assert stats["pol_exits"] == 0 and fb.closed == []
    alerts = open(config.ALERTS_PATH).read()
    assert "Kept NVDA" in alerts and "+40.0%" in alerts


def test_filer_sale_still_sells_an_ordinary_position():
    fb = hold()
    set_prices(100.0, 105.0)
    assert run_pipeline(filings=[big_sale("s1")], now=NOW)["pol_exits"] == 1 and fb.closed == ["NVDA"]


def test_cluster_still_sells_a_big_winner_and_alerts():
    fb = hold()
    set_prices(100.0, 140.0)
    run_pipeline(filings=[full_sale("s1", "member-a"), full_sale("s2", "member-b", day=10),
                          full_sale("s3", "member-c", day=12)], now=NOW)
    assert fb.closed == ["NVDA"]
    assert "Selling big winner NVDA" in open(config.ALERTS_PATH).read()


def test_rotation_never_sells_a_big_winner_and_alerts(monkeypatch):
    from src.main import rotate_out
    hold(days=config.LONG_TERM_HOLD_DAYS + 10)          # long-term, so rotation would otherwise be allowed
    set_prices(100.0, 160.0)
    row = {"ticker": "NEW", "trade_uid": "n1", "member_name": "Ro Khanna", "confidence_score": 10}
    log = []
    assert rotate_out(row, "STANDARD", TODAY, log) is False
    assert len(db.get_all_open_positions()) == 1
    from src import main
    assert any("budget is full" in a and "NVDA +60.0%" in a for a in main.alerts)


def test_rotation_sells_the_worst_performer_first(monkeypatch):
    from src.main import rotate_out
    fb = FakeBroker(cash=100_000)
    broker.set_trading_client(fb)
    for uid, t in (("a", "AAA"), ("b", "BBB")):
        run_pipeline(filings=[make_filing(trade_uid=uid, ticker=t, disclosure_date=d(1), transaction_date=d(8 + len(uid)),
                                          amount_range="$15,001 - $50,000", amount_min=15001)], ai_client=AI, now=NOW)
    with db.get_db_connection() as conn:
        conn.execute("UPDATE active_positions SET opened_at = datetime('now', '-10 day'), entry_price = 100")
        conn.execute("UPDATE active_positions SET last_price = 95 WHERE ticker = 'AAA'")
        conn.execute("UPDATE active_positions SET last_price = 70 WHERE ticker = 'BBB'")
    row = {"ticker": "NEW", "trade_uid": "n1", "member_name": "Ro Khanna", "confidence_score": 10}
    assert rotate_out(row, "STANDARD", TODAY, []) is True
    assert db._rows("SELECT ticker FROM active_positions WHERE exit_reason = 'ROTATED_OUT'")[0]["ticker"] == "BBB"


def test_alerts_are_sent_once():
    fb = hold()
    set_prices(100.0, 140.0)
    run_pipeline(filings=[big_sale("s1")], now=NOW)
    run_pipeline(filings=[], now=NOW)
    assert open(config.ALERTS_PATH).read() == ""
