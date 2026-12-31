from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date

import httpx

from app.accounts.repository import (
    SqlAlchemyAccountBalanceRepository,
    SqlAlchemyAccountRepository,
)
from app.accounts.service import AccountCollaborators, AccountsService, RateSnapshot
from app.binance.client import build_binance_http_client
from app.binance.repository import SqlAlchemyBinanceConnectionRepository
from app.binance.service import BinanceCollaborators, BinanceService
from app.binance.wiring import build_cipher, build_gateway_factory
from app.clock import Clock, SystemClock
from app.config import Settings
from app.db import create_engine, create_session_factory
from app.rates.repository import SqlAlchemyExchangeRateRepository


class _RateLookup:
    """RateLookup reading the rates already stored in the database."""

    def __init__(self, repository: SqlAlchemyExchangeRateRepository) -> None:
        self._repository = repository

    async def bcv_in_force(self, on: date) -> RateSnapshot | None:
        rate = await self._repository.latest_bcv_in_force(on)
        return RateSnapshot(value=rate.value, value_date=rate.value_date) if rate else None

    async def usdt_in_force(self, on: date) -> RateSnapshot | None:
        rate = await self._repository.latest_usdt_in_force(on)
        return RateSnapshot(value=rate.value, value_date=rate.value_date) if rate else None


@asynccontextmanager
async def open_binance_service(
    settings: Settings,
    *,
    http_client: httpx.AsyncClient | None = None,
    clock: Clock | None = None,
) -> AsyncIterator[BinanceService]:
    """Yield a wired BinanceService and dispose of DB/HTTP resources on exit."""
    resolved_clock = clock or SystemClock()
    owns_client = http_client is None
    http = http_client or build_binance_http_client()
    engine = create_engine(settings.database_url)
    try:
        session_factory = create_session_factory(engine)
        async with session_factory() as session:
            accounts = AccountsService(
                AccountCollaborators(
                    accounts=SqlAlchemyAccountRepository(session),
                    balances=SqlAlchemyAccountBalanceRepository(session),
                    rates=_RateLookup(SqlAlchemyExchangeRateRepository(session)),
                    clock=resolved_clock,
                )
            )
            yield BinanceService(
                BinanceCollaborators(
                    connections=SqlAlchemyBinanceConnectionRepository(session),
                    accounts=accounts,
                    gateways=build_gateway_factory(http, resolved_clock),
                    clock=resolved_clock,
                    cipher=build_cipher(settings.binance_encryption_key),
                )
            )
    finally:
        if owns_client:
            await http.aclose()
        await engine.dispose()
