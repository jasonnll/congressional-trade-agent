"""Ledger vs broker check (2026-12-05): every run compares open positions with what Alpaca holds."""

from __future__ import annotations

import json
from datetime import datetime, timezone

from src import broker, database as db
from src.main import check_ledger_vs_broker, run_pipeline
from tests.conftest import FakeBroker, make_filing


def _open(uid: str, ticker: str, qty: float, final: bool = True) -> int:
    db.record_filing(make_filing(trade_uid=uid, ticker=ticker), "EXECUTED")
    db.record_position_opened(uid, "m", ticker, "o-" + uid, 100.0, qty, signal_tier="INSIDER", time_stop_days=180)
    pid = db._rows("SELECT id FROM active_positions WHERE trade_uid = ?", (uid,))[0]["id"]
    db.update_position(pid, entry_price=10.0, filled_qty=qty, fill_final=int(final))
    return pid


def _broker(**held: float) -> FakeBroker:
    fb = FakeBroker()
    fb.positions = dict(held)
    broker.set_trading_client(fb)
    return fb


def test_matching_ledger_is_ok():
    _open("a", "MNR", 12.786445012)
    _broker(MNR=12.786445012)
    log: list = []
    assert check_ledger_vs_broker(log) == {"ok": True, "items": 1, "errors": []} and not log


def test_wrong_share_count_and_one_sided_positions_are_flagged():
    _open("a", "MNR", 5.0)        # the 2026-12 bug: partial count stored
    _open("b", "OTF", 10.0)       # ledger thinks it is open, broker sold it
    _broker(MNR=12.786445012, XYZ=3.0)  # XYZ bought outside the bot
    log: list = []
    h = check_ledger_vs_broker(log)
    assert not h["ok"] and len(h["errors"]) == 3
    text = "\n".join(log)
    assert "MNR: ledger has 5 shares, Alpaca holds 12.7864" in text
    assert "OTF: ledger has 10 shares open, Alpaca holds none" in text
    assert "XYZ: Alpaca holds 3 shares the ledger doesn't track" in text


def test_orders_still_filling_are_skipped():
    _open("a", "MNR", 5.0, final=False)
    closed = _open("b", "OTF", 10.0)
    db.record_position_closed(closed, "ROTATED_OUT", "sell-1")  # exit not confirmed yet
    _broker(MNR=12.0, OTF=10.0)
    assert check_ledger_vs_broker([])["ok"]


def test_mismatch_reaches_source_health_and_journal():
    _open("a", "MNR", 5.0)
    _broker(MNR=12.0)
    now = datetime.now(timezone.utc)
    run_pipeline(filings=[], now=now)
    h = json.loads(db.get_meta("source_health"))["broker_reconcile"]
    assert not h["ok"] and "MNR" in h["errors"][0]
