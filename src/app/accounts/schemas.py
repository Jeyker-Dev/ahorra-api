from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Self
from uuid import UUID

from pydantic import BaseModel, PlainSerializer

from app.accounts.domain import Account, AccountBalance, AccountCurrency, AccountKind

DecimalStr = Annotated[
    Decimal,
    PlainSerializer(str, return_type=str, when_used="json"),
]


class AccountCreateIn(BaseModel):
    """Request body for creating a single-currency account."""

    id: UUID | None = None
    name: str
    kind: AccountKind
    currency: AccountCurrency


class AccountPatchIn(BaseModel):
    """Request body for renaming an account."""

    name: str


class AccountBalanceCreateIn(BaseModel):
    """Request body for recording an account balance snapshot."""

    id: UUID | None = None
    amount: Decimal
    currency: AccountCurrency
    recorded_on: date


class AccountBalanceOut(BaseModel):
    """Public HTTP representation of an account balance snapshot."""

    id: UUID
    account_id: UUID
    amount: DecimalStr
    currency: AccountCurrency
    recorded_on: date
    bcv_rate_value: DecimalStr | None
    bcv_rate_date: date | None
    usdt_rate_value: DecimalStr | None
    usdt_rate_date: date | None
    created_at: datetime

    @classmethod
    def from_domain(cls, balance: AccountBalance) -> Self:
        """Build an HTTP response model from a domain AccountBalance."""
        return cls(
            id=balance.id,
            account_id=balance.account_id,
            amount=balance.amount,
            currency=balance.currency,
            recorded_on=balance.recorded_on,
            bcv_rate_value=balance.bcv_rate_value,
            bcv_rate_date=balance.bcv_rate_date,
            usdt_rate_value=balance.usdt_rate_value,
            usdt_rate_date=balance.usdt_rate_date,
            created_at=balance.created_at,
        )


class AccountOut(BaseModel):
    """Public HTTP representation of an account with its optional latest balance."""

    id: UUID
    name: str
    kind: AccountKind
    currency: AccountCurrency
    deleted_at: datetime | None
    created_at: datetime
    updated_at: datetime
    latest_balance: AccountBalanceOut | None = None

    @classmethod
    def from_domain(
        cls,
        account: Account,
        latest_balance: AccountBalance | None = None,
    ) -> Self:
        """Build an HTTP response model from a domain Account and optional latest balance."""
        return cls(
            id=account.id,
            name=account.name,
            kind=account.kind,
            currency=account.currency,
            deleted_at=account.deleted_at,
            created_at=account.created_at,
            updated_at=account.updated_at,
            latest_balance=(
                AccountBalanceOut.from_domain(latest_balance)
                if latest_balance is not None
                else None
            ),
        )
