from datetime import datetime

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.binance.domain import BinanceConnection
from app.binance.models import BinanceConnectionModel


def _to_domain(model: BinanceConnectionModel) -> BinanceConnection:
    return BinanceConnection(
        id=model.id,
        api_key_encrypted=model.api_key_encrypted,
        api_secret_encrypted=model.api_secret_encrypted,
        account_id=model.account_id,
        created_at=model.created_at,
        updated_at=model.updated_at,
        last_synced_at=model.last_synced_at,
        last_error=model.last_error,
    )


class SqlAlchemyBinanceConnectionRepository:
    """SQLAlchemy persistence for the single Binance connection."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get(self) -> BinanceConnection | None:
        result = await self._session.execute(select(BinanceConnectionModel).limit(1))
        model = result.scalar_one_or_none()
        return _to_domain(model) if model is not None else None

    async def save(self, connection: BinanceConnection) -> BinanceConnection:
        """Insert the connection, or replace the stored credentials of the existing one."""
        model = await self._session.get(BinanceConnectionModel, connection.id)
        if model is None:
            model = BinanceConnectionModel(id=connection.id, created_at=connection.created_at)
            self._session.add(model)
        model.api_key_encrypted = connection.api_key_encrypted
        model.api_secret_encrypted = connection.api_secret_encrypted
        model.account_id = connection.account_id
        model.updated_at = connection.updated_at
        model.last_synced_at = connection.last_synced_at
        model.last_error = connection.last_error
        await self._session.commit()
        return _to_domain(model)

    async def delete(self) -> None:
        await self._session.execute(delete(BinanceConnectionModel))
        await self._session.commit()

    async def mark_synced(self, at: datetime) -> None:
        await self._session.execute(
            update(BinanceConnectionModel).values(last_synced_at=at, last_error=None, updated_at=at)
        )
        await self._session.commit()

    async def mark_failed(self, at: datetime, message: str) -> None:
        await self._session.execute(
            update(BinanceConnectionModel).values(last_error=message, updated_at=at)
        )
        await self._session.commit()
