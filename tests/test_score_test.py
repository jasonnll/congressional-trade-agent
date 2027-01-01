"""Score test (2026-12-03): the AI score scales position size; Congress passes at 6."""
from __future__ import annotations

import pytest

from src import config

D = "2026-12-01"


@pytest.fixture(autouse=True)
def real_score_sizing(monkeypatch):
    monkeypatch.setattr(config, "SCORE_SIZE_MULTIPLIER", [(8, 1.5), (7, 1.0), (0, 0.5)])


def congress(amount_min, score, **kw):
    return dict({"ticker": "ABC", "transaction_date": D, "filer_type": "congress", "owner": "Self",
                 "amount_min": amount_min, "confidence_score": score, "signal_context": {}}, **kw)


def test_congress_size_halves_at_6_and_grows_at_8():
    from src.main import position_size
    # Sizes by disclosed amount are flat from $15,001 since 2027-01-21; the score still scales them.
    for amount, (s6, s7, s8) in ((1001, (25, 50, 75)), (15001, (50, 100, 150)), (50001, (50, 100, 150)),
                                 (250001, (50, 100, 150))):
        assert [position_size(congress(amount, s), "STANDARD") for s in (6, 7, 8)] == [s6, s7, s8]
    assert position_size(congress(15001, 10), "STANDARD") == 150


def test_insider_size_ignores_the_score_and_cap_still_holds():
    from src.main import position_size
    base = {"ticker": "ABC", "transaction_date": D, "filer_type": "insider", "signal_context": {}}
    # Since 2027-01-21 only Congress buys are sized by score (config.SCORE_SIZED_FILERS).
    assert position_size(dict(base, confidence_score=7), "INSIDER") == 100
    assert position_size(dict(base, confidence_score=8), "INSIDER") == 100
    assert position_size(dict(base, filer_type="executive", confidence_score=9), "INSIDER") == config.EXECUTIVE_NOTIONAL
    cluster = dict(base, confidence_score=9, signal_context={"cluster": {"insider_count": 3}})
    assert position_size(cluster, "INSIDER") == config.MAX_NOTIONAL_PER_TRADE


def test_high_tier_score_6_leader_buy_is_halved():
    from src.main import position_size
    assert position_size(congress(15001, 6), "HIGH") == 125
    assert position_size(congress(15001, 9), "HIGH") == config.MAX_NOTIONAL_PER_TRADE


def test_missing_score_keeps_normal_size():
    from src.main import position_size
    assert position_size(congress(15001, None), "STANDARD") == 100


def test_pass_marks():
    assert config.min_confidence("congress") == 6
    assert config.min_confidence("insider") == config.min_confidence("executive") == 7
    assert config.min_confidence(None) == 6  # rows without a filer type are Congress rows


def test_report_splits_positions_and_decisions_by_score(monkeypatch, tmp_path):
    from src import database as db, score_test
    monkeypatch.setattr(score_test, "REPORT_PATH", tmp_path / "score_test.md")
    db.init_db()
    with db.get_db_connection() as conn:
        for uid, score, ft, should in (("a", 6, "congress", 1), ("b", 8, "insider", 1), ("c", 4, "congress", 0)):
            conn.execute("INSERT INTO processed_filings (trade_uid, member_slug, member_name, ticker, action, "
                         "transaction_date, disclosure_date, ai_evaluated, should_trade, confidence_score, filer_type, "
                         "rules_version) VALUES (?, 'm', 'M', 'ABC', 'BUY', ?, ?, 1, ?, ?, ?, ?)",
                         (uid, D, D, should, score, ft, config.SCORE_TEST_START_VERSION))
            conn.execute("INSERT INTO signal_outcomes (trade_uid, decision, ticker, decided_date, return_pct, "
                         "spy_return_pct) VALUES (?, 'x', 'ABC', ?, 5.0, 1.0)", (uid, D))
        conn.execute("INSERT INTO active_positions (trade_uid, member_slug, ticker, entry_order_id, notional_amount, filled_qty, "
                     "status, entry_price, last_price, spy_entry, spy_last, signal_tier, rules_version) "
                     "VALUES ('a', 'm', 'ABC', 'o1', 25, 1, 'OPEN', 25, 30, 100, 101, 'STANDARD', ?)",
                     (config.SCORE_TEST_START_VERSION,))
    text = score_test.write()
    assert (tmp_path / "score_test.md").read_text() == text
    assert "| Congress | 6 | 1 (too few) | $25.00 | 0 | $+5.00 | +20.00% | +1.00% | +19.00 pts | 100% |" in text
    assert "| Congress | 5 or lower (rejected) | 1 | 0 | 1 (too few) | +4.00 pts |" in text
    assert "| Insiders & executive | 8+ | 1 | 1 | 1 (too few) |" in text
