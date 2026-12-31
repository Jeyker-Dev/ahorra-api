"""Shared fakes and builders for the Binance integration tests."""

import asyncio
import hashlib
import hmac
from collections.abc import AsyncIterator
from datetime import UTC, datetime
from uuid import uuid4

import httpx
import pytest
from alembic import command
from alembic.config import Config
from cryptography.fernet import Fernet
from httpx import AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.auth.passwords import PasswordHasher
from app.config import Settings

TEST_JWT_SECRET = "test-secret-key-with-at-least-32-chars"
API_KEY = "test-api-key-AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"
API_SECRET = "test-api-secret-BBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBBB"
ENCRYPTION_KEY = Fernet.generate_key().decode()

TRUNCATE_SQL = (
    "TRUNCATE TABLE binance_connections, sync_tombstones, account_balances, accounts, "
    "exchange_rates, refresh_tokens, users CASCADE"
)


class FakeClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def now(self) -> datetime:
        return self.current


def make_settings(database_url: str, *, encryption_key: str | None = ENCRYPTION_KEY) -> Settings:
    return Settings(
        _env_file=None,
        database_url=database_url,
        jwt_secret=SecretStr(TEST_JWT_SECRET),
        binance_encryption_key=SecretStr(encryption_key) if encryption_key else None,
    )


def restrictions_payload(**overrides: object) -> dict[str, object]:
    payload: dict[str, object] = {
        "ipRestrict": True,
        "createTime": 1623840271000,
        "enableReading": True,
        "enableWithdrawals": False,
        "enableInternalTransfer": False,
        "enableMargin": False,
        "enableFutures": False,
        "permitsUniversalTransfer": False,
        "enableVanillaOptions": False,
        "enableFixApiTrade": False,
        "enableFixReadOnly": True,
        "enableSpotAndMarginTrading": False,
        "enablePortfolioMarginTrading": False,
    }
    payload.update(overrides)
    return payload


def account_payload(free: str, locked: str) -> dict[str, object]:
    return {
        "accountType": "SPOT",
        "balances": [
            {"asset": "BTC", "free": "0.5", "locked": "0.0"},
            {"asset": "USDT", "free": free, "locked": locked},
        ],
        "permissions": ["SPOT"],
    }


class FakeBinance:
    """httpx mock transport that validates signatures like Binance does."""

    def __init__(
        self,
        *,
        restrictions: dict[str, object] | None = None,
        account: dict[str, object] | None = None,
        status_code: int = 200,
        secret: str = API_SECRET,
    ) -> None:
        self.restrictions = restrictions if restrictions is not None else restrictions_payload()
        self.account = account if account is not None else account_payload("10.5", "2.25")
        self.status_code = status_code
        self.secret = secret
        self.requests: list[httpx.Request] = []

    def _handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        query = request.url.query.decode()
        unsigned, _, signature = query.rpartition("&signature=")
        expected = hmac.new(self.secret.encode(), unsigned.encode(), hashlib.sha256).hexdigest()
        if request.headers.get("X-MBX-APIKEY") != API_KEY or signature != expected:
            return httpx.Response(401, json={"code": -2014, "msg": "API-key format invalid."})
        if self.status_code != httpx.codes.OK:
            return httpx.Response(
                self.status_code, json={"code": -1021, "msg": "Timestamp outside recvWindow."}
            )
        if request.url.path == "/sapi/v1/account/apiRestrictions":
            return httpx.Response(200, json=self.restrictions)
        if request.url.path == "/api/v3/account":
            return httpx.Response(200, json=self.account)
        return httpx.Response(404, json={"code": 0, "msg": "unexpected path"})

    def http_client(self) -> httpx.AsyncClient:
        return httpx.AsyncClient(transport=httpx.MockTransport(self._handle))

    @property
    def paths(self) -> list[str]:
        return [request.url.path for request in self.requests]


@pytest.fixture
async def migrated_db_url(
    test_database_url: str,
    ensure_test_database: None,
) -> AsyncIterator[str]:
    _ = ensure_test_database
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", test_database_url)
    await asyncio.to_thread(command.upgrade, cfg, "head")

    engine = create_async_engine(test_database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(TRUNCATE_SQL))
        yield test_database_url
    finally:
        async with engine.begin() as conn:
            await conn.execute(text(TRUNCATE_SQL))
        await engine.dispose()


async def create_auth_header(
    database_url: str,
    client: AsyncClient,
    now: datetime | None = None,
) -> dict[str, str]:
    created = now or datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
    password_hash = PasswordHasher().hash("correct-horse-12")
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO users "
                    "(id, email, password_hash, is_active, created_at, updated_at) "
                    "VALUES (:id, :email, :password_hash, true, :created_at, :updated_at)"
                ),
                {
                    "id": str(uuid4()),
                    "email": "alice@example.com",
                    "password_hash": password_hash,
                    "created_at": created,
                    "updated_at": created,
                },
            )
    finally:
        await engine.dispose()

    resp = await client.post(
        "/auth/token",
        data={"username": "alice@example.com", "password": "correct-horse-12"},
    )
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}
