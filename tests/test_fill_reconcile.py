"""Fills are recorded only once Alpaca reports the order done; partial (mid-fill) share counts get corrected."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Dict

from src import broker, database as db, performance
from tests.conftest import FakeBroker, make_filing


class OrderBook(FakeBroker):
    def __init__(self) -> None:
        super().__init__()
        self.book: Dict[str, SimpleNamespace] = {}

    def set(self, oid: str, status: str, qty: str, price: str = "10.00") -> None:
        self.book[oid] = SimpleNamespace(status=SimpleNamespace(value=status), filled_qty=qty,
                                         filled_avg_price=price, filled_at="2026-11-25T18:19:12")

    def get_order_by_id(self, order_id):
        return self.book[order_id]


def _open(uid: str, order_id: str, qty: float) -> int:
    db.record_filing(make_filing(trade_uid=uid, ticker="MNR"), "EXECUTED")
    db.record_position_opened(uid, "m", "MNR", order_id, 100.0, qty, signal_tier="INSIDER", time_stop_days=180)
    return db._rows("SELECT id FROM active_positions WHERE trade_uid = ?", (uid,))[0]["id"]


def _row(pid: int):
    return db._rows("SELECT * FROM active_positions WHERE id = ?", (pid,))[0]


def test_order_still_filling_is_not_recorded():
    ob = OrderBook()
    ob.set("o1", "partially_filled", "5", "7.82")
    broker.set_trading_client(ob)
    assert broker.get_order_fill("o1") is None
    assert broker.get_filled_qty("o1") == 0.0
    ob.set("o1", "filled", "12.786445012", "7.82")
    assert broker.get_order_fill("o1")["qty"] == 12.786445012
    assert broker.get_filled_qty("o1") == 12.786445012


def test_order_that_stopped_after_a_partial_fill_is_final():
    ob = OrderBook()
    ob.set("o1", "expired", "5", "7.82")
    broker.set_trading_client(ob)
    assert broker.get_order_fill("o1")["qty"] == 5.0


def test_mid_fill_share_count_is_corrected_once():
    """The 2026-12 ledger bug: MNR recorded 5 shares from a mid-fill read; the order filled 12.79."""
    ob = OrderBook()
    ob.set("buy-1", "partially_filled", "5", "7.82")
    broker.set_trading_client(ob)
    pid = _open("u1", "buy-1", 0.0)

    performance.reconcile_fills([])
    assert _row(pid)["entry_price"] is None  # still filling: nothing recorded

    db.update_position(pid, entry_price=7.82, filled_qty=5.0)  # a row saved by the old code
    ob.set("buy-1", "filled", "12.786445012", "7.82")
    log: list = []
    performance.reconcile_fills(log)
    r = _row(pid)
    assert (r["filled_qty"], r["fill_final"]) == (12.786445012, 1)
    assert any("Fill corrected" in line and "MNR" in line for line in log)

    ob.set("buy-1", "filled", "99", "1.00")  # final rows are never re-read
    performance.reconcile_fills([])
    assert _row(pid)["filled_qty"] == 12.786445012


def test_mid_fill_exit_count_is_corrected():
    ob = OrderBook()
    ob.set("buy-1", "filled", "25.572890025", "3.91")
    ob.set("sell-1", "filled", "25.572890025", "3.96")
    broker.set_trading_client(ob)
    pid = _open("u1", "buy-1", 25.572890025)
    db.record_position_closed(pid, "INSIDER_SELL", "sell-1")
    db.update_position(pid, exit_price=3.96, exit_qty=6.0)  # a row saved by the old code
    performance.reconcile_fills([])
    r = _row(pid)
    assert (r["exit_qty"], r["exit_fill_final"]) == (25.572890025, 1)


def test_manual_close_is_not_looked_up():
    ob = OrderBook()
    ob.set("buy-1", "filled", "10", "10.00")
    broker.set_trading_client(ob)
    pid = _open("u1", "buy-1", 10.0)
    db.record_position_closed(pid, "MANUAL", "MANUAL_CLOSE")
    performance.reconcile_fills([])  # MANUAL_CLOSE has no broker order to read
    assert _row(pid)["exit_fill_final"] == 0
