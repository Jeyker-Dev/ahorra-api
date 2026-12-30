from collections.abc import Sequence
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Protocol
from uuid import UUID, uuid4

from app.accounts.domain import Account, AccountBalance, AccountCurrency, AccountKind
from app.accounts.errors import AccountNotFound
from app.accounts.rules import (
    normalize_account_balance_amount,
    normalize_account_name,
    validate_account_balance_currency,
)
from app.clock import Clock


@dataclass(frozen=True, slots=True)
class RateSnapshot:
    """Minimal exchange rate snapshot stored on account balances."""

    value: Decimal
    value_date: date


class RateLookup(Protocol):
    """Port for looking up BCV and USDT exchange rates in force on a given date."""

    async def bcv_in_force(self, on: date) -> RateSnapshot | None: ...

    async def usdt_in_force(self, on: date) -> RateSnapshot | None: ...


class AccountRepository(Protocol):
    """Persistence port for financial accounts."""

    async def get_by_id(self, account_id: UUID) -> Account | None: ...

    async def list_active(self) -> list[Account]: ...

    async def insert_if_absent(self, account: Account) -> tuple[Account, bool]: ...

    async def update(self, account: Account) -> Account: ...

    async def list_changed_between(
        self,
        since: datetime | None,
        until: datetime,
    ) -> list[Account]: ...


class AccountBalanceRepository(Protocol):
    """Persistence port for account balance snapshots."""

    async def get_by_id(self, balance_id: UUID) -> AccountBalance | None: ...

    async def list_for_account(self, account_id: UUID) -> list[AccountBalance]: ...

    async def list_latest_for_accounts(
        self,
        account_ids: Sequence[UUID],
    ) -> dict[UUID, AccountBalance]: ...

    async def insert_if_absent(self, balance: AccountBalance) -> tuple[AccountBalance, bool]: ...

    async def list_changed_between(
        self,
        since: datetime | None,
        until: datetime,
    ) -> list[AccountBalance]: ...


@dataclass(frozen=True, slots=True)
class AccountCollaborators:
    """Grouped collaborators injected into AccountsService."""

    accounts: AccountRepository
    balances: AccountBalanceRepository
    rates: RateLookup
    clock: Clock


class AccountsService:
    """Application service managing accounts and snapshot balances."""

    def __init__(self, collaborators: AccountCollaborators) -> None:
        self._accounts = collaborators.accounts
        self._balances = collaborators.balances
        self._rates = collaborators.rates
        self._clock = collaborators.clock

    async def create_account(
        self,
        *,
        name: str,
        kind: AccountKind,
        currency: AccountCurrency,
        account_id: UUID | None = None,
    ) -> Account:
        """Create a single-currency account."""
        normalized_name = normalize_account_name(name)
        now = self._clock.now()
        candidate = Account(
            id=account_id or uuid4(),
            name=normalized_name,
            kind=kind,
            currency=currency,
            deleted_at=None,
            created_at=now,
            updated_at=now,
        )
        saved, _ = await self._accounts.insert_if_absent(candidate)
        return saved

    async def list_active_accounts_with_latest_balance(
        self,
    ) -> list[tuple[Account, AccountBalance | None]]:
        """List non-deleted accounts paired with their latest balance snapshot."""
        accounts = await self._accounts.list_active()
        if not accounts:
            return []
        latest_by_id = await self._balances.list_latest_for_accounts([a.id for a in accounts])
        return [(account, latest_by_id.get(account.id)) for account in accounts]

    async def rename_account(self, account_id: UUID, *, name: str) -> Account:
        """Rename a non-deleted account, leaving kind and currency unchanged."""
        normalized_name = normalize_account_name(name)
        existing = await self._require_non_deleted_account(account_id)
        if existing.name == normalized_name:
            return existing
        now = self._clock.now()
        return await self._accounts.update(replace(existing, name=normalized_name, updated_at=now))

    async def delete_account(self, account_id: UUID) -> Account:
        """Soft-delete an account idempotently while keeping its balances."""
        existing = await self._accounts.get_by_id(account_id)
        if existing is None:
            raise AccountNotFound(f"Account {account_id} was not found.")
        if existing.deleted_at is not None:
            return existing
        now = self._clock.now()
        return await self._accounts.update(replace(existing, deleted_at=now, updated_at=now))

    async def record_balance(
        self,
        account_id: UUID,
        *,
        amount: Decimal,
        currency: AccountCurrency,
        recorded_on: date,
        balance_id: UUID | None = None,
    ) -> AccountBalance:
        """Record a snapshot balance with the BCV and USDT rates in effect on recorded_on."""
        normalized_amount = normalize_account_balance_amount(amount)
        account = await self._require_non_deleted_account(account_id)
        validate_account_balance_currency(account=account, currency=currency)

        bcv = await self._rates.bcv_in_force(recorded_on)
        usdt = await self._rates.usdt_in_force(recorded_on)
        now = self._clock.now()
        candidate = AccountBalance(
            id=balance_id or uuid4(),
            account_id=account.id,
            amount=normalized_amount,
            currency=currency,
            recorded_on=recorded_on,
            bcv_rate_value=bcv.value if bcv is not None else None,
            bcv_rate_date=bcv.value_date if bcv is not None else None,
            usdt_rate_value=usdt.value if usdt is not None else None,
            usdt_rate_date=usdt.value_date if usdt is not None else None,
            created_at=now,
        )
        saved, _ = await self._balances.insert_if_absent(candidate)
        return saved

    async def list_balances(self, account_id: UUID) -> list[AccountBalance]:
        """List stored balance snapshots for a non-deleted account, latest first."""
        await self._require_non_deleted_account(account_id)
        return await self._balances.list_for_account(account_id)

    async def list_accounts_changed_between(
        self,
        since: datetime | None,
        until: datetime,
    ) -> list[Account]:
        """Return accounts changed in (since, until] ordered by (updated_at, id)."""
        return await self._accounts.list_changed_between(since, until)

    async def list_balances_changed_between(
        self,
        since: datetime | None,
        until: datetime,
    ) -> list[AccountBalance]:
        """Return balance snapshots created in (since, until] ordered by (created_at, id)."""
        return await self._balances.list_changed_between(since, until)

    async def _require_non_deleted_account(self, account_id: UUID) -> Account:
        account = await self._accounts.get_by_id(account_id)
        if account is None or account.deleted_at is not None:
            raise AccountNotFound(f"Account {account_id} was not found.")
        return account
