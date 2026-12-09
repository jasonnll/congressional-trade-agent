"""Market overview (display only): index ETFs from IEX 5-minute bars, VIX from Cboe's delayed quotes."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from src import database as db, market, site_export

NOW = datetime(2026, 12, 8, 22, 17, tzinfo=timezone.utc)  # Tue 5:17 PM ET


def _day(y, m, d, start, step, n, hour_utc=14, minute=30):
    t0 = datetime(y, m, d, hour_utc, minute, tzinfo=timezone.utc)
    return [(t0 + timedelta(minutes=5 * i), start + step * i) for i in range(n)]


def fake_bars(symbols, start, end):
    rows = (
        [(datetime(2026, 12, 7, 13, 0, tzinfo=timezone.utc), 50.0)]  # 8:00 ET pre-market: ignored
        + _day(2026, 12, 7, 99.0, 0.01, 78)      # Monday session, last bar 100.0 at 15:55 ET
        + [(datetime(2026, 12, 7, 21, 30, tzinfo=timezone.utc), 70.0)]  # 4:30 PM after-hours: ignored
        + _day(2026, 12, 8, 100.0, 0.02, 78)     # Tuesday session, last bar 101.54
    )
    return {s: rows for s in symbols}


VIX_QUOTE = {"timestamp": "2026-12-08 16:15:00",
             "data": {"symbol": "^VIX", "current_price": 15.5, "prev_day_close": 16.0, "high": 17.2, "low": 15.1,
                      "last_trade_time": "2026-12-08T16:15:00"}}
VIX_CHART = {"data": [{"datetime": "2026-12-08T09:30:00", "price": {"close": 16.8}},
                      {"datetime": "2026-12-08T12:00:00", "price": {"close": 17.0}},
                      {"datetime": "2026-12-08T15:59:00", "price": {"close": 15.6}}]}


def fake_json(url):
    return VIX_CHART if "/charts/" in url else VIX_QUOTE


def test_snapshot_uses_latest_regular_session_and_previous_close():
    snap = market.snapshot(NOW, bars=fake_bars, fetch_json=fake_json)
    spy = snap["items"][0]
    assert [i["symbol"] for i in snap["items"]] == ["SPY", "DIA", "QQQ", "IWM", "VIX"]
    assert spy["name"] == "S&P 500" and spy["proxy"] and spy["session"] == "2026-12-08"
    assert spy["prev_close"] == 99.77 and spy["last"] == 101.54
    assert round(spy["change_pct"], 2) == round((101.54 - 99.77) / 99.77 * 100, 2)
    assert spy["points"][0] == ["09:30", 100.0] and spy["as_of"] == "15:55" and len(spy["points"]) == 78
    assert spy["low"] == 100.0 and spy["high"] == 101.54
    assert snap["errors"] == {}


def test_vix_prefers_the_quote_and_keeps_the_chart():
    vix = market.snapshot(NOW, bars=fake_bars, fetch_json=fake_json)["items"][-1]
    assert vix["symbol"] == "VIX" and not vix["proxy"]
    assert vix["last"] == 15.5 and vix["prev_close"] == 16.0 and vix["change"] == -0.5
    assert vix["change_pct"] == -3.125 and vix["as_of"] == "16:15" and vix["session"] == "2026-12-08"
    assert [p[0] for p in vix["points"]] == ["09:30", "12:00", "15:59"]
    assert vix["high"] == 17.2 and vix["low"] == 15.1


def test_failed_sources_are_marked_not_shown_as_flat():
    def broken(*a, **k):
        raise RuntimeError("boom")
    snap = market.snapshot(NOW, bars=broken, fetch_json=broken)
    assert set(snap["errors"]) == {"indexes", "vix_quote", "vix_chart"}
    for item in snap["items"]:
        assert item["change_pct"] is None and item["last"] is None and item.get("error")


def test_vix_quote_alone_still_shows_a_level():
    vix = market.vix_series(VIX_QUOTE, None)
    assert vix["last"] == 15.5 and vix["points"] == [] and vix["session"] == "2026-12-08"


def test_pre_market_run_shows_the_previous_session():
    early = datetime(2026, 12, 9, 13, 17, tzinfo=timezone.utc)  # Wed 8:17 AM ET, no bars yet today
    spy = market.snapshot(early, bars=fake_bars, fetch_json=fake_json)["items"][0]
    assert spy["session"] == "2026-12-08"


def test_update_stores_snapshot_for_the_static_site(tmp_path, monkeypatch):
    monkeypatch.setattr(market, "alpaca_bars", fake_bars)
    monkeypatch.setattr(market, "http_json", fake_json)
    log = []
    market.update(NOW, log)
    assert log[0].startswith("- Market overview: SPY +") and "VIX -3.12%" in log[0]
    assert market.overview()["items"][0]["symbol"] == "SPY"
    out = site_export.export(tmp_path / "site")
    exported = json.loads((out / "api" / "market.json").read_text())
    assert exported["updated_at"] == NOW.isoformat(timespec="seconds")


def test_overview_empty_before_first_run():
    assert db.get_meta(market.META_KEY) is None
    assert market.overview() == {"items": []}
