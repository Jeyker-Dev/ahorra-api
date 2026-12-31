import asyncio
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection, inspect, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

_PREV_REVISION = "6541e5535353"


def _alembic_config(database_url: str) -> Config:
    cfg = Config("alembic.ini")
    cfg.set_main_option("sqlalchemy.url", database_url)
    return cfg


def _tables(conn: Connection) -> set[str]:
    return set(inspect(conn).get_table_names())


def _columns(conn: Connection) -> dict[str, str]:
    return {
        col["name"]: str(col["type"]).upper()
        for col in inspect(conn).get_columns("binance_connections")
    }


@pytest.mark.usefixtures("ensure_test_database")
async def test_binance_migration_upgrades_and_downgrades_on_empty_db(
    test_database_url: str,
) -> None:
    cfg = _alembic_config(test_database_url)
    await asyncio.to_thread(command.downgrade, cfg, "base")
    await asyncio.to_thread(command.upgrade, cfg, "head")

    engine = create_async_engine(test_database_url)
    try:
        async with engine.connect() as conn:
            assert "binance_connections" in await conn.run_sync(_tables)
            columns = await conn.run_sync(_columns)
            assert set(columns) == {
                "id",
                "api_key_encrypted",
                "api_secret_encrypted",
                "account_id",
                "created_at",
                "updated_at",
                "last_synced_at",
                "last_error",
            }
            assert columns["api_key_encrypted"] == "TEXT"
            assert columns["api_secret_encrypted"] == "TEXT"

        await asyncio.to_thread(command.downgrade, cfg, _PREV_REVISION)
        async with engine.connect() as conn:
            assert "binance_connections" not in await conn.run_sync(_tables)
    finally:
        await asyncio.to_thread(command.upgrade, cfg, "head")
        await engine.dispose()


@pytest.mark.usefixtures("ensure_test_database")
async def test_only_one_connection_row_can_exist(test_database_url: str) -> None:
    cfg = _alembic_config(test_database_url)
    await asyncio.to_thread(command.upgrade, cfg, "head")
    engine = create_async_engine(test_database_url)
    account_id = uuid4()
    insert_account = text(
        "INSERT INTO accounts (id, name, kind, currency, created_at, updated_at) "
        "VALUES (:id, 'Binance', 'binance', 'usd', now(), now())"
    )
    insert_connection = text(
        "INSERT INTO binance_connections "
        "(id, api_key_encrypted, api_secret_encrypted, account_id, created_at, updated_at) "
        "VALUES (:id, 'k', 's', :account_id, now(), now())"
    )
    try:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE TABLE binance_connections, accounts CASCADE"))
            await conn.execute(insert_account, {"id": str(account_id)})
            await conn.execute(
                insert_connection, {"id": str(uuid4()), "account_id": str(account_id)}
            )
        with pytest.raises(IntegrityError):
            async with engine.begin() as conn:
                await conn.execute(
                    insert_connection, {"id": str(uuid4()), "account_id": str(account_id)}
                )
    finally:
        async with engine.begin() as conn:
            await conn.execute(text("TRUNCATE TABLE binance_connections, accounts CASCADE"))
        await engine.dispose()
