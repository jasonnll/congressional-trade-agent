"""Trading desk (2026-12-13): Scout, News, Charts, Skeptic in the DESK sleeve, stocks + crypto, swing exits."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from typing import Any, Dict, List

import pytest

from src import broker, config, database as db, desk, desk_store
from src import desk_bots as bots
from src.desk_bots import Bar
from src.main import check_ledger_vs_broker, shared_ticker
from tests.conftest import FakeBroker, make_filing

NOW = datetime(2026, 12, 14, 17, 52, tzinfo=timezone.utc)  # Monday 12:52 ET, market open


def daily(n: int = 60, price: float = 100.0, vol: float = 1000.0, today_vol: float = None, end: datetime = NOW,
          rising: float = 0.0) -> List[Bar]:
    out = []
    for i in range(n):
        t = end - timedelta(days=n - 1 - i)
        c = price + rising * i
        out.append(Bar(t, c, c + 2, c - 2, c, vol))
    if today_vol is not None:
        out[-1].v = today_vol
    return out


def hourly(n: int = 24 * 21, vol: float = 10.0, last24: float = 10.0, price: float = 50.0) -> List[Bar]:
    out = []
    for i in range(n):
        t = NOW - timedelta(hours=n - 1 - i)
        out.append(Bar(t, price, price + 1, price - 1, price, last24 if i >= n - 24 else vol))
    return out


class FakeData:
    def __init__(self) -> None:
        self.stocks: Dict[str, List[Bar]] = {}
        self.coins: Dict[str, List[Bar]] = {}
        self.coin_daily: Dict[str, List[Bar]] = {}
        self.prices: Dict[str, float] = {}
        self.headlines: List[Dict[str, Any]] = [{"headline": "ETF inflows hit a 7-day high", "time": "09:14",
                                                  "source": "Benzinga"}]

    def stock_candidates(self):
        return list(self.stocks)

    def crypto_universe(self):
        return list(self.coins)

    def daily_bars(self, symbols, asset, days):
        src = self.stocks if asset == "stock" else self.coin_daily
        return {s: src[s] for s in symbols if s in src}

    def hourly_bars(self, symbols, days):
        return {s: self.coins[s] for s in symbols if s in self.coins}

    def latest_prices(self, symbols, asset):
        return {s: self.prices[s] for s in symbols if s in self.prices}

    def news(self, symbol, asset, hours):
        return list(self.headlines)


class FakeClaude:
    """Answers News with a fixed read and the Skeptic with `verdict`."""

    def __init__(self, verdict: str = "BUY", review: str = "HOLD", conviction: int = 7) -> None:
        self.verdict, self.review, self.conviction = verdict, review, conviction
        self.calls: List[Dict[str, Any]] = []
        outer = self

        class _M:
            def parse(self, **kw):
                outer.calls.append(kw)
                fmt = kw["output_format"]
                if fmt is bots.NewsRead:
                    out = bots.NewsRead(driver="ETF inflows.", items=[bots.NewsItem(
                        headline="ETF inflows hit a 7-day high", time="09:14", source="market news", tag="Bullish")])
                elif fmt is bots.ReviewCall:
                    out = bots.ReviewCall(verdict=outer.review, argument="Story intact." if outer.review == "HOLD"
                                          else "Guidance cut; thesis broken.")
                else:
                    out = bots.SkepticCall(verdict=outer.verdict, argument="Clean breakout, 2:1.",
                                          conviction=outer.conviction)
                return SimpleNamespace(stop_reason="end_turn", parsed_output=out, usage=None)

        self.beta = SimpleNamespace(messages=_M())


class DeskBroker(FakeBroker):
    """Adds crypto symbols (positions keyed without the slash) and order status control."""

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.status = "filled"
        self.fill_price = "50.00"

    def submit_order(self, order_data):
        self.orders.append(order_data)
        sym = order_data.symbol.replace("/", "")
        side = str(order_data.side).lower()
        if side.endswith("buy"):
            self.positions[sym] = self.positions.get(sym, 0) + 5.0
        else:
            self.positions[sym] = round(self.positions.get(sym, 0) - float(order_data.qty), 9)
            if self.positions[sym] <= 0:
                self.positions.pop(sym)
        return SimpleNamespace(id=f"order-{len(self.orders)}", filled_qty="0")

    def get_order_by_id(self, order_id):
        return SimpleNamespace(filled_qty="5", filled_avg_price=self.fill_price, filled_at=None,
                               status=SimpleNamespace(value=self.status))


@pytest.fixture(autouse=True)
def desk_on(monkeypatch):
    monkeypatch.setattr(config, "DESK_ENABLED", True)  # paused by default since 2027-01-21


@pytest.fixture
def setup():
    md = FakeData()
    desk.set_market_data(md)
    fb = DeskBroker(cash=50_000.0, equity=100_000.0)
    broker.set_trading_client(fb)
    yield md, fb
    desk.set_market_data(None)


# ---------------------------------------------------------------- Scout

def test_scout_flags_unusual_volume_only():
    stock = bots.stock_rel_volume(daily(today_vol=4000.0), NOW)  # 12:52 ET: ~0.55 of the session
    assert stock and stock.rel_volume == pytest.approx(4000 / (1000 * (202 / 390)), rel=0.01)
    calm = bots.stock_rel_volume(daily(today_vol=500.0), NOW)
    assert calm.rel_volume < config.DESK_MIN_REL_VOLUME
    sol = bots.crypto_rel_volume(hourly(last24=31.0))
    btc = bots.crypto_rel_volume(hourly(last24=14.0))
    assert sol.rel_volume == pytest.approx(3.1) and btc.rel_volume == pytest.approx(1.4)


def test_scout_skips_stocks_when_market_closed(setup):
    md, _ = setup
    md.stocks["AAPL"] = daily(vol=10_000.0, today_vol=50_000.0)
    md.coins["SOL/USD"] = hourly(last24=31.0)
    log: list = []
    scan = bots.scout(md, NOW, stocks_open=False, log=log)
    assert [f.symbol for f in scan["flagged"]] == ["SOL/USD"]
    scan = bots.scout(md, NOW, stocks_open=True, log=log)
    assert {f.symbol for f in scan["flagged"]} == {"SOL/USD", "AAPL"}


# ---------------------------------------------------------------- Charts / Skeptic

def test_chart_plan_levels():
    bars = daily(price=100.0)  # range 98-102 every day, ATR 4
    plan = bots.chart_plan(bars, 100.0)
    assert plan["atr"] == 4.0
    # support 98 - 1 = 97 is 3 below entry: under 1 ATR, so the stop is pushed out to 1 ATR
    assert plan["stop"] == 96.0
    # resistance 102 is under entry + 1 ATR: open air, target 3 ATR
    assert plan["target"] == 112.0 and plan["reward_risk"] == 3.0
    assert bots.chart_plan(bars[:20], 100.0) is None


def test_skeptic_cannot_force_a_thin_trade():
    call = bots.enforce({"verdict": "BUY", "argument": "go", "conviction": 9}, {"reward_risk": 1.4})
    assert call["verdict"] == "SKIP" and "[code]" in call["argument"]
    assert bots.enforce({"verdict": "BUY", "argument": "go", "conviction": 9}, {"reward_risk": 2.0})["verdict"] == "BUY"


# ---------------------------------------------------------------- full runs

def _crypto_setup(md):
    md.coins["SOL/USD"] = hourly(last24=31.0, price=50.0)
    md.coin_daily["SOL/USD"] = daily(price=50.0)
    md.prices["SOL/USD"] = 50.0


def test_crypto_buy_then_target_hit_keeps_running_with_a_trailing_stop(setup):
    md, fb = setup
    _crypto_setup(md)
    stats = desk.run(now=NOW, client=FakeClaude("BUY"))
    assert stats["bought"] == 1
    order = fb.orders[0]
    assert order.symbol == "SOL/USD" and order.notional == config.DESK_NOTIONAL
    assert str(order.time_in_force).lower().endswith("gtc")
    pos = desk.open_positions()[0]
    assert pos["broker_symbol"] == "SOLUSD" and pos["target"] > 50 > pos["stop"] and pos["atr"] == 4.0

    md.prices["SOL/USD"] = pos["target"] + 1          # target hit: no sale
    desk.run(now=NOW + timedelta(hours=1), client=FakeClaude("SKIP"))
    assert len(fb.orders) == 1
    run = desk.open_positions()[0]
    assert run["trailing"] == 1 and run["stop"] >= run["entry_price"] and run["target"] > pos["target"]
    assert run["stop"] == pytest.approx(pos["target"] + 1 - config.DESK_TRAIL_ATR * 4.0)

    md.prices["SOL/USD"] = pos["target"] + 10         # new high: the stop follows it up
    desk.run(now=NOW + timedelta(hours=2), client=None)
    higher = desk.open_positions()[0]
    assert higher["stop"] == pytest.approx(pos["target"] + 10 - 8.0) and higher["stop"] > run["stop"]

    md.prices["SOL/USD"] = higher["stop"] - 0.5      # pulls back through the trailing stop: sold
    desk.run(now=NOW + timedelta(hours=3), client=None)
    sell = fb.orders[-1]
    assert str(sell.side).lower().endswith("sell") and float(sell.qty) == 5.0
    closed = desk.rows("SELECT * FROM desk_positions")[0]
    assert closed["status"] == "CLOSED" and closed["exit_reason"] == "TRAILING_STOP"
    ov = desk_store.overview()
    assert ov["stats"]["open_positions"] == 0 and ov["scan"]["flagged"][0]["symbol"] == "SOL/USD"


def test_no_fixed_holding_period_and_reviews_hold_by_default(setup):
    md, fb = setup
    _crypto_setup(md)
    desk.run(now=NOW, client=FakeClaude("BUY"))
    md.coins.clear()
    md.prices["SOL/USD"] = 51.0
    later = NOW + timedelta(days=95)                  # well past 30 days: still held
    ai = FakeClaude(review="HOLD")
    desk.run(now=later, client=ai)
    pos = desk.open_positions()[0]
    assert len(fb.orders) == 1 and pos["status"] == "OPEN"
    assert '"HOLD"' in pos["review_json"] and pos["next_review_at"] > later.isoformat()
    desk.run(now=later + timedelta(days=40), client=None)  # no Claude key: holds, review pushed out
    assert desk.open_positions() and len(fb.orders) == 1


def test_review_sell_exits(setup):
    md, fb = setup
    _crypto_setup(md)
    desk.run(now=NOW, client=FakeClaude("BUY"))
    md.coins.clear()
    md.prices["SOL/USD"] = 49.0
    desk.run(now=NOW + timedelta(days=31), client=FakeClaude(review="SELL"))
    closed = desk.rows("SELECT * FROM desk_positions")[0]
    assert closed["exit_reason"] == "REVIEW_SELL" and str(fb.orders[-1].side).lower().endswith("sell")


def test_stop_exit(setup):
    md, fb = setup
    _crypto_setup(md)
    desk.run(now=NOW, client=FakeClaude("BUY"))
    pos = desk.open_positions()[0]
    md.coins.clear()
    md.prices["SOL/USD"] = pos["stop"] - 0.5
    desk.run(now=NOW + timedelta(hours=1), client=None)
    assert desk.rows("SELECT exit_reason FROM desk_positions")[0]["exit_reason"] == "STOP"


def test_cooldown_and_skip_mean_no_order(setup):
    md, fb = setup
    _crypto_setup(md)
    ai = FakeClaude("SKIP")
    desk.run(now=NOW, client=ai)
    assert not fb.orders and desk.rows("SELECT verdict FROM desk_ideas")[0]["verdict"] == "SKIP"
    n = len(ai.calls)
    desk.run(now=NOW + timedelta(hours=1), client=ai)  # still flagged, but in its 24-hour cooldown
    assert len(ai.calls) == n


def test_no_claude_key_means_nothing_is_bought(setup):
    md, fb = setup
    _crypto_setup(md)
    desk.run(now=NOW, client=None)
    assert not fb.orders and desk.rows("SELECT verdict FROM desk_ideas")[0]["verdict"] == "BLOCKED"


def test_stock_bought_even_when_another_sleeve_holds_it(setup):
    md, fb = setup
    md.stocks["NVDA"] = daily(vol=10_000.0, today_vol=50_000.0, rising=0.5)
    db.record_filing(make_filing(), "EXECUTED")
    db.record_position_opened(make_filing()["trade_uid"], "nancy-pelosi", "NVDA", "o1", 100.0, 0.5,
                              signal_tier="STANDARD", time_stop_days=90)
    desk.run(now=NOW, client=FakeClaude("BUY"))
    idea = desk.rows("SELECT * FROM desk_ideas")[0]
    assert idea["action"] == "BOUGHT" and fb.orders[0].symbol == "NVDA"
    assert shared_ticker("NVDA")  # the Congress position now sells only its own shares


def test_desk_sells_only_its_own_shares_of_a_shared_stock(setup):
    md, fb = setup
    md.stocks["NVDA"] = daily(vol=10_000.0, today_vol=50_000.0, rising=0.5)
    desk.run(now=NOW, client=FakeClaude("BUY"))
    desk.run(now=NOW + timedelta(minutes=5), client=None)
    fb.positions["NVDA"] += 3.0                       # another sleeve's shares
    md.stocks.clear()
    md.prices["NVDA"] = 1.0                           # far below the stop
    desk.run(now=NOW + timedelta(days=1), client=None)
    assert float(fb.orders[-1].qty) == 5.0 and fb.positions["NVDA"] == pytest.approx(3.0)


def test_loss_limit_pauses_buys(setup, monkeypatch):
    md, fb = setup
    _crypto_setup(md)
    monkeypatch.setattr(desk, "pnl", lambda: {"realized": -1200.0, "open": 0.0, "total": -1200.0})
    desk.run(now=NOW, client=FakeClaude("BUY"))
    assert not fb.orders and "loss limit" in desk.rows("SELECT action_note FROM desk_ideas")[0]["action_note"]


def test_cancelled_entry_frees_the_budget(setup):
    md, fb = setup
    _crypto_setup(md)
    desk.run(now=NOW, client=FakeClaude("BUY"))
    fb.status = "canceled"
    fb.get_order_by_id = lambda oid: SimpleNamespace(filled_qty="0", filled_avg_price=None,
                                                     status=SimpleNamespace(value="canceled"))
    desk.run(now=NOW + timedelta(hours=1), client=None)
    assert desk.rows("SELECT status FROM desk_positions")[0]["status"] == "CANCELLED" and desk.exposure() == 0


# ---------------------------------------------------------------- main pipeline stays in step

def test_ledger_check_counts_desk_holdings_and_exits_stay_separate(setup):
    md, fb = setup
    _crypto_setup(md)
    desk.run(now=NOW, client=FakeClaude("BUY"))
    desk.run(now=NOW + timedelta(minutes=5), client=None)  # reconcile the fill
    assert desk_store.held_by_symbol() == {"SOLUSD": 5.0}
    assert check_ledger_vs_broker([])["ok"]  # Alpaca's SOLUSD is the desk's, not an untracked position
    assert shared_ticker("SOL/USD") and shared_ticker("SOLUSD") and not shared_ticker("AAPL")


def test_missing_alpaca_keys_idle_without_crashing(monkeypatch):
    desk.set_market_data(None)
    monkeypatch.setattr(config, "ALPACA_API_KEY", "")
    assert desk.run(now=NOW, client=None) == {"flagged": 0, "argued": 0, "bought": 0, "sold": 0}
    assert "DESK IDLE" in open(config.DESK_JOURNAL_PATH).read()


# ---------------------------------------------------------------- rotation (2026-12-13.2)

def _full_desk_with_sol(md, monkeypatch, sol_price=48.0):  # down 4%, still above its 46 stop
    monkeypatch.setattr(config, "DESK_SLEEVE_EXPOSURE", config.DESK_NOTIONAL)  # room for exactly one position
    _crypto_setup(md)
    desk.run(now=NOW, client=FakeClaude("BUY"))
    desk.run(now=NOW + timedelta(minutes=5), client=None)  # fill
    md.coins.clear()
    md.prices["SOL/USD"] = sol_price
    md.coins["ETH/USD"] = hourly(last24=31.0, price=3000.0)
    md.coin_daily["ETH/USD"] = daily(price=3000.0)


def test_full_desk_rotates_out_the_weakest_for_a_high_conviction_buy(setup, monkeypatch):
    md, fb = setup
    _full_desk_with_sol(md, monkeypatch)
    desk.run(now=NOW + timedelta(days=20), client=FakeClaude("BUY", conviction=9))
    sol, eth = desk.rows("SELECT * FROM desk_positions ORDER BY id")
    assert sol["status"] == "CLOSED" and sol["exit_reason"] == "ROTATED_OUT"
    assert eth["symbol"] == "ETH/USD" and eth["status"] == "OPEN"
    assert [o.symbol for o in fb.orders][-2:] == ["SOL/USD", "ETH/USD"]  # sell first, then buy
    assert "ROTATED_OUT" in open(config.DESK_JOURNAL_PATH).read()


def test_no_rotation_below_conviction_8(setup, monkeypatch):
    md, fb = setup
    _full_desk_with_sol(md, monkeypatch)
    desk.run(now=NOW + timedelta(days=20), client=FakeClaude("BUY", conviction=7))
    assert desk.open_positions()[0]["symbol"] == "SOL/USD" and len(fb.orders) == 1
    idea = desk.rows("SELECT * FROM desk_ideas WHERE symbol = 'ETH/USD'")[0]
    assert idea["action"] == "NOT_BOUGHT" and idea["action_note"].startswith("desk cap")


def test_new_holdings_and_running_winners_are_not_rotated(setup, monkeypatch):
    md, fb = setup
    _full_desk_with_sol(md, monkeypatch)
    desk.run(now=NOW + timedelta(days=5), client=FakeClaude("BUY", conviction=9))   # too new (5 < 14 days)
    assert desk.open_positions()[0]["symbol"] == "SOL/USD"
    pos = desk.open_positions()[0]
    desk.update_position(pos["id"], trailing=1)                                    # a running winner
    md.coins["ETH/USD"] = hourly(last24=31.0, price=3000.0)
    desk.run(now=NOW + timedelta(days=21), client=FakeClaude("BUY", conviction=9))
    assert desk.open_positions()[0]["symbol"] == "SOL/USD" and len(fb.orders) == 1


def test_only_operating_companies():
    keep = ["Apple Inc. Common Stock", "Northern Trust Corporation Common Stock", "Ultra Clean Holdings, Inc.",
            "Royal Bank of Canada Common Shares", "NVIDIA Corporation Common Stock"]
    drop = ["SPDR S&P 500 ETF Trust", "ProShares UltraPro QQQ", "Direxion Daily Semiconductor Bull 3X Shares",
            "iShares Bitcoin Trust ETF", "YieldMax TSLA Option Income Strategy ETF",
            "GraniteShares 2x Long NVDA Daily ETF", "Tradr 2X Long NVDA Daily ETF", "Grayscale Ethereum Trust",
            "Invesco QQQ Trust, Series 1", "MicroSectors FANG+ Index 3X Leveraged ETN", ""]
    assert all(bots.is_operating_company(n) for n in keep)
    assert not any(bots.is_operating_company(n) for n in drop)


def test_crypto_universe_is_top_performing_established_coins(setup, monkeypatch):
    md, _ = setup
    monkeypatch.setattr(config, "DESK_CRYPTO_TOP_N", 2)
    for sym, rise in [("BTC/USD", 1.0), ("ETH/USD", 0.5), ("LTC/USD", -0.5)]:
        md.coins[sym] = hourly(last24=31.0)
        md.coin_daily[sym] = daily(n=100, price=100.0, rising=rise)
    for sym in ("DOGE/USD", "BONK/USD", "USDC/USD"):           # meme coins and stablecoins: never on the list
        md.coins[sym] = hourly(last24=60.0)
        md.coin_daily[sym] = daily(n=100, price=1.0, rising=0.05)
    log: list = []
    scan = bots.scout(md, NOW, stocks_open=False, log=log)
    assert [f.symbol for f in scan["flagged"]] == ["BTC/USD", "ETH/USD"]   # LTC is out of the top 2 this run
    assert "Top crypto by 90-day return: BTC" in " ".join(log)


def test_desk_is_paused_by_default(monkeypatch):
    monkeypatch.delenv("DESK_ENABLED", raising=False)
    assert 'DESK_ENABLED = _flag("DESK_ENABLED", False)' in open(config.__file__).read()
    assert config._flag("DESK_ENABLED", False) is False
