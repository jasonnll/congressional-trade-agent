from __future__ import annotations

from types import SimpleNamespace

import pytest
from alpaca.common.exceptions import APIError

from src import broker, config
from tests.conftest import FakeBroker


def test_buy_respects_exposure_cap():
    fb = FakeBroker()
    broker.set_trading_client(fb)
    res = broker.execute_buy_order("NVDA", "uid-1", open_exposure=config.MAX_SLEEVE_EXPOSURE - 50,
                                   max_exposure=config.MAX_SLEEVE_EXPOSURE)
    assert not res.ok and res.retryable and "exposure" in res.reason
    assert fb.orders == []


def test_buy_requires_cash_not_margin():
    fb = FakeBroker(cash=40)
    broker.set_trading_client(fb)
    res = broker.execute_buy_order("NVDA", "uid-1", open_exposure=0)
    assert not res.ok and "cash" in res.reason and fb.orders == []


def test_buy_skips_non_fractionable():
    fb = FakeBroker(fractionable=False)
    broker.set_trading_client(fb)
    res = broker.execute_buy_order("BRK.A", "uid-1", open_exposure=0)
    assert not res.ok and not res.retryable


def test_buy_submits_capped_notional_with_idempotent_id():
    fb = FakeBroker()
    broker.set_trading_client(fb)
    res = broker.execute_buy_order("NVDA", "uid-1", open_exposure=0)
    assert res.ok and res.notional == config.BASE_NOTIONAL
    order = fb.orders[0]
    assert order.notional == config.BASE_NOTIONAL
    assert order.client_order_id == broker.client_order_id("uid-1", "buy")
    assert broker.client_order_id("uid-1", "buy") == broker.client_order_id("uid-1", "buy")


def test_order_above_per_trade_cap_is_refused():
    fb = FakeBroker()
    broker.set_trading_client(fb)
    res = broker.execute_buy_order("NVDA", "uid-1", open_exposure=0, notional=config.MAX_NOTIONAL_PER_TRADE + 1)
    assert not res.ok and not res.retryable and fb.orders == []
    ok = broker.execute_buy_order("NVDA", "uid-2", open_exposure=0, notional=config.MAX_NOTIONAL_PER_TRADE)
    assert ok.ok and fb.orders[0].notional == config.MAX_NOTIONAL_PER_TRADE


def test_sell_missing_position_is_graceful():
    broker.set_trading_client(FakeBroker())
    res = broker.execute_sell_order("NVDA", None, "uid-1")
    assert res.ok and res.order_id == "MANUAL_CLOSE"


def test_partial_sell_when_quantity_given():
    fb = FakeBroker()
    fb.positions["NVDA"] = 1.0
    broker.set_trading_client(fb)
    res = broker.execute_sell_order("NVDA", 0.25, "uid-1")
    assert res.ok and fb.orders[0].qty == 0.25 and fb.closed == []


def test_retry_on_429_then_success():
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] < 3:
            err = APIError('{"message": "rate limited"}', http_error=SimpleNamespace(response=SimpleNamespace(status_code=429)))
            raise err
        return "ok"

    assert broker.with_retry(flaky, "test") == "ok" and calls["n"] == 3


def test_missing_credentials(monkeypatch):
    monkeypatch.setattr(config, "ALPACA_API_KEY", "")
    with pytest.raises(broker.BrokerUnavailable):
        broker.is_market_open()


def _duplicate_broker(status: str) -> FakeBroker:
    fb = FakeBroker()

    def reject(order_data):
        raise APIError('{"code": 40010001, "message": "client_order_id must be unique"}',
                       http_error=SimpleNamespace(response=SimpleNamespace(status_code=422)))

    fb.submit_order = reject
    fb.lookups = []
    fb.get_order_by_client_id = lambda coid: fb.lookups.append(coid) or SimpleNamespace(
        id="earlier-order", status=SimpleNamespace(value=status), notional="100", filled_qty="4.2")
    return fb


def test_duplicate_buy_adopts_the_earlier_filled_order():
    """A run that crashed after submitting must not lose the position: the retry records the existing order."""
    fb = _duplicate_broker("filled")
    broker.set_trading_client(fb)
    res = broker.execute_buy_order("FIVN", "uid-1", open_exposure=0)
    assert res.ok and res.order_id == "earlier-order" and res.notional == 100.0 and res.filled_qty == 4.2
    assert fb.lookups == [broker.client_order_id("uid-1", "buy")]


def test_duplicate_buy_of_a_dead_order_is_skipped_not_resent():
    fb = _duplicate_broker("canceled")
    broker.set_trading_client(fb)
    res = broker.execute_buy_order("FIVN", "uid-1", open_exposure=0)
    assert not res.ok and not res.retryable and "canceled" in res.reason


def test_asset_on_texas_stock_exchange_parses():
    """alpaca-py < 0.45 crashed the whole run on assets listed on TXSE (ET, 2026-12-01)."""
    from alpaca.trading.models import Asset
    asset = Asset(id="6ae28451-5b22-4a19-aa56-775395840bc5", **{"class": "us_equity"}, exchange="TXSE", symbol="ET",
                  name="Energy Transfer LP", status="active", tradable=True, marginable=False, shortable=True,
                  easy_to_borrow=True, fractionable=True)
    assert asset.tradable and asset.fractionable
