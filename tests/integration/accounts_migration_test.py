import asyncio
from datetime import UTC, date, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

_PREV_REVISION = "bfc53e7bab89"
_TRUNCATE_SQL = "TRUNCATE TABLE sync_tombstones, account_balances, accounts CASCADE"


def _alembic_config(database_url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def _get_table_names(conn: Connection) -> set[str]:
    return set(inspect(conn).get_table_names())


def _get_columns(conn: Connection, table: str) -> dict[str, dict[str, object]]:
    return {col["name"]: dict(col) for col in inspect(conn).get_columns(table)}


def _get_index_names(conn: Connection, table: str) -> set[str]:
    return {idx["name"] for idx in inspect(conn).get_indexes(table) if idx["name"] is not None}


def _get_fk_ondelete(conn: Connection, table: str) -> list[str | None]:
    return [fk["options"].get("ondelete") for fk in inspect(conn).get_foreign_keys(table)]


async def _insert_account(engine: AsyncEngine, **overrides: object) -> UUID:
    account_id = uuid4()
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    params: dict[str, object] = {
        "id": str(account_id),
        "name": f"Account-{account_id.hex[:8]}",
        "kind": "cash",
        "currency": "usd",
        "deleted_at": None,
        "created_at": now,
        "updated_at": now,
    }
    params.update(overrides)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO accounts "
                "(id, name, kind, currency, deleted_at, created_at, updated_at) "
                "VALUES (:id, :name, :kind, :currency, :deleted_at, :created_at, :updated_at)"
            ),
            params,
        )
    return account_id


async def _insert_balance(
    engine: AsyncEngine,
    account_id: UUID,
    **overrides: object,
) -> UUID:
    balance_id = uuid4()
    now = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    params: dict[str, object] = {
        "id": str(balance_id),
        "account_id": str(account_id),
        "amount": Decimal("100.00"),
        "currency": "usd",
        "recorded_on": date(2026, 12, 29),
        "bcv_rate_value": None,
        "bcv_rate_date": None,
        "usdt_rate_value": None,
        "usdt_rate_date": None,
        "created_at": now,
    }
    params.update(overrides)
    async with engine.begin() as conn:
        await conn.execute(
            text(
                "INSERT INTO account_balances "
                "(id, account_id, amount, currency, recorded_on, "
                "bcv_rate_value, bcv_rate_date, usdt_rate_value, usdt_rate_date, created_at) "
                "VALUES (:id, :account_id, :amount, :currency, :recorded_on, "
                ":bcv_rate_value, :bcv_rate_date, :usdt_rate_value, :usdt_rate_date, :created_at)"
            ),
            params,
        )
    return balance_id


@pytest.mark.usefixtures("ensure_test_database")
async def test_accounts_migration_upgrade_and_downgrade_on_empty_db(
    test_database_url: str,
) -> None:
    cfg = _alembic_config(test_database_url)
    await asyncio.to_thread(command.downgrade, cfg, "base")
    await asyncio.to_thread(command.upgrade, cfg, "head")

    engine = create_async_engine(test_database_url)
    try:
        async with engine.connect() as conn:
            assert {"accounts", "account_balances"}.issubset(await conn.run_sync(_get_table_names))
            assert set(await conn.run_sync(_get_columns, "accounts")) == {
                "id",
                "name",
                "kind",
                "currency",
                "deleted_at",
                "created_at",
                "updated_at",
            }
            assert set(await conn.run_sync(_get_columns, "account_balances")) == {
                "id",
                "account_id",
                "amount",
                "currency",
                "recorded_on",
                "bcv_rate_value",
                "bcv_rate_date",
                "usdt_rate_value",
                "usdt_rate_date",
                "created_at",
            }
            assert "ix_accounts_updated_at" in await conn.run_sync(_get_index_names, "accounts")
            assert "ix_account_balances_account_id_recorded_on_created_at" in await conn.run_sync(
                _get_index_names, "account_balances"
            )
            assert "ix_account_balances_created_at" in await conn.run_sync(
                _get_index_names, "account_balances"
            )
            assert await conn.run_sync(_get_fk_ondelete, "account_balances") == ["RESTRICT"]

            triggers = set(
                (
                    await conn.execute(
                        text(
                            "SELECT tgname FROM pg_trigger "
                            "WHERE NOT tgisinternal AND tgname IN ("
                            "'tr_accounts_sync_tombstone', "
                            "'tr_account_balances_sync_tombstone')"
                        )
                    )
                )
                .scalars()
                .all()
            )
            assert triggers == {
                "tr_accounts_sync_tombstone",
                "tr_account_balances_sync_tombstone",
            }

        await asyncio.to_thread(command.downgrade, cfg, _PREV_REVISION)

        async with engine.connect() as conn:
            tables_after = await conn.run_sync(_get_table_names)
            assert "accounts" not in tables_after
            assert "account_balances" not in tables_after
            triggers_after = (
                await conn.execute(
                    text(
                        "SELECT tgname FROM pg_trigger "
                        "WHERE NOT tgisinternal AND tgname IN ("
                        "'tr_accounts_sync_tombstone', "
                        "'tr_account_balances_sync_tombstone')"
                    )
                )
            ).all()
            assert triggers_after == []

        await asyncio.to_thread(command.upgrade, cfg, "head")
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
        await engine.dispose()


@pytest.mark.usefixtures("ensure_test_database")
async def test_accounts_constraints_and_tombstone_triggers(test_database_url: str) -> None:
    cfg = _alembic_config(test_database_url)
    await asyncio.to_thread(command.upgrade, cfg, "head")

    engine = create_async_engine(test_database_url)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(_TRUNCATE_SQL))

        with pytest.raises(IntegrityError):
            await _insert_account(engine, name="   ")
        with pytest.raises(IntegrityError):
            await _insert_account(engine, kind="crypto")
        with pytest.raises(IntegrityError):
            await _insert_account(engine, currency="eur")

        account_id = await _insert_account(engine, kind="binance", currency="usd")

        with pytest.raises(IntegrityError):
            await _insert_balance(engine, account_id, amount=Decimal("-0.01"))
        with pytest.raises(IntegrityError):
            await _insert_balance(engine, account_id, currency="eur")
        with pytest.raises(IntegrityError):
            await _insert_balance(engine, account_id, bcv_rate_value=Decimal("0"))
        with pytest.raises(IntegrityError):
            await _insert_balance(engine, account_id, bcv_rate_value=Decimal("50.00"))

        balance_id = await _insert_balance(engine, account_id, amount=Decimal("0.00"))

        # Hard-deleting balance and account records tombstones via triggers
        async with engine.begin() as conn:
            await conn.execute(
                text("DELETE FROM account_balances WHERE id = :id"),
                {"id": str(balance_id)},
            )
            await conn.execute(
                text("DELETE FROM accounts WHERE id = :id"),
                {"id": str(account_id)},
            )

        async with engine.connect() as conn:
            rows = (
                await conn.execute(
                    text("SELECT entity, id FROM sync_tombstones ORDER BY entity, id")
                )
            ).all()
            assert set(rows) == {
                ("account_balances", balance_id),
                ("accounts", account_id),
            }
    finally:
        async with engine.begin() as conn:
            await conn.execute(text(_TRUNCATE_SQL))
        await engine.dispose()
