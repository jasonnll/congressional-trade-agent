from __future__ import annotations

import json
from datetime import date

import pytest

from src import alpha_vantage as av, config, database as db, house_clerk, ingestion

TODAY = date(2026, 12, 12)
MEMBER = {"bioguide": "M001239", "slug": "john-mcguire", "name": "John J. McGuire III", "party": "Republican",
          "chamber": "House"}


def row(**kw):
    """A real Alpha Vantage CONGRESS_TRADES row (John McGuire, filed 2026-12-08)."""
    base = {"chamber": "HOUSE", "politician": "Hon. John J Mr McGuire III", "bioguide_id": "M001239",
            "politician_canonical": "John J. McGuire III", "party": "R", "state": "VA", "state_district": "VA05",
            "symbol": "MSFT", "ticker_reported": "MSFT", "ticker_source": "reported",
            "asset_name": "Microsoft Corporation - Common Stock (MSFT) [ST]", "asset_type_code": "ST",
            "transaction_type": "BUY", "transaction_date": "2026-11-20", "notification_date": "2026-12-04",
            "amount_min": "1001.00", "amount_max": "15000.00", "owner_code": "SPOUSE", "filing_status": "NEW",
            "filed_date": "2026-12-08"}
    base.update(kw)
    return base


def test_normalizes_into_the_house_clerk_shape():
    [t] = av.normalize_member_trades([row()], MEMBER, TODAY, 45)
    assert t["filer_type"] == "congress" and t["chamber"] == "House" and t["filer_role"] == "House VA05"
    assert t["member_slug"] == "john-mcguire" and t["party"] == "Republican"
    assert (t["ticker"], t["action"], t["owner"]) == ("MSFT", "BUY", "Spouse")
    assert t["amount_range"] == "$1,001 - $15,000" and t["amount_min"] == 1001.0
    assert t["transaction_date"] == "2026-11-20" and t["disclosure_date"] == "2026-12-08"
    assert t["asset_type"] == "Stock"
    assert t["signal_context"]["source"] == "alpha_vantage" and t["signal_context"]["tx_code"] == "P"


def test_trade_uid_is_stable_across_runs():
    a = av.normalize_member_trades([row()], MEMBER, TODAY, 45)[0]["trade_uid"]
    b = av.normalize_member_trades([row()], MEMBER, TODAY, 45)[0]["trade_uid"]
    assert a == b and a.startswith("av|M001239|")


def test_same_trade_from_the_house_clerk_has_the_same_dedupe_key():
    t = av.normalize_member_trades([row()], MEMBER, TODAY, 45)[0]
    clerk = {"filer_type": "congress", "member_slug": "john-mcguire", "ticker": "MSFT", "transaction_date": "2026-11-20",
             "action": "BUY", "amount_range": "$1,001 - $15,000"}
    assert db.dedupe_key(t) == db.dedupe_key(clerk)


def test_skips_rows_with_nothing_to_mirror_and_old_filings():
    rows = [row(symbol=None, asset_type_code="AB", asset_name="REOF XXX, LLC [AB]"),
            row(transaction_type="EXCHANGE"),
            row(filed_date="2026-09-02", symbol="NVDA"),          # outside the 45-day window
            row(symbol="AVGO")]
    out = av.normalize_member_trades(rows, MEMBER, TODAY, 45)
    assert [t["ticker"] for t in out] == ["AVGO"]


def test_sub_account_splits_count_once_and_partial_sales_are_marked():
    out = av.normalize_member_trades([row(), row(), row(transaction_type="SELL_PARTIAL", symbol="NVDA")],
                                     MEMBER, TODAY, 45)
    assert len(out) == 2
    assert out[0]["signal_context"]["split_rows"] == 2
    assert out[1]["action"] == "SELL" and out[1]["signal_context"]["tx_code"] == "S (partial)"


def test_amount_labels_match_the_clerk_format():
    assert av.amount_label("1001.00", "15000.00") == "$1,001 - $15,000"
    assert av.amount_label("1000001", "5000000") == "$1,000,001 - $5,000,000"
    assert av.amount_label("50000001", None) == "Over $50,000,000"
    assert av.amount_label(None, None) == "Unknown"


def test_senate_rows():
    m = {"bioguide": "W000802", "slug": "sheldon-whitehouse", "name": "Sheldon Whitehouse", "party": "Democrat",
         "chamber": "Senate"}
    [t] = av.normalize_member_trades([row(chamber="SENATE", state="RI", state_district=None, owner_code="SELF")],
                                     m, TODAY, 45)
    assert t["chamber"] == "Senate" and t["filer_role"] == "Senate RI" and t["owner"] == "Self"
    assert "senate.gov" in t["source_link"]


class _Resp:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


@pytest.fixture
def av_on(monkeypatch):
    monkeypatch.setattr(config, "ALPHA_VANTAGE_API_KEY", "test-av-key")
    monkeypatch.setattr(av, "_sleep", lambda s: None)
    db.init_db()


def test_rate_limit_note_waits_and_retries(av_on, monkeypatch):
    answers = [_Resp(200, {"Note": "Please consider spreading out your free API requests more sparingly (1 per second)."}),
               _Resp(200, {"bioguide_id": "M001239", "trades": [row()]})]
    monkeypatch.setattr(av._session, "get", lambda *a, **k: answers.pop(0))
    assert av.fetch_member("M001239") == [row()]


def test_refused_key_stops_the_source(av_on, monkeypatch):
    monkeypatch.setattr(av._session, "get", lambda *a, **k: _Resp(200, {
        "Information": "Thank you for using Alpha Vantage! This is a premium endpoint."}))
    with pytest.raises(av.AlphaVantageUnavailable):
        av.fetch_member("M001239")


def _legislators():
    return {"house:VA05": {**MEMBER, "last": "mcguire", "state": "VA", "district": 5},
            "senate:RI:reed": {"bioguide": "R000122", "slug": "jack-reed", "last": "reed",
                                     "name": "Jack Reed", "party": "Democrat", "chamber": "Senate", "state": "RI"}}


def test_poll_congress_puts_held_members_first_and_remembers_progress(av_on, monkeypatch):
    monkeypatch.setattr(house_clerk, "load_legislators", _legislators)
    monkeypatch.setattr(house_clerk, "recently_departed", lambda: [])
    asked = []

    def fake_get(url, params=None, timeout=None):
        asked.append(params["bioguide_id"])
        return _Resp(200, {"trades": [row()] if params["bioguide_id"] == "M001239" else []})

    monkeypatch.setattr(av._session, "get", fake_get)
    monkeypatch.setattr(config, "ALPHA_VANTAGE_MAX_CALLS_PER_RUN", 1)
    monkeypatch.setattr(config, "TARGET_MEMBERS", [])
    out = av.poll_congress(TODAY, [{"member_slug": "jack-reed", "filer_type": "congress"}])
    assert asked == ["R000122"] and out == []          # the member we hold goes first
    out = av.poll_congress(TODAY, [])
    assert asked[-1] == "M001239" and len(out) == 1    # next run starts with whoever waited longest
    assert set(json.loads(db.get_meta("alpha_vantage_polled"))) == {"R000122", "M001239"}


def _stub_other_sources(monkeypatch, calls):
    monkeypatch.setattr(config, "ENABLE_INSIDERS", False)
    monkeypatch.setattr(config, "ENABLE_EXECUTIVE", False)
    monkeypatch.setattr(house_clerk, "poll_house", lambda today: calls.append("house_clerk") or [])
    monkeypatch.setattr(ingestion, "poll_senate", lambda now: calls.append("senate") or [])


def test_alpha_vantage_replaces_the_official_sources(av_on, monkeypatch):
    calls = []
    _stub_other_sources(monkeypatch, calls)
    monkeypatch.setattr(config, "CONGRESS_SOURCE", "alpha_vantage")
    monkeypatch.setattr(av, "poll_congress", lambda today, pos, full=True: calls.append("av") or [{"ticker": "X"}])
    assert ingestion.poll_all_sources(TODAY)[0]["ticker"] == "X"
    assert calls == ["av"]
    health = json.loads(db.get_meta("source_health"))
    assert health["alpha_vantage"]["ok"] and "standby" in health["house_clerk"]["skipped"]


def test_falls_back_to_official_sources_when_alpha_vantage_fails(av_on, monkeypatch):
    calls = []
    _stub_other_sources(monkeypatch, calls)
    monkeypatch.setattr(config, "CONGRESS_SOURCE", "alpha_vantage")

    def broken(today, pos, full=True):
        raise av.AlphaVantageUnavailable("premium endpoint")

    monkeypatch.setattr(av, "poll_congress", broken)
    ingestion.poll_all_sources(TODAY)
    assert calls == ["house_clerk", "senate"]
    assert not json.loads(db.get_meta("source_health"))["alpha_vantage"]["ok"]


def test_missing_key_is_reported_not_silent(monkeypatch):
    db.init_db()
    with pytest.raises(av.AlphaVantageUnavailable, match="ALPHA_VANTAGE_API_KEY"):
        av.poll_congress(TODAY)
