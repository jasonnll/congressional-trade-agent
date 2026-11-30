"""Dashboard Portfolio / Pending orders read model: holdings value, gain/loss per sleeve, queued buys and sells."""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from src import config, database as db, portfolio
from tests.conftest import make_filing

ROOT = Path(__file__).resolve().parent.parent


def _position(uid: str, ticker: str, tier: str, qty: float, entry: float, last: float, **extra) -> int:
    db.record_filing(make_filing(trade_uid=uid, ticker=ticker), "EXECUTED")
    db.record_position_opened(uid, "m", ticker, "o-" + uid, 100.0, qty, signal_tier=tier, time_stop_days=90)
    pid = db._rows("SELECT id FROM active_positions WHERE trade_uid = ?", (uid,))[0]["id"]
    db.update_position(pid, entry_price=entry, filled_qty=qty, last_price=last, last_price_date="2026-11-30", **extra)
    return pid


def test_values_gains_and_budgets_per_sleeve():
    _position("a", "AAA", "INSIDER", 10, 10.0, 12.0)   # cost 100, value 120
    _position("b", "BBB", "INSIDER", 4, 20.0, 15.0)    # cost 80 (whole shares), value 60
    _position("c", "CCC", "STANDARD", 2, 50.0, 55.0)   # cost 100, value 110
    closed = _position("d", "DDD", "INSIDER", 5, 20.0, 20.0, exit_price=22.0, exit_qty=5)
    db.record_position_closed(closed, "TIME_STOP_180D", "x")

    pf = portfolio.portfolio()
    ins = pf["sleeves"]["INSIDER"]
    assert (ins["holdings"], ins["cost"], ins["value"], ins["unrealized"]) == (2, 180.0, 180.0, 0.0)
    assert ins["realized"] == 10.0 and ins["closed"] == 1 and ins["total_pnl"] == 10.0
    assert ins["exposure"] == 200.0 and ins["cap"] == config.SLEEVE_CAPS["INSIDER"]
    std = pf["sleeves"]["STANDARD"]
    assert (std["value"], std["unrealized"], std["unrealized_pct"]) == (110.0, 10.0, 10.0)
    assert pf["total"]["value"] == 290.0 and pf["total"]["total_pnl"] == 20.0
    bbb = next(h for h in pf["holdings"] if h["ticker"] == "BBB")
    assert (bbb["gain"], bbb["gain_pct"], bbb["filled"]) == (-20.0, -25.0, True)
    assert pf["prices_as_of"] == "2026-11-30"


def test_pending_buys_and_sells_are_listed():
    pid = _position("a", "AAA", "HIGH", 10, 10.0, 11.0)
    db.request_exit(pid, "POLITICIAN_SELL")
    db.record_filing(make_filing(trade_uid="p1", ticker="PPP", disclosure_date="2026-11-30"), "PENDING")
    db.update_filing_prices([{"trade_uid": "p1", "latest_price": 0.5, "latest_price_date": "2026-11-30",
                              "trade_price": 0.5, "price_change_pct": 0, "spy_change_pct": 0}])
    pf = portfolio.portfolio()
    assert [(s["ticker"], s["reason"], s["value"]) for s in pf["pending_sells"]] == [("AAA", "POLITICIAN_SELL", 110.0)]
    [buy] = pf["pending_buys"]
    assert buy["ticker"] == "PPP" and buy["expires"] == "2026-12-05"
    assert buy["warning"] and "price floor" in buy["warning"]


def test_unfilled_order_is_awaiting_fill_not_valued():
    db.record_filing(make_filing(trade_uid="u", ticker="UUU"), "EXECUTED")
    db.record_position_opened("u", "m", "UUU", "o-u", 100.0, 0)
    pf = portfolio.portfolio()
    assert pf["holdings"][0]["value"] is None and pf["sleeves"]["STANDARD"]["unpriced"] == 1
    assert [f["ticker"] for f in pf["awaiting_fill"]] == ["UUU"]


def test_static_site_exports_portfolio(tmp_path):
    script = (
        "import sys\n"
        "for m in ('alpaca', 'anthropic', 'pypdf', 'requests', 'httpx'):\n"
        "    sys.modules[m] = None\n"
        "from pathlib import Path\n"
        "from src import site_export\n"
        f"site_export.export(Path({str(tmp_path / 'site')!r}))\n"
    )
    env = {"PATH": "/usr/bin:/bin", "DB_PATH": str(tmp_path / "ledger.db")}
    result = subprocess.run([sys.executable, "-c", script], cwd=ROOT, env=env, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr[-2000:]
    data = json.loads((tmp_path / "site" / "api" / "portfolio.json").read_text())
    assert set(data["sleeves"]) == set(config.TIERS)
