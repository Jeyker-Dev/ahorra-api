from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounts.repository import (
    SqlAlchemyAccountBalanceRepository,
    SqlAlchemyAccountRepository,
)
from app.accounts.schemas import (
    AccountBalanceCreateIn,
    AccountBalanceOut,
    AccountCreateIn,
    AccountOut,
    AccountPatchIn,
)
from app.accounts.service import AccountCollaborators, AccountsService, RateSnapshot
from app.auth.dependencies import get_current_user
from app.clock import Clock
from app.db import get_session
from app.rates.api import get_rates_service
from app.rates.service import RatesService
from app.users.domain import User

router = APIRouter(prefix="/accounts", tags=["accounts"])


class _RatesServiceLookupAdapter:
    """Adapter exposing RatesService BCV and USDT lookups through RateLookup."""

    def __init__(self, rates_service: RatesService) -> None:
        self._rates_service = rates_service

    async def bcv_in_force(self, on: date) -> RateSnapshot | None:
        rate = await self._rates_service.bcv_in_force(on)
        if rate is None:
            return None
        return RateSnapshot(value=rate.value, value_date=rate.value_date)

    async def usdt_in_force(self, on: date) -> RateSnapshot | None:
        rate = await self._rates_service.usdt_in_force(on)
        if rate is None:
            return None
        return RateSnapshot(value=rate.value, value_date=rate.value_date)


def get_accounts_service(
    request: Request,
    session: Annotated[AsyncSession, Depends(get_session)],
    rates_service: Annotated[RatesService, Depends(get_rates_service)],
) -> AccountsService:
    """Build AccountsService with request-scoped repositories and app singletons."""
    clock: Clock = request.app.state.clock
    return AccountsService(
        collaborators=AccountCollaborators(
            accounts=SqlAlchemyAccountRepository(session),
            balances=SqlAlchemyAccountBalanceRepository(session),
            rates=_RatesServiceLookupAdapter(rates_service),
            clock=clock,
        )
    )


@router.post("", response_model=AccountOut, status_code=status.HTTP_201_CREATED)
async def create_account(
    body: AccountCreateIn,
    _current_user: Annotated[User, Depends(get_current_user)],
    accounts_service: Annotated[AccountsService, Depends(get_accounts_service)],
) -> AccountOut:
    """Create a single-currency account."""
    account = await accounts_service.create_account(
        account_id=body.id,
        name=body.name,
        kind=body.kind,
        currency=body.currency,
    )
    return AccountOut.from_domain(account)


@router.get("", response_model=list[AccountOut])
async def list_accounts(
    _current_user: Annotated[User, Depends(get_current_user)],
    accounts_service: Annotated[AccountsService, Depends(get_accounts_service)],
) -> list[AccountOut]:
    """List active accounts with their latest recorded balance snapshot."""
    items = await accounts_service.list_active_accounts_with_latest_balance()
    return [AccountOut.from_domain(account, latest) for account, latest in items]


@router.patch("/{account_id}", response_model=AccountOut)
async def rename_account(
    account_id: UUID,
    body: AccountPatchIn,
    _current_user: Annotated[User, Depends(get_current_user)],
    accounts_service: Annotated[AccountsService, Depends(get_accounts_service)],
) -> AccountOut:
    """Rename a non-deleted account."""
    account = await accounts_service.rename_account(account_id, name=body.name)
    return AccountOut.from_domain(account)


@router.delete("/{account_id}", response_model=AccountOut)
async def delete_account(
    account_id: UUID,
    _current_user: Annotated[User, Depends(get_current_user)],
    accounts_service: Annotated[AccountsService, Depends(get_accounts_service)],
) -> AccountOut:
    """Soft-delete an account idempotently."""
    account = await accounts_service.delete_account(account_id)
    return AccountOut.from_domain(account)


@router.post(
    "/{account_id}/balances",
    response_model=AccountBalanceOut,
    status_code=status.HTTP_201_CREATED,
)
async def record_balance(
    account_id: UUID,
    body: AccountBalanceCreateIn,
    _current_user: Annotated[User, Depends(get_current_user)],
    accounts_service: Annotated[AccountsService, Depends(get_accounts_service)],
) -> AccountBalanceOut:
    """Record a snapshot balance for a non-deleted account."""
    balance = await accounts_service.record_balance(
        account_id,
        balance_id=body.id,
        amount=body.amount,
        currency=body.currency,
        recorded_on=body.recorded_on,
    )
    return AccountBalanceOut.from_domain(balance)


@router.get("/{account_id}/balances", response_model=list[AccountBalanceOut])
async def list_balances(
    account_id: UUID,
    _current_user: Annotated[User, Depends(get_current_user)],
    accounts_service: Annotated[AccountsService, Depends(get_accounts_service)],
) -> list[AccountBalanceOut]:
    """List balance snapshots for a non-deleted account, latest first."""
    balances = await accounts_service.list_balances(account_id)
    return [AccountBalanceOut.from_domain(balance) for balance in balances]
