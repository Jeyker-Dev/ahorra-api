import logging
import re
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest

import app.binance as binance_package
from app.binance.client import (
    ACCOUNT_PATH,
    RESTRICTIONS_PATH,
    BinanceClient,
    sign_query,
)
from app.binance.errors import BinanceRequestFailed
from tests.integration.binance_support import (
    API_KEY,
    API_SECRET,
    FakeBinance,
    FakeClock,
    account_payload,
    restrictions_payload,
)

# Documented HMAC SHA256 example from the official Binance REST API docs
# (https://developers.binance.com/docs/binance-spot-api-docs/rest-api/request-security).
DOC_SECRET = "NhqPtmdSJYdKjVHjA7PZj4Mge3R5YNiP1e3UZjInClVN65XAbvqqM6A7H5fATj0j"
DOC_PAYLOAD = (
    "symbol=LTCBTC&side=BUY&type=LIMIT&timeInForce=GTC&quantity=1&price=0.1"
    "&recvWindow=5000&timestamp=1499827319559"
)
DOC_SIGNATURE = "c8db56825ae71d6d79447849e617115f4a920fa2acdcab2b053c4b2838bd6b71"

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)


def _client(fake: FakeBinance) -> BinanceClient:
    return BinanceClient(
        fake.http_client(),
        api_key=API_KEY,
        api_secret=API_SECRET,
        clock=FakeClock(NOW),
    )


def test_signature_matches_the_official_binance_example() -> None:
    assert sign_query(DOC_PAYLOAD, DOC_SECRET) == DOC_SIGNATURE


async def test_account_balances_sum_usdt_free_and_locked_as_decimal() -> None:
    fake = FakeBinance(account=account_payload("10.50", "2.25"))

    total = await _client(fake).get_account_balances()

    assert total == Decimal("12.75")
    assert isinstance(total, Decimal)
    request = fake.requests[0]
    assert request.method == "GET"
    assert request.url.path == ACCOUNT_PATH
    assert request.headers["X-MBX-APIKEY"] == API_KEY
    assert "timestamp=1798632000000" in request.url.query.decode()
    assert "recvWindow=" in request.url.query.decode()
    assert API_SECRET not in str(request.url)


async def test_account_balances_without_usdt_is_zero() -> None:
    fake = FakeBinance(account={"balances": [{"asset": "BTC", "free": "1", "locked": "0"}]})

    assert await _client(fake).get_account_balances() == Decimal("0")


@pytest.mark.parametrize(
    "missing",
    [
        "enableInternalTransfer",
        "permitsUniversalTransfer",
        "enableMargin",
        "enableFutures",
        "enableVanillaOptions",
        "enableFixApiTrade",
        "enablePortfolioMarginTrading",
    ],
)
async def test_api_restrictions_missing_a_permission_field_is_refused(missing: str) -> None:
    payload = restrictions_payload()
    del payload[missing]
    fake = FakeBinance(restrictions=payload)

    with pytest.raises(BinanceRequestFailed):
        await _client(fake).get_api_restrictions()


async def test_api_restrictions_are_parsed() -> None:
    fake = FakeBinance(restrictions=restrictions_payload(enableWithdrawals=True))

    restrictions = await _client(fake).get_api_restrictions()

    assert restrictions.enable_withdrawals is True
    assert restrictions.ip_restrict is True
    assert restrictions.enable_reading is True
    assert fake.requests[0].url.path == RESTRICTIONS_PATH


async def test_failure_raises_named_error_without_leaking_secrets(
    caplog: pytest.LogCaptureFixture,
) -> None:
    fake = FakeBinance(status_code=400)
    caplog.set_level(logging.DEBUG)

    with pytest.raises(BinanceRequestFailed) as exc_info:
        await _client(fake).get_account_balances()

    signature = fake.requests[0].url.query.decode().rpartition("signature=")[2]
    assert signature
    visible = f"{exc_info.value!s} {exc_info.value!r} {caplog.text}"
    for secret in (API_KEY, API_SECRET, signature):
        assert secret not in visible


async def test_transport_error_raises_named_error() -> None:
    def _boom(_request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timeout")

    http = httpx.AsyncClient(transport=httpx.MockTransport(_boom))
    client = BinanceClient(http, api_key=API_KEY, api_secret=API_SECRET, clock=FakeClock(NOW))

    with pytest.raises(BinanceRequestFailed):
        await client.get_api_restrictions()


def test_binance_package_only_references_the_two_read_only_endpoints() -> None:
    package_dir = Path(binance_package.__file__).parent
    paths: set[str] = set()
    for source in package_dir.glob("*.py"):
        paths.update(re.findall(r"""["'](/s?api/[^"']*)["']""", source.read_text()))

    assert paths == {ACCOUNT_PATH, RESTRICTIONS_PATH}
    for forbidden in ("withdraw", "transfer", "order", "trade", "convert", "margin", "futures"):
        assert all(forbidden not in path.lower() for path in paths)
