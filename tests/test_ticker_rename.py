"""Ticker renames (2026-12-10): LAB became TRLN on 2026-12-09 and the ledger check flagged both sides."""

from __future__ import annotations

import json
from datetime import date, datetime, timezone

from src import broker, database as db
from src.main import apply_ticker_renames, check_ledger_vs_broker, run_pipeline
from tests.test_ledger_check import _broker, _open

RENAME = {"LAB": {"new_symbol": "TRLN", "process_date": "2026-12-09"}}


def _renames(mapping):
    calls = []

    def source(symbols, start):
        calls.append((list(symbols), start))
        return {k: v for k, v in mapping.items() if k in symbols}

    broker.set_name_change_source(source)
    return calls


def _tickers():
    return [r["ticker"] for r in db._rows("SELECT ticker FROM active_positions WHERE status = 'OPEN' ORDER BY id")]


def test_renamed_ticker_moves_to_new_symbol_and_check_passes():
    _open("a", "LAB", 4.87756)
    _broker(TRLN=4.87756)
    calls = _renames(RENAME)
    log: list = []
    assert apply_ticker_renames(log, date(2026, 12, 10)) == 1
    assert _tickers() == ["TRLN"]
    assert calls[0][0] == ["LAB"]
    assert "**TICKER RENAMED**: LAB -> TRLN (Alpaca name change processed 2026-12-09)" in log[0]
    assert check_ledger_vs_broker([])["ok"]


def test_share_count_mismatch_is_left_for_review():
    _open("a", "LAB", 4.87756)
    _broker(TRLN=2.0)
    _renames(RENAME)
    log: list = []
    assert apply_ticker_renames(log, date(2026, 12, 10)) == 0
    assert _tickers() == ["LAB"] and "left for review" in log[0]
    assert not check_ledger_vs_broker([])["ok"]


def test_new_symbol_already_in_ledger_is_left_for_review():
    _open("a", "LAB", 4.0)
    _open("b", "TRLN", 4.0)
    _broker(TRLN=4.0)
    _renames(RENAME)
    log: list = []
    assert apply_ticker_renames(log, date(2026, 12, 10)) == 0
    assert _tickers() == ["LAB", "TRLN"] and "already has TRLN open" in log[0]


def test_no_lookup_when_everything_is_held_and_failures_never_block():
    _open("a", "MNR", 5.0)
    _broker(MNR=5.0)
    calls = _renames(RENAME)
    assert apply_ticker_renames([], date(2026, 12, 10)) == 0 and not calls

    _open("b", "LAB", 4.0)

    def boom(symbols, start):
        raise RuntimeError("corporate actions down")

    broker.set_name_change_source(boom)
    assert apply_ticker_renames([], date(2026, 12, 10)) == 0
    assert "LAB" in _tickers()


def test_pipeline_renames_before_the_ledger_check():
    _open("a", "LAB", 4.87756)
    _broker(TRLN=4.87756)
    _renames(RENAME)
    run_pipeline(filings=[], now=datetime.now(timezone.utc))
    assert _tickers() == ["TRLN"]
    assert json.loads(db.get_meta("source_health"))["broker_reconcile"]["ok"]
