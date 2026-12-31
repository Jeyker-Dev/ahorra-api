import hashlib
import hmac
import logging
from decimal import Decimal, InvalidOperation
from typing import Any
from urllib.parse import urlencode

import httpx

from app.binance.domain import ApiRestrictions
from app.binance.errors import BinanceRequestFailed
from app.clock import Clock

# Signed requests carry the signature in the query string, and httpx logs full URLs
# at INFO. Keep these loggers quiet so a signature can never reach the logs.
for _noisy_logger in ("httpx", "httpcore"):
    logging.getLogger(_noisy_logger).setLevel(logging.WARNING)

BINANCE_BASE_URL = "https://api.binance.com"
ACCOUNT_PATH = "/api/v3/account"
RESTRICTIONS_PATH = "/sapi/v1/account/apiRestrictions"
REQUEST_TIMEOUT_SECONDS = 10.0
RECV_WINDOW_MS = 5000
USDT = "USDT"


def build_binance_http_client() -> httpx.AsyncClient:
    """Create the AsyncClient used for Binance; no retries, short timeout."""
    return httpx.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS)


def sign_query(query: str, secret: str) -> str:
    """Return the hex HMAC SHA256 of the query string, keyed with the API secret."""
    return hmac.new(secret.encode(), query.encode(), hashlib.sha256).hexdigest()


class BinanceClient:
    """Read-only Binance client: the signed account read and the key restrictions read."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        *,
        api_key: str,
        api_secret: str,
        clock: Clock,
    ) -> None:
        self._http = http
        self._api_key = api_key
        self._api_secret = api_secret
        self._clock = clock

    async def get_account_balances(self) -> Decimal:
        """Return the USDT free plus locked balance of the spot account."""
        payload = await self._signed_get(ACCOUNT_PATH)
        try:
            total = Decimal("0")
            for balance in payload["balances"]:
                if balance["asset"] == USDT:
                    total += Decimal(balance["free"]) + Decimal(balance["locked"])
        except (KeyError, TypeError, InvalidOperation):
            raise BinanceRequestFailed("Binance returned an unexpected account response.") from None
        return total

    async def get_api_restrictions(self) -> ApiRestrictions:
        """Return the permissions of the API key in use."""
        payload = await self._signed_get(RESTRICTIONS_PATH)
        try:
            return ApiRestrictions(
                ip_restrict=_flag(payload, "ipRestrict", required=True),
                enable_reading=_flag(payload, "enableReading", required=True),
                enable_withdrawals=_flag(payload, "enableWithdrawals", required=True),
                enable_internal_transfer=_flag(payload, "enableInternalTransfer"),
                permits_universal_transfer=_flag(payload, "permitsUniversalTransfer"),
                enable_spot_and_margin_trading=_flag(
                    payload, "enableSpotAndMarginTrading", required=True
                ),
                enable_margin=_flag(payload, "enableMargin"),
                enable_futures=_flag(payload, "enableFutures"),
                enable_vanilla_options=_flag(payload, "enableVanillaOptions"),
                enable_fix_api_trade=_flag(payload, "enableFixApiTrade"),
                enable_portfolio_margin_trading=_flag(payload, "enablePortfolioMarginTrading"),
            )
        except (KeyError, TypeError):
            raise BinanceRequestFailed(
                "Binance returned an unexpected API restrictions response."
            ) from None

    async def _signed_get(self, path: str) -> dict[str, Any]:
        timestamp = int(self._clock.now().timestamp() * 1000)
        query = urlencode({"recvWindow": RECV_WINDOW_MS, "timestamp": timestamp})
        signature = sign_query(query, self._api_secret)
        try:
            response = await self._http.get(
                f"{BINANCE_BASE_URL}{path}?{query}&signature={signature}",
                headers={"X-MBX-APIKEY": self._api_key},
            )
        except httpx.TimeoutException:
            raise BinanceRequestFailed("Binance request timed out.") from None
        except httpx.HTTPError as exc:
            raise BinanceRequestFailed(f"Binance request failed ({type(exc).__name__}).") from None
        return _parse_response(response)


def _flag(payload: dict[str, Any], name: str, *, required: bool = False) -> bool:
    value = payload[name] if required else payload.get(name, False)
    if not isinstance(value, bool):
        raise TypeError(name)
    return value


def _parse_response(response: httpx.Response) -> dict[str, Any]:
    try:
        body = response.json()
    except ValueError:
        body = None
    if response.status_code != httpx.codes.OK:
        detail = ""
        if isinstance(body, dict) and "msg" in body:
            detail = f": {body.get('code')} {body['msg']}"
        raise BinanceRequestFailed(f"Binance returned HTTP {response.status_code}{detail}")
    if not isinstance(body, dict):
        raise BinanceRequestFailed("Binance returned an unexpected response.")
    return body
