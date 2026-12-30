from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from app.accounts.domain import Account, AccountBalance, AccountCurrency, AccountKind
from app.accounts.errors import (
    AccountCurrencyMismatch,
    AccountNotFound,
    InvalidAccountBalanceAmount,
    InvalidAccountName,
)
from app.accounts.service import (
    AccountCollaborators,
    AccountsService,
    RateSnapshot,
)


class _FakeClock:
    def __init__(self, current: datetime) -> None:
        self.current = current

    def now(self) -> datetime:
        return self.current


class _FakeRates:
    def __init__(
        self,
        *,
        bcv: dict[date, RateSnapshot] | None = None,
        usdt: dict[date, RateSnapshot] | None = None,
    ) -> None:
        self.bcv = bcv or {}
        self.usdt = usdt or {}

    async def bcv_in_force(self, on: date) -> RateSnapshot | None:
        eligible = [d for d in self.bcv if d <= on]
        if not eligible:
            return None
        return self.bcv[max(eligible)]

    async def usdt_in_force(self, on: date) -> RateSnapshot | None:
        eligible = [d for d in self.usdt if d <= on]
        if not eligible:
            return None
        return self.usdt[max(eligible)]


class _FakeAccountRepo:
    def __init__(self) -> None:
        self.rows: dict[UUID, Account] = {}

    async def get_by_id(self, account_id: UUID) -> Account | None:
        return self.rows.get(account_id)

    async def list_active(self) -> list[Account]:
        active = [a for a in self.rows.values() if a.deleted_at is None]
        return sorted(active, key=lambda a: (a.name, a.id))

    async def insert_if_absent(self, account: Account) -> tuple[Account, bool]:
        if account.id in self.rows:
            return self.rows[account.id], False
        self.rows[account.id] = account
        return account, True

    async def update(self, account: Account) -> Account:
        self.rows[account.id] = account
        return account

    async def list_changed_between(
        self,
        since: datetime | None,
        until: datetime,
    ) -> list[Account]:
        items = [
            a
            for a in self.rows.values()
            if a.updated_at <= until and (since is None or a.updated_at > since)
        ]
        return sorted(items, key=lambda a: (a.updated_at, a.id))


class _FakeBalanceRepo:
    def __init__(self) -> None:
        self.rows: dict[UUID, AccountBalance] = {}

    async def get_by_id(self, balance_id: UUID) -> AccountBalance | None:
        return self.rows.get(balance_id)

    async def list_for_account(self, account_id: UUID) -> list[AccountBalance]:
        items = [b for b in self.rows.values() if b.account_id == account_id]
        return sorted(
            items,
            key=lambda b: (b.recorded_on, b.created_at),
            reverse=True,
        )

    async def list_latest_for_accounts(
        self,
        account_ids: Sequence[UUID],
    ) -> dict[UUID, AccountBalance]:
        wanted = set(account_ids)
        latest: dict[UUID, AccountBalance] = {}
        for balance in self.rows.values():
            if balance.account_id not in wanted:
                continue
            current = latest.get(balance.account_id)
            if current is None or (balance.recorded_on, balance.created_at) > (
                current.recorded_on,
                current.created_at,
            ):
                latest[balance.account_id] = balance
        return latest

    async def insert_if_absent(self, balance: AccountBalance) -> tuple[AccountBalance, bool]:
        if balance.id in self.rows:
            return self.rows[balance.id], False
        self.rows[balance.id] = balance
        return balance, True

    async def list_changed_between(
        self,
        since: datetime | None,
        until: datetime,
    ) -> list[AccountBalance]:
        items = [
            b
            for b in self.rows.values()
            if b.created_at <= until and (since is None or b.created_at > since)
        ]
        return sorted(items, key=lambda b: (b.created_at, b.id))


def _build_service(
    now: datetime | None = None,
    rates: _FakeRates | None = None,
) -> tuple[AccountsService, _FakeClock, _FakeAccountRepo, _FakeBalanceRepo, _FakeRates]:
    clock = _FakeClock(now or datetime(2026, 12, 29, 12, 0, tzinfo=UTC))
    account_repo = _FakeAccountRepo()
    balance_repo = _FakeBalanceRepo()
    rate_lookup = rates or _FakeRates()
    service = AccountsService(
        collaborators=AccountCollaborators(
            accounts=account_repo,
            balances=balance_repo,
            rates=rate_lookup,
            clock=clock,
        )
    )
    return service, clock, account_repo, balance_repo, rate_lookup


async def test_create_account_trims_name_and_lists_active() -> None:
    service, _, _, _, _ = _build_service()

    created = await service.create_account(
        name="  Banesco VES  ",
        kind=AccountKind.bank,
        currency=AccountCurrency.ves,
    )

    assert created.name == "Banesco VES"
    assert created.kind is AccountKind.bank
    assert created.currency is AccountCurrency.ves
    assert created.deleted_at is None
    active = await service.list_active_accounts_with_latest_balance()
    assert active == [(created, None)]


@pytest.mark.parametrize("bad_name", ["", "   ", "a" * 51])
async def test_create_account_rejects_invalid_name(bad_name: str) -> None:
    service, _, _, _, _ = _build_service()

    with pytest.raises(InvalidAccountName):
        await service.create_account(
            name=bad_name,
            kind=AccountKind.cash,
            currency=AccountCurrency.usd,
        )


async def test_rename_account_updates_name_only_and_skips_noop() -> None:
    t0 = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
    service, clock, _, _, _ = _build_service(now=t0)
    account = await service.create_account(
        name="Cash",
        kind=AccountKind.cash,
        currency=AccountCurrency.usd,
    )

    clock.current = t0 + timedelta(minutes=5)
    unchanged = await service.rename_account(account.id, name="  Cash  ")
    assert unchanged.updated_at == t0

    renamed = await service.rename_account(account.id, name="Wallet USD")
    assert renamed.name == "Wallet USD"
    assert renamed.kind is AccountKind.cash
    assert renamed.currency is AccountCurrency.usd
    assert renamed.updated_at == t0 + timedelta(minutes=5)


async def test_rename_missing_or_deleted_account_raises_not_found() -> None:
    service, _, _, _, _ = _build_service()
    with pytest.raises(AccountNotFound):
        await service.rename_account(uuid4(), name="Nope")

    account = await service.create_account(
        name="Binance",
        kind=AccountKind.binance,
        currency=AccountCurrency.usd,
    )
    await service.delete_account(account.id)
    with pytest.raises(AccountNotFound):
        await service.rename_account(account.id, name="Still Binance")


async def test_record_balance_rejects_wrong_currency_and_writes_nothing() -> None:
    service, _, _, balance_repo, _ = _build_service()
    account = await service.create_account(
        name="USD Cash",
        kind=AccountKind.cash,
        currency=AccountCurrency.usd,
    )

    with pytest.raises(AccountCurrencyMismatch):
        await service.record_balance(
            account.id,
            amount=Decimal("100.00"),
            currency=AccountCurrency.ves,
            recorded_on=date(2026, 12, 29),
        )

    assert balance_repo.rows == {}


async def test_record_balance_rejects_negative_amount_and_allows_zero() -> None:
    service, _, _, balance_repo, _ = _build_service()
    account = await service.create_account(
        name="USD Cash",
        kind=AccountKind.cash,
        currency=AccountCurrency.usd,
    )

    with pytest.raises(InvalidAccountBalanceAmount):
        await service.record_balance(
            account.id,
            amount=Decimal("-0.01"),
            currency=AccountCurrency.usd,
            recorded_on=date(2026, 12, 29),
        )
    assert balance_repo.rows == {}

    zero_balance = await service.record_balance(
        account.id,
        amount=Decimal("0"),
        currency=AccountCurrency.usd,
        recorded_on=date(2026, 12, 29),
    )
    assert zero_balance.amount == Decimal("0.00")


async def test_record_balance_snapshots_rates_and_never_recalculates_on_read() -> None:
    day1 = date(2026, 12, 20)
    day2 = date(2026, 12, 29)
    rates = _FakeRates(
        bcv={day1: RateSnapshot(Decimal("50.12345678"), day1)},
        usdt={day1: RateSnapshot(Decimal("55.87654321"), day1)},
    )
    service, _, _, _, _ = _build_service(rates=rates)
    account = await service.create_account(
        name="Bank VES",
        kind=AccountKind.bank,
        currency=AccountCurrency.ves,
    )

    saved = await service.record_balance(
        account.id,
        amount=Decimal("1000.00"),
        currency=AccountCurrency.ves,
        recorded_on=day1,
    )
    assert saved.bcv_rate_value == Decimal("50.12345678")
    assert saved.bcv_rate_date == day1
    assert saved.usdt_rate_value == Decimal("55.87654321")
    assert saved.usdt_rate_date == day1

    # Rates change later
    rates.bcv[day2] = RateSnapshot(Decimal("99.00000000"), day2)
    rates.usdt[day2] = RateSnapshot(Decimal("110.00000000"), day2)

    listed = await service.list_balances(account.id)
    assert len(listed) == 1
    assert listed[0].bcv_rate_value == Decimal("50.12345678")
    assert listed[0].bcv_rate_date == day1
    assert listed[0].usdt_rate_value == Decimal("55.87654321")
    assert listed[0].usdt_rate_date == day1


async def test_record_balance_allows_missing_rates() -> None:
    service, _, _, _, _ = _build_service()
    account = await service.create_account(
        name="Cash USD",
        kind=AccountKind.cash,
        currency=AccountCurrency.usd,
    )

    saved = await service.record_balance(
        account.id,
        amount=Decimal("25.50"),
        currency=AccountCurrency.usd,
        recorded_on=date(2026, 12, 29),
    )
    assert saved.bcv_rate_value is None
    assert saved.bcv_rate_date is None
    assert saved.usdt_rate_value is None
    assert saved.usdt_rate_date is None


async def test_latest_balance_ordered_by_recorded_on_then_created_at() -> None:
    t0 = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
    service, clock, _, _, _ = _build_service(now=t0)
    account = await service.create_account(
        name="Binance",
        kind=AccountKind.binance,
        currency=AccountCurrency.usd,
    )

    newer_date = await service.record_balance(
        account.id,
        amount=Decimal("300.00"),
        currency=AccountCurrency.usd,
        recorded_on=date(2026, 12, 28),
    )
    clock.current = t0 + timedelta(minutes=10)
    older_date = await service.record_balance(
        account.id,
        amount=Decimal("100.00"),
        currency=AccountCurrency.usd,
        recorded_on=date(2026, 12, 20),
    )

    active = await service.list_active_accounts_with_latest_balance()
    assert active[0][1] == newer_date
    listed = await service.list_balances(account.id)
    assert listed == [newer_date, older_date]


async def test_delete_account_is_soft_idempotent_and_preserves_balances() -> None:
    t0 = datetime(2026, 12, 29, 10, 0, tzinfo=UTC)
    service, clock, _, balance_repo, _ = _build_service(now=t0)
    account = await service.create_account(
        name="Cash",
        kind=AccountKind.cash,
        currency=AccountCurrency.usd,
    )
    balance = await service.record_balance(
        account.id,
        amount=Decimal("50.00"),
        currency=AccountCurrency.usd,
        recorded_on=date(2026, 12, 29),
    )

    clock.current = t0 + timedelta(minutes=1)
    deleted = await service.delete_account(account.id)
    assert deleted.deleted_at == t0 + timedelta(minutes=1)

    clock.current = t0 + timedelta(minutes=5)
    deleted_again = await service.delete_account(account.id)
    assert deleted_again.deleted_at == t0 + timedelta(minutes=1)
    assert deleted_again.updated_at == t0 + timedelta(minutes=1)

    assert await service.list_active_accounts_with_latest_balance() == []
    assert balance_repo.rows[balance.id] == balance
