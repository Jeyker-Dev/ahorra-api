from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from enum import StrEnum
from uuid import UUID


class AccountKind(StrEnum):
    """Supported account kinds for Phase 4."""

    cash = "cash"
    bank = "bank"
    binance = "binance"


class AccountCurrency(StrEnum):
    """Currencies supported for accounts and their recorded balances."""

    usd = "usd"
    ves = "ves"


@dataclass(frozen=True, slots=True)
class Account:
    """Domain entity representing a single-currency financial account."""

    id: UUID
    name: str
    kind: AccountKind
    currency: AccountCurrency
    deleted_at: datetime | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class AccountBalance:
    """Snapshot balance recorded for an account.

    Stored exchange rates capture the rates in effect when the balance was
    recorded and are never recalculated retroactively.
    """

    id: UUID
    account_id: UUID
    amount: Decimal
    currency: AccountCurrency
    recorded_on: date
    bcv_rate_value: Decimal | None
    bcv_rate_date: date | None
    usdt_rate_value: Decimal | None
    usdt_rate_date: date | None
    created_at: datetime
