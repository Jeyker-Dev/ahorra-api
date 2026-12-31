from datetime import datetime
from typing import Self
from uuid import UUID

from pydantic import BaseModel, Field, SecretStr

from app.binance.service import ConnectionStatus


class BinanceConnectIn(BaseModel):
    """Request body for connecting a read-only Binance API key."""

    api_key: SecretStr = Field(min_length=1)
    api_secret: SecretStr = Field(min_length=1)


class BinanceConnectOut(BaseModel):
    """Response of a successful connect: only the account id."""

    account_id: UUID


class BinanceConnectionStatusOut(BaseModel):
    """Connection status; never carries credentials."""

    connected: bool
    last_synced_at: datetime | None
    last_error: str | None

    @classmethod
    def from_domain(cls, status: ConnectionStatus) -> Self:
        return cls(
            connected=status.connected,
            last_synced_at=status.last_synced_at,
            last_error=status.last_error,
        )
