import importlib.util
import logging
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import ModuleType
from uuid import uuid4

import pytest
from httpx import ASGITransport, AsyncClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.main import create_app
from tests.integration.binance_support import (
    API_KEY,
    API_SECRET,
    FakeBinance,
    FakeClock,
    account_payload,
    create_auth_header,
    make_settings,
    migrated_db_url,
)

__all__ = ["migrated_db_url"]

NOW = datetime(2026, 12, 30, 12, 0, tzinfo=UTC)
LATER = datetime(2026, 12, 30, 12, 5, tzinfo=UTC)
BODY = {"api_key": API_KEY, "api_secret": API_SECRET}


def _load_script() -> ModuleType:
    path = Path("scripts") / "sync_binance.py"
    spec = importlib.util.spec_from_file_location("script_sync_binance", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _connect(database_url: str, fake: FakeBinance) -> str:
    app = create_app(settings=make_settings(database_url), clock=FakeClock(NOW))
    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        app.state.binance_http_client = fake.http_client()
        headers = await create_auth_header(database_url, client, NOW)
        response = await client.put("/binance/connection", json=BODY, headers=headers)
        assert response.status_code == 200
        account_id: str = response.json()["account_id"]
        return account_id


async def _insert_rate(database_url: str, kind: str, value: str, value_date: date) -> None:
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO exchange_rates "
                    "(id, kind, value, value_date, origin, status, fetched_at) "
                    "VALUES (:id, :kind, :value, :value_date, :origin, 'confirmed', :fetched_at)"
                ),
                {
                    "id": str(uuid4()),
                    "kind": kind,
                    "value": Decimal(value),
                    "value_date": value_date,
                    "origin": "bcv_html" if kind == "bcv" else "binance_p2p",
                    "fetched_at": NOW,
                },
            )
    finally:
        await engine.dispose()


async def _rows(database_url: str, sql: str) -> list[tuple[object, ...]]:
    engine = create_async_engine(database_url)
    try:
        async with engine.connect() as conn:
            return [tuple(row) for row in (await conn.execute(text(sql))).all()]
    finally:
        await engine.dispose()


async def test_sync_records_one_usd_balance_with_usdt_free_plus_locked(
    migrated_db_url: str,
) -> None:
    fake = FakeBinance(account=account_payload("10.50", "2.25"))
    account_id = await _connect(migrated_db_url, fake)
    await _insert_rate(migrated_db_url, "bcv", "50.12345678", date(2026, 12, 30))
    await _insert_rate(migrated_db_url, "usdt", "52.5", date(2026, 12, 30))
    script = _load_script()

    exit_code = await script.run(
        settings=make_settings(migrated_db_url),
        http_client=fake.http_client(),
        clock=FakeClock(LATER),
    )

    assert exit_code == 0
    balances = await _rows(
        migrated_db_url,
        "SELECT account_id, amount, currency, recorded_on, bcv_rate_value, usdt_rate_value "
        "FROM account_balances",
    )
    assert [(str(row[0]), *row[1:]) for row in balances] == [
        (
            account_id,
            Decimal("12.75"),
            "usd",
            date(2026, 12, 30),
            Decimal("50.12345678"),
            Decimal("52.50000000"),
        )
    ]
    state = await _rows(
        migrated_db_url, "SELECT last_synced_at, last_error FROM binance_connections"
    )
    assert state == [(LATER, None)]


async def test_failing_binance_response_sets_last_error_and_logs_no_secrets(
    migrated_db_url: str,
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _connect(migrated_db_url, FakeBinance())
    failing = FakeBinance(status_code=400)
    script = _load_script()
    caplog.set_level(logging.DEBUG)

    exit_code = await script.run(
        settings=make_settings(migrated_db_url),
        http_client=failing.http_client(),
        clock=FakeClock(LATER),
    )

    assert exit_code == 1
    assert await _rows(migrated_db_url, "SELECT id FROM account_balances") == []
    state = await _rows(
        migrated_db_url, "SELECT last_synced_at, last_error FROM binance_connections"
    )
    assert state[0][0] is None
    last_error = state[0][1]
    assert isinstance(last_error, str)
    assert last_error

    signature = failing.requests[0].url.query.decode().rpartition("signature=")[2]
    assert signature
    visible = f"{caplog.text} {last_error}"
    for secret in (API_KEY, API_SECRET, signature):
        assert secret not in visible


async def test_sync_without_connection_does_nothing(migrated_db_url: str) -> None:
    fake = FakeBinance()
    script = _load_script()

    exit_code = await script.run(
        settings=make_settings(migrated_db_url),
        http_client=fake.http_client(),
        clock=FakeClock(LATER),
    )

    assert exit_code == 0
    assert fake.requests == []
    assert await _rows(migrated_db_url, "SELECT id FROM account_balances") == []
