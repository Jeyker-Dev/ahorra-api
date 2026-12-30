import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from app.auth.passwords import PasswordHasher
from app.config import Settings
from app.main import create_app
from app.rates.domain import ExchangeRate, RateKind, RateOrigin, RateStatus

TEST_JWT_SECRET = "test-secret-key-with-at-least-32-chars"

_TRUNCATE_SQL = (
    "TRUNCATE TABLE sync_tombstones, account_balances, accounts, "
    "exchange_rates, refresh_tokens, users CASCADE"
)


class _FakeClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def now(self) -> datetime:
        return self.current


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
            await conn.execute(text(_TRUNCATE_SQL))
        yield test_database_url
    finally:
        async with engine.begin() as conn:
            await conn.execute(text(_TRUNCATE_SQL))
        await engine.dispose()


def _make_settings(database_url: str) -> Settings:
    return Settings(
        _env_file=None,
        database_url=database_url,
        jwt_secret=SecretStr(TEST_JWT_SECRET),
    )


async def _create_auth_header(
    database_url: str,
    client: AsyncClient,
    now: datetime,
) -> dict[str, str]:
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
                    "created_at": now,
                    "updated_at": now,
                },
            )
    finally:
        await engine.dispose()

    resp = await client.post(
        "/auth/token",
        data={"username": "alice@example.com", "password": "correct-horse-12"},
    )
    return {"Authorization": f"Bearer {resp.json()['access_token']}"}


async def _insert_rate(
    database_url: str,
    kind: RateKind,
    value_date: date,
    value: Decimal,
    fetched_at: datetime,
) -> None:
    rate = ExchangeRate(
        id=uuid4(),
        kind=kind,
        value=value,
        value_date=value_date,
        origin=RateOrigin.bcv_html if kind == RateKind.bcv else RateOrigin.binance_p2p,
        status=RateStatus.confirmed,
        fetched_at=fetched_at,
    )
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(
                text(
                    "INSERT INTO exchange_rates "
                    "(id, kind, value, value_date, origin, status, fetched_at) "
                    "VALUES (:id, :kind, :value, :value_date, :origin, :status, :fetched_at)"
                ),
                {
                    "id": str(rate.id),
                    "kind": rate.kind.value,
                    "value": rate.value,
                    "value_date": rate.value_date,
                    "origin": rate.origin.value,
                    "status": rate.status.value,
                    "fetched_at": rate.fetched_at,
                },
            )
    finally:
        await engine.dispose()


async def test_accounts_endpoints_require_authentication(migrated_db_url: str) -> None:
    clock = _FakeClock(datetime(2026, 12, 29, 12, 0, tzinfo=UTC))
    app = create_app(settings=_make_settings(migrated_db_url), clock=clock)
    account_id = uuid4()

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        assert (await client.get("/accounts")).status_code == 401
        assert (
            await client.post(
                "/accounts",
                json={"name": "Cash", "kind": "cash", "currency": "usd"},
            )
        ).status_code == 401
        assert (
            await client.patch(f"/accounts/{account_id}", json={"name": "New"})
        ).status_code == 401
        assert (await client.delete(f"/accounts/{account_id}")).status_code == 401
        assert (
            await client.post(
                f"/accounts/{account_id}/balances",
                json={"amount": "10.00", "currency": "usd", "recorded_on": "2026-12-29"},
            )
        ).status_code == 401
        assert (await client.get(f"/accounts/{account_id}/balances")).status_code == 401


async def test_create_account_and_read_back_round_trips_kind_and_currency(
    migrated_db_url: str,
) -> None:
    t0 = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    clock = _FakeClock(t0)
    app = create_app(settings=_make_settings(migrated_db_url), clock=clock)

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers = await _create_auth_header(migrated_db_url, client, t0)
        created = await client.post(
            "/accounts",
            json={"name": "  Binance Wallet  ", "kind": "binance", "currency": "usd"},
            headers=headers,
        )
        assert created.status_code == 201
        body = created.json()
        assert body["name"] == "Binance Wallet"
        assert body["kind"] == "binance"
        assert body["currency"] == "usd"
        assert body["deleted_at"] is None
        assert body["latest_balance"] is None

        listed = await client.get("/accounts", headers=headers)
        assert listed.status_code == 200
        assert listed.json() == [body]

        patched = await client.patch(
            f"/accounts/{body['id']}",
            json={"name": "Binance Main"},
            headers=headers,
        )
        assert patched.status_code == 200
        assert patched.json()["name"] == "Binance Main"
        assert patched.json()["kind"] == "binance"
        assert patched.json()["currency"] == "usd"


async def test_balance_wrong_currency_rejected_with_422_and_no_row_written(
    migrated_db_url: str,
) -> None:
    t0 = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    clock = _FakeClock(t0)
    app = create_app(settings=_make_settings(migrated_db_url), clock=clock)

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers = await _create_auth_header(migrated_db_url, client, t0)
        acc = (
            await client.post(
                "/accounts",
                json={"name": "Bank USD", "kind": "bank", "currency": "usd"},
                headers=headers,
            )
        ).json()

        resp = await client.post(
            f"/accounts/{acc['id']}/balances",
            json={"amount": "150.00", "currency": "ves", "recorded_on": "2026-12-29"},
            headers=headers,
        )
        assert resp.status_code == 422
        assert isinstance(resp.json()["detail"], str)

    engine = create_async_engine(migrated_db_url)
    try:
        async with engine.connect() as conn:
            count = (await conn.execute(text("SELECT count(*) FROM account_balances"))).scalar_one()
            assert count == 0
    finally:
        await engine.dispose()


async def test_negative_balance_rejected_with_422(migrated_db_url: str) -> None:
    t0 = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    clock = _FakeClock(t0)
    app = create_app(settings=_make_settings(migrated_db_url), clock=clock)

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers = await _create_auth_header(migrated_db_url, client, t0)
        acc = (
            await client.post(
                "/accounts",
                json={"name": "Cash VES", "kind": "cash", "currency": "ves"},
                headers=headers,
            )
        ).json()

        resp = await client.post(
            f"/accounts/{acc['id']}/balances",
            json={"amount": "-5.00", "currency": "ves", "recorded_on": "2026-12-29"},
            headers=headers,
        )
        assert resp.status_code == 422
        assert isinstance(resp.json()["detail"], str)

        invalid_name = await client.post(
            "/accounts",
            json={"name": "   ", "kind": "cash", "currency": "ves"},
            headers=headers,
        )
        assert invalid_name.status_code == 422
        assert isinstance(invalid_name.json()["detail"], str)


async def test_latest_balance_by_recorded_on_and_saved_rates_do_not_change(
    migrated_db_url: str,
) -> None:
    t0 = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
    day1 = date(2026, 12, 20)
    day2 = date(2026, 12, 28)
    clock = _FakeClock(t0)
    app = create_app(settings=_make_settings(migrated_db_url), clock=clock)

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers = await _create_auth_header(migrated_db_url, client, t0)
        await _insert_rate(migrated_db_url, RateKind.bcv, day1, Decimal("50.12000000"), t0)
        await _insert_rate(migrated_db_url, RateKind.usdt, day1, Decimal("56.34000000"), t0)

        acc = (
            await client.post(
                "/accounts",
                json={"name": "Mercantil", "kind": "bank", "currency": "ves"},
                headers=headers,
            )
        ).json()

        first = await client.post(
            f"/accounts/{acc['id']}/balances",
            json={"amount": "5000.00", "currency": "ves", "recorded_on": day2.isoformat()},
            headers=headers,
        )
        assert first.status_code == 201
        first_body = first.json()
        assert first_body["bcv_rate_value"] == "50.12000000"
        assert first_body["bcv_rate_date"] == day1.isoformat()
        assert first_body["usdt_rate_value"] == "56.34000000"
        assert first_body["usdt_rate_date"] == day1.isoformat()

        # Newer rate arrives later and an older balance is recorded after
        t1 = t0 + timedelta(minutes=5)
        await _insert_rate(migrated_db_url, RateKind.bcv, day2, Decimal("80.00000000"), t1)
        await _insert_rate(migrated_db_url, RateKind.usdt, day2, Decimal("90.00000000"), t1)
        clock.current = t1

        older = await client.post(
            f"/accounts/{acc['id']}/balances",
            json={"amount": "2000.00", "currency": "ves", "recorded_on": day1.isoformat()},
            headers=headers,
        )
        assert older.status_code == 201

        accounts_list = (await client.get("/accounts", headers=headers)).json()
        assert len(accounts_list) == 1
        latest = accounts_list[0]["latest_balance"]
        assert latest["id"] == first_body["id"]
        assert latest["amount"] == "5000.00"
        assert latest["recorded_on"] == day2.isoformat()
        assert latest["bcv_rate_value"] == "50.12000000"
        assert latest["bcv_rate_date"] == day1.isoformat()
        assert latest["usdt_rate_value"] == "56.34000000"
        assert latest["usdt_rate_date"] == day1.isoformat()

        balances = (await client.get(f"/accounts/{acc['id']}/balances", headers=headers)).json()
        assert [b["id"] for b in balances] == [first_body["id"], older.json()["id"]]
        assert balances[0]["bcv_rate_value"] == "50.12000000"
        assert balances[0]["usdt_rate_value"] == "56.34000000"


async def test_soft_delete_is_idempotent_keeps_balances_and_excludes_from_active_list(
    migrated_db_url: str,
) -> None:
    t0 = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    clock = _FakeClock(t0)
    app = create_app(settings=_make_settings(migrated_db_url), clock=clock)

    async with (
        app.router.lifespan_context(app),
        AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client,
    ):
        headers = await _create_auth_header(migrated_db_url, client, t0)
        acc = (
            await client.post(
                "/accounts",
                json={"name": "Cash USD", "kind": "cash", "currency": "usd"},
                headers=headers,
            )
        ).json()
        balance = (
            await client.post(
                f"/accounts/{acc['id']}/balances",
                json={"amount": "200.00", "currency": "usd", "recorded_on": "2026-12-29"},
                headers=headers,
            )
        ).json()

        clock.current = t0 + timedelta(minutes=1)
        deleted_1 = await client.delete(f"/accounts/{acc['id']}", headers=headers)
        assert deleted_1.status_code == 200
        assert deleted_1.json()["deleted_at"] is not None

        clock.current = t0 + timedelta(minutes=5)
        deleted_2 = await client.delete(f"/accounts/{acc['id']}", headers=headers)
        assert deleted_2.status_code == 200
        assert deleted_2.json()["deleted_at"] == deleted_1.json()["deleted_at"]

        active = await client.get("/accounts", headers=headers)
        assert active.status_code == 200
        assert active.json() == []

    engine = create_async_engine(migrated_db_url)
    try:
        async with engine.connect() as conn:
            row = (
                await conn.execute(
                    text("SELECT account_id, amount FROM account_balances WHERE id = :id"),
                    {"id": balance["id"]},
                )
            ).one()
            assert row.account_id == UUID(acc["id"])
            assert row.amount == Decimal("200.00")
    finally:
        await engine.dispose()
