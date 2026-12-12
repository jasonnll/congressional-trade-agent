"""Members vs S&P 500 (2026-12-12): growth lines, verdicts, the daily refresh and the dashboard payload."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

from src import backtest, config, scorecard


def series(start: str, days: int, first: float, daily: float):
    d0 = date.fromisoformat(start)
    return [((d0 + timedelta(days=i)).isoformat(), first * (1 + daily) ** i) for i in range(days)]


CLOSES = {"SPY": series("2026-01-01", 120, 100.0, 0.001), "AAA": series("2026-01-01", 120, 50.0, 0.003)}


def trade(entry: str, exit_: str, ticker: str = "AAA"):
    px = dict(CLOSES[ticker])
    return {"ticker": ticker, "entry_date": entry, "exit_date": exit_, "entry_px": px[entry],
            "spy_entry_px": dict(CLOSES["SPY"])[entry], "excess": 0.05}


def test_month_ends_cover_the_span_and_end_on_the_last_close():
    assert backtest._month_ends("2026-01-15", "2026-03-10") == ["2026-01-31", "2026-02-28", "2026-03-10"]
    assert backtest._month_ends("2026-03-01", "2026-03-10") == ["2026-03-10"]


def test_curve_counts_100_dollars_per_buy_and_freezes_closed_buys():
    pts = backtest.curve([trade("2026-01-05", "2026-02-10"), trade("2026-02-15", "2026-04-29")], CLOSES)
    assert [p["date"] for p in pts] == ["2026-01-31", "2026-02-28", "2026-03-31", "2026-04-30"]
    assert [p["buys"] for p in pts] == [1, 2, 2, 2] and pts[-1]["invested"] == 200.0
    # AAA rises 0.3%/day vs SPY 0.1%/day, so copying stays ahead of the same dollars in SPY
    assert all(p["pnl"] > p["spy_pnl"] > 0 for p in pts)
    first = trade("2026-01-05", "2026-02-10")
    frozen = 100 * dict(CLOSES["AAA"])["2026-02-10"] / first["entry_px"] - 100
    later = backtest.curve([first], CLOSES)
    assert later[-1]["pnl"] == round(frozen, 2)  # the closed buy keeps its exit value


def test_curve_without_prices_is_empty():
    assert backtest.curve([trade("2026-01-05", "2026-02-10")], {"AAA": CLOSES["AAA"]}) == []
    assert backtest.curve([], CLOSES) == []


def test_verdict_needs_enough_buys_and_a_range_clear_of_zero():
    assert backtest.verdict({"trades": 40, "excess_ci95_pct": [0.5, 6.0]}) == "beating"
    assert backtest.verdict({"trades": 40, "excess_ci95_pct": [-9.0, -1.0]}) == "lagging"
    assert backtest.verdict({"trades": 40, "excess_ci95_pct": [-2.0, 3.0]}) == "unproven"
    assert backtest.verdict({"trades": 9, "excess_ci95_pct": [1.0, 3.0]}) == "unproven"


def test_recent_stats_only_counts_the_last_12_months():
    old = dict(trade("2026-01-05", "2026-02-10"), entry_date="2025-01-05", excess=-0.5)
    new = dict(trade("2026-03-05", "2026-04-10"), excess=0.1)
    s = backtest.recent_stats([old, new], "2026-04-29")
    assert s == {"recent_trades": 1, "recent_avg_excess_pct": 10.0, "recent_beat_spy_pct": 100}


def _report(tmp_path, monkeypatch, generated_at: str):
    path = tmp_path / "backtest.json"
    path.write_text(json.dumps({"generated_at": generated_at}))
    monkeypatch.setattr(backtest, "REPORT_DIR", tmp_path)


def test_weekly_refresh_runs_after_fridays_close(tmp_path, monkeypatch):
    fri_after = datetime(2026, 12, 11, 22, 17, tzinfo=timezone.utc)   # 5:17 PM ET Friday
    fri_before = datetime(2026, 12, 11, 19, 17, tzinfo=timezone.utc)  # 2:17 PM ET Friday
    thu_after = datetime(2026, 12, 10, 22, 17, tzinfo=timezone.utc)
    saturday = datetime(2026, 12, 12, 22, 17, tzinfo=timezone.utc)
    _report(tmp_path, monkeypatch, "2026-12-04T22:30:00+00:00")       # last Friday's report
    assert backtest.due_today(fri_after)
    assert not backtest.due_today(fri_before) and not backtest.due_today(saturday)
    _report(tmp_path, monkeypatch, "2026-12-05T22:30:00+00:00")       # 5 days old on Thursday: wait for Friday
    assert not backtest.due_today(thu_after)
    _report(tmp_path, monkeypatch, "2026-12-11T22:20:00+00:00")       # already refreshed this Friday
    assert not backtest.due_today(fri_after)


def test_weekly_refresh_catches_up_after_a_friday_holiday(tmp_path, monkeypatch):
    mon_after = datetime(2026, 12, 14, 22, 17, tzinfo=timezone.utc)
    _report(tmp_path, monkeypatch, "2026-12-04T22:30:00+00:00")       # Friday 12-11 missed: 10 days old
    assert backtest.due_today(mon_after)
    (tmp_path / "backtest.json").unlink()
    assert backtest.due_today(mon_after)                                # no report yet


def test_dashboard_payload_ranks_members_by_excess(tmp_path, monkeypatch):
    path = tmp_path / "bt.json"
    path.write_text(json.dumps({"generated_at": "2026-12-11T22:30:00+00:00", "period": ["2013-04-29", "2026-12-11"],
                                "scorecard": {"stake_per_buy": 100.0, "last_close": "2026-12-11",
                                              "all": {"trades": 805, "curve": []},
                                              "members": {"a-low": {"avg_excess_pct": -3.0, "verdict": "lagging"},
                                                          "b-high": {"avg_excess_pct": 9.0, "verdict": "beating"}}}}))
    monkeypatch.setattr(config, "TRACK_RECORD_PATH", str(path))
    sc = scorecard.scorecard()
    assert sc["available"] and [m["slug"] for m in sc["members"]] == ["b-high", "a-low"]
    assert sc["min_trades"] == config.TRACK_RECORD_MIN_TRADES


def test_dashboard_payload_without_a_report(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "TRACK_RECORD_PATH", str(tmp_path / "missing.json"))
    assert scorecard.scorecard() == {"available": False}
