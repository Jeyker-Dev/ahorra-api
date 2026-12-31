from datetime import UTC, datetime

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.binance.crypto import CredentialCipher
from app.main import create_app
from tests.integration.binance_support import (
    API_KEY,
    API_SECRET,
    ENCRYPTION_KEY,
    FakeBinance,
    FakeClock,
    create_auth_header,
    make_settings,
    migrated_db_url,
    restrictions_payload,
)

__all__ = ["migrated_db_url"]

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
BODY = {"api_key": API_KEY, "api_secret": API_SECRET}


async def _fetch_all(database_url: str, sql: str) -> list[tuple[object, ...]]:
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as conn:
            return [tuple(row) for row in (await conn.execute(text(sql))).all()]
    finally:
        await engine.dispose()


async def test_binance_endpoints_require_authentication(migrated_db_url: str) -> None:
    app = create_app(settings=make_settings(migrated_db_url), clock=FakeClock(NOW))

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        assert (await client.get("/binance/connection")).status_code == 401
        assert (await client.put("/binance/connection", json=BODY)).status_code == 401
        assert (await client.delete("/binance/connection")).status_code == 401


@pytest.mark.parametrize(
    "overrides",
    [
        {"enableWithdrawals": True},
        {"enableSpotAndMarginTrading": True},
        {"enableFutures": True},
        {"enableMargin": True},
        {"enableInternalTransfer": True},
        {"permitsUniversalTransfer": True},
        {"enableReading": False},
        {"ipRestrict": False},
    ],
)
async def test_connect_refuses_keys_that_are_not_read_only_and_ip_restricted(
    migrated_db_url: str,
    overrides: dict[str, object],
) -> None:
    fake = FakeBinance(restrictions=restrictions_payload(**overrides))
    app = create_app(settings=make_settings(migrated_db_url), clock=FakeClock(NOW))

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        app.state.binance_http_client = fake.http_client()
        headers = await create_auth_header(migrated_db_url, client, NOW)

        response = await client.put("/binance/connection", json=BODY, headers=headers)

        assert response.status_code == 422
        assert API_KEY not in response.text
        assert API_SECRET not in response.text

    assert await _fetch_all(migrated_db_url, "SELECT id FROM binance_connections") == []
    assert await _fetch_all(migrated_db_url, "SELECT id FROM accounts") == []
    assert fake.paths == ["/sapi/v1/account/apiRestrictions"]


async def test_connect_stores_encrypted_values_and_never_returns_them(
    migrated_db_url: str,
) -> None:
    fake = FakeBinance()
    app = create_app(settings=make_settings(migrated_db_url), clock=FakeClock(NOW))

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        app.state.binance_http_client = fake.http_client()
        headers = await create_auth_header(migrated_db_url, client, NOW)

        response = await client.put("/binance/connection", json=BODY, headers=headers)
        status = await client.get("/binance/connection", headers=headers)

    assert response.status_code == 200
    assert set(response.json()) == {"account_id"}
    assert API_KEY not in response.text
    assert API_SECRET not in response.text
    assert status.status_code == 200
    assert status.json() == {"connected": True, "last_synced_at": None, "last_error": None}

    rows = await _fetch_all(
        migrated_db_url,
        "SELECT api_key_encrypted, api_secret_encrypted, account_id FROM binance_connections",
    )
    assert len(rows) == 1
    key_token, secret_token, account_id = rows[0]
    assert isinstance(key_token, str)
    assert isinstance(secret_token, str)
    assert API_KEY not in key_token
    assert API_SECRET not in secret_token
    cipher = CredentialCipher(ENCRYPTION_KEY)
    assert cipher.decrypt(key_token) == API_KEY
    assert cipher.decrypt(secret_token) == API_SECRET
    assert str(account_id) == response.json()["account_id"]

    accounts = await _fetch_all(migrated_db_url, "SELECT id, kind, currency FROM accounts")
    assert [(str(a), k, c) for a, k, c in accounts] == [(str(account_id), "binance", "usd")]


async def test_status_without_connection_reports_not_connected(migrated_db_url: str) -> None:
    app = create_app(settings=make_settings(migrated_db_url), clock=FakeClock(NOW))

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers = await create_auth_header(migrated_db_url, client, NOW)
        response = await client.get("/binance/connection", headers=headers)

    assert response.status_code == 200
    assert response.json() == {"connected": False, "last_synced_at": None, "last_error": None}


async def test_second_connect_replaces_the_key_without_a_second_connection(
    migrated_db_url: str,
) -> None:
    fake = FakeBinance()
    app = create_app(settings=make_settings(migrated_db_url), clock=FakeClock(NOW))

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        app.state.binance_http_client = fake.http_client()
        headers = await create_auth_header(migrated_db_url, client, NOW)
        first = await client.put("/binance/connection", json=BODY, headers=headers)
        before = await _fetch_all(
            migrated_db_url, "SELECT id, api_key_encrypted FROM binance_connections"
        )

        # Fernet tokens are randomized, so a replaced credential changes the stored value.
        second = await client.put("/binance/connection", json=BODY, headers=headers)
        after = await _fetch_all(
            migrated_db_url, "SELECT id, api_key_encrypted FROM binance_connections"
        )

    assert first.status_code == second.status_code == 200
    assert first.json() == second.json()
    assert len(before) == len(after) == 1
    assert before[0][0] == after[0][0]
    assert before[0][1] != after[0][1]
    assert len(await _fetch_all(migrated_db_url, "SELECT id FROM accounts")) == 1


async def test_delete_removes_credentials_is_idempotent_and_keeps_the_account(
    migrated_db_url: str,
) -> None:
    fake = FakeBinance()
    app = create_app(settings=make_settings(migrated_db_url), clock=FakeClock(NOW))

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        app.state.binance_http_client = fake.http_client()
        headers = await create_auth_header(migrated_db_url, client, NOW)
        connected = await client.put("/binance/connection", json=BODY, headers=headers)
        account_id = connected.json()["account_id"]
        await client.post(
            f"/accounts/{account_id}/balances",
            json={"amount": "5.00", "currency": "usd", "recorded_on": "2026-12-30"},
            headers=headers,
        )

        first = await client.delete("/binance/connection", headers=headers)
        second = await client.delete("/binance/connection", headers=headers)
        status = await client.get("/binance/connection", headers=headers)
        rows_after_delete = await _fetch_all(migrated_db_url, "SELECT id FROM binance_connections")
        reconnected = await client.put("/binance/connection", json=BODY, headers=headers)

    assert first.status_code == second.status_code == 204
    assert status.json()["connected"] is False
    assert rows_after_delete == []
    assert reconnected.json()["account_id"] == account_id
    assert len(await _fetch_all(migrated_db_url, "SELECT id FROM accounts")) == 1
    assert len(await _fetch_all(migrated_db_url, "SELECT id FROM account_balances")) == 1


async def test_connect_without_encryption_key_returns_a_clear_error(
    migrated_db_url: str,
) -> None:
    app = create_app(
        settings=make_settings(migrated_db_url, encryption_key=None),
        clock=FakeClock(NOW),
    )

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers = await create_auth_header(migrated_db_url, client, NOW)
        response = await client.put("/binance/connection", json=BODY, headers=headers)
        health = await client.get("/health")
        status = await client.get("/binance/connection", headers=headers)

    assert response.status_code == 503
    assert "not configured" in response.json()["detail"]
    assert health.status_code == 200
    assert status.status_code == 200
