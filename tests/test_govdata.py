from __future__ import annotations

from datetime import date
from types import SimpleNamespace

import pytest
import requests

from src import ai_analyst, config, database as db, govdata, lobbying_growth

TODAY = date(2026, 12, 19)


class FakeHttp:
    def __init__(self, lda=None, usa=None, fail=False):
        self.lda, self.usa, self.fail, self.calls = lda or {}, usa or {}, fail, []

    def _resp(self, body, status=200):
        def raise_for_status():
            if status >= 400:
                raise requests.HTTPError(f"HTTP {status}")
        return SimpleNamespace(status_code=status, json=lambda: body, raise_for_status=raise_for_status)

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append(("get", url, params))
        if self.fail:
            return self._resp({}, 500)
        return self._resp(self.lda)

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append(("post", url, json))
        if self.fail:
            return self._resp({}, 500)
        return self._resp(self.usa)


@pytest.fixture(autouse=True)
def quiet(monkeypatch):
    monkeypatch.setattr(config, "CONVERGENCE_ENABLED", True)
    monkeypatch.setattr(govdata, "_sleep", lambda s: None)
    govdata.failures.clear()
    db.init_db()


def lda_row(client, period, year, expenses=None, income=None):
    return {"client": {"name": client}, "filing_period": period, "filing_year": year,
            "expenses": expenses, "income": income}


def test_normalize_name_drops_corporate_words_and_punctuation():
    assert govdata.normalize_name("Lockheed Martin Corp.") == "LOCKHEED MARTIN"
    assert govdata.normalize_name("LOCKHEED MARTIN CORPORATION (LMT)") == "LOCKHEED MARTIN"
    assert govdata.normalize_name("Johnson & Johnson Common Stock") == "JOHNSON AND JOHNSON"
    assert govdata.normalize_name("The Inc.") == ""
    assert govdata.normalize_name(None) == ""


def test_parse_lobbying_exact_match_only_and_sums_expenses_or_income():
    rows = [lda_row("LOCKHEED MARTIN CORPORATION", "first_quarter", 2026, expenses="1000000"),
            lda_row("Lockheed Martin Corp", "first_quarter", 2026, income="250000"),  # an outside firm's report
            lda_row("Lockheed Martin Employees PAC", "first_quarter", 2026, expenses="999"),  # not an exact match
            lda_row("LOCKHEED MARTIN CORPORATION", "mid_year", 2026, expenses="5")]  # semi-annual: ignored
    assert govdata.parse_lobbying(rows, "LOCKHEED MARTIN") == {"2026Q1": 1250000.0}


def test_parse_contracts_exact_match_only():
    rows = [{"Recipient Name": "LOCKHEED MARTIN CORPORATION", "Award Amount": 5e9},
            {"Recipient Name": "Lockheed Martin Aeronautics", "Award Amount": 1e9},
            {"Recipient Name": "LOCKHEED MARTIN CORP", "Award Amount": 2e9}]
    assert govdata.parse_contracts(rows, "LOCKHEED MARTIN") == (7e9, 2)


def test_last_complete_quarters_waits_for_late_filers():
    assert govdata.last_complete_quarters(date(2026, 12, 19)) == ["2026Q3", "2026Q2"]
    assert govdata.last_complete_quarters(date(2027, 1, 10)) == ["2026Q3", "2026Q2"]  # Q4 ended only 10 days ago
    assert govdata.last_complete_quarters(date(2027, 2, 1)) == ["2026Q4", "2026Q3"]


def test_lobbying_growth_needs_a_real_base():
    spend = {"2026Q3": 600_000.0, "2026Q2": 300_000.0}
    g = govdata.lobbying_growth(spend, TODAY)
    assert (g["latest"], g["prior"], g["growth_pct"]) == ("2026Q3", "2026Q2", 100.0)
    assert govdata.lobbying_growth({"2026Q3": 600_000.0, "2026Q2": 5_000.0}, TODAY)["growth_pct"] is None
    assert govdata.lobbying_growth({}, TODAY) is None


def filing(name="Lockheed Martin Corp"):
    return {"ticker": "LMT", "asset_description": name}


def test_convergence_finds_both_legs_and_caches(monkeypatch):
    http = FakeHttp(lda={"results": [lda_row("Lockheed Martin Corporation", "third_quarter", 2026, expenses="900000"),
                                     lda_row("Lockheed Martin Corporation", "second_quarter", 2026, expenses="600000")]},
                    usa={"results": [{"Recipient Name": "LOCKHEED MARTIN CORP", "Award Amount": 3e9}]})
    monkeypatch.setattr(govdata, "_http", http)
    dc = govdata.convergence(filing(), TODAY)
    assert dc["legs"] == ["buy", "lobbying", "contracts"]
    assert dc["lobbying"]["growth_pct"] == 50.0
    assert "3 of 3 legs" in govdata.describe(dc)
    n = len(http.calls)
    assert govdata.convergence(filing(), TODAY)["legs"] == dc["legs"]
    assert len(http.calls) == n  # second look is served from the cache


def test_convergence_small_amounts_are_not_legs(monkeypatch):
    http = FakeHttp(lda={"results": [lda_row("Tiny Co", "third_quarter", 2026, expenses="40000")]},
                    usa={"results": [{"Recipient Name": "TINY CO", "Award Amount": 50_000}]})
    monkeypatch.setattr(govdata, "_http", http)
    assert govdata.convergence(filing("Tiny Co Inc"), TODAY)["legs"] == ["buy"]


def test_convergence_fails_open(monkeypatch):
    monkeypatch.setattr(govdata, "_http", FakeHttp(fail=True))
    assert govdata.convergence(filing(), TODAY) is None
    assert len(govdata.failures) == 2


def test_convergence_can_be_switched_off(monkeypatch):
    monkeypatch.setattr(config, "CONVERGENCE_ENABLED", False)
    monkeypatch.setattr(govdata, "_http", FakeHttp(fail=True))
    assert govdata.convergence(filing(), TODAY) is None
    assert govdata.failures == []


def test_ai_payload_carries_the_convergence_line():
    f = {"filer_type": "congress", "member_name": "A B", "party": "R", "chamber": "House", "ticker": "LMT",
         "asset_description": "Lockheed Martin Corp", "action": "BUY", "amount_range": "$15,001 - $50,000",
         "transaction_date": "2026-12-01", "disclosure_date": "2026-12-10",
         "signal_context": {"dc_convergence": {"legs": ["buy", "lobbying"], "contracts": None, "checked": "2026-12-19",
                                               "lobbying": {"latest": "2026Q3", "prior": "2026Q2", "latest_usd": 900000,
                                                            "prior_usd": 600000, "growth_pct": 50.0}}}}
    payload = ai_analyst.build_user_payload(f)
    assert "DC Convergence: 2 of 3 legs: federal lobbying $900,000 in 2026Q3, +50% vs 2026Q2" in payload
    f["signal_context"] = {}
    assert "DC Convergence" not in ai_analyst.build_user_payload(f)


def test_rank_orders_by_growth_and_skips_thin_bases():
    def e(t, latest, prior, pct):
        return {"ticker": t, "name": t, "lobbying": {"latest_usd": latest, "prior_usd": prior, "growth_pct": pct}}
    entries = [e("AAA", 500_000, 250_000, 100.0), e("BBB", 900_000, 300_000, 200.0), e("CCC", 50_000, 10_000, None),
               e("DDD", 50_000, 120_000, -58.0), {"ticker": "EEE", "name": "EEE", "lobbying": None}]
    assert [x["ticker"] for x in lobbying_growth.rank(entries, 10)] == ["BBB", "AAA"]
    assert [x["ticker"] for x in lobbying_growth.rank(entries, 1)] == ["BBB"]


def test_pipeline_attaches_convergence_to_the_ai_payload_and_fails_open(monkeypatch):
    from datetime import datetime, timedelta, timezone
    from src import broker
    from src.main import run_pipeline
    from tests.conftest import FakeAI, FakeBroker, good_eval, make_filing

    now = datetime.now(timezone.utc)
    today = (now - timedelta(hours=5)).date()
    f = make_filing(disclosure_date=(today - timedelta(days=1)).isoformat(),
                    transaction_date=(today - timedelta(days=9)).isoformat())
    broker.set_trading_client(FakeBroker())
    monkeypatch.setattr(govdata, "convergence", lambda filing, d: {
        "legs": ["buy", "contracts"], "lobbying": None, "checked": d.isoformat(),
        "contracts": {"usd_12m": 2.5e9, "awards": 4}})
    ai = FakeAI(good_eval(8))
    run_pipeline(filings=[f], ai_client=ai, now=now)
    assert "DC Convergence: 2 of 3 legs" in str(ai.calls[0])
    assert db.get_filing(f["trade_uid"])["signal_context"]

    # a lookup that raises must never stop scoring
    g = make_filing(trade_uid="g1", ticker="MSFT", disclosure_date=(today - timedelta(days=1)).isoformat(),
                    transaction_date=(today - timedelta(days=9)).isoformat())
    monkeypatch.setattr(govdata, "convergence", lambda filing, d: (_ for _ in ()).throw(KeyError("boom")))
    stats = run_pipeline(filings=[g], ai_client=FakeAI(good_eval(8)), now=now)
    assert stats["evaluated"] == 1
