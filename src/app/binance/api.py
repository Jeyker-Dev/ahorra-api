from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounts.api import get_accounts_service
from app.accounts.service import AccountsService
from app.auth.dependencies import get_current_user
from app.binance.repository import SqlAlchemyBinanceConnectionRepository
from app.binance.schemas import (
    BinanceConnectIn,
    BinanceConnectionStatusOut,
    BinanceConnectOut,
)
from app.binance.service import BinanceCollaborators, BinanceService
from app.binance.wiring import build_cipher, build_gateway_factory
from app.clock import Clock
from app.config import Settings
from app.db import get_session
from app.users.domain import User

router = APIRouter(prefix="/binance", tags=["binance"])


def get_binance_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    accounts_service: Annotated[AccountsService, Depends(get_accounts_service)],
) -> BinanceService:
    """Build BinanceService with request-scoped repositories and app singletons."""
    clock: Clock = request.app.state.clock
    settings: Settings = request.app.state.settings
    return BinanceService(
        BinanceCollaborators(
            connections=SqlAlchemyBinanceConnectionRepository(session),
            accounts=accounts_service,
            gateways=build_gateway_factory(request.app.state.binance_http_client, clock),
            clock=clock,
            cipher=build_cipher(settings.binance_encryption_key),
        )
    )


@router.put("/connection", response_model=BinanceConnectOut)
async def connect(
    body: BinanceConnectIn,
    _current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[BinanceService, Depends(get_binance_service)],
) -> BinanceConnectOut:
    """Verify a read-only key, store it encrypted, and return its account id."""
    account_id = await service.connect(
        api_key=body.api_key.get_secret_value(),
        api_secret=body.api_secret.get_secret_value(),
    )
    return BinanceConnectOut(account_id=account_id)


@router.get("/connection", response_model=BinanceConnectionStatusOut)
async def read_connection(
    _current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[BinanceService, Depends(get_binance_service)],
) -> BinanceConnectionStatusOut:
    """Return whether Binance is connected and how the last sync went."""
    return BinanceConnectionStatusOut.from_domain(await service.status())


@router.delete("/connection", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect(
    _current_user: Annotated[User, Depends(get_current_user)],
    service: Annotated[BinanceService, Depends(get_binance_service)],
) -> Response:
    """Remove the stored key and secret; idempotent."""
    await service.disconnect()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
