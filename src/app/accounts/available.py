from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from app.accounts.domain import Account, AccountBalance, AccountCurrency
from app.accounts.errors import InvalidAccountBalanceAmount
from app.accounts.rules import (
    ZERO,
    quantize_money,
    validate_account_balance_currency,
)


@dataclass(frozen=True, slots=True)
class AccountAvailableBalance:
    """Latest balance snapshot for an active account with equivalents at given rates."""

    account: Account
    latest_balance: AccountBalance
    usd_amount: Decimal | None
    ves_amount: Decimal | None
    usd_usdt_amount: Decimal | None
    ves_usdt_amount: Decimal | None


@dataclass(frozen=True, slots=True)
class AvailableBalance:
    """Available balance summary across active accounts."""

    account_balances: tuple[AccountAvailableBalance, ...]
    accounts_without_balance: tuple[Account, ...]
    total_usd: Decimal | None
    total_ves: Decimal | None
    total_usd_usdt: Decimal | None
    total_ves_usdt: Decimal | None


def compute_available_balance(
    accounts: Sequence[Account],
    balances: Sequence[AccountBalance],
    *,
    bcv_rate: Decimal | None,
    usdt_rate: Decimal | None,
) -> AvailableBalance:
    """Compute available totals across active accounts at the given rates.

    The latest balance per active account is the one with the most recent
    ``recorded_on`` date, breaking ties by ``created_at``. Deleted accounts are
    excluded. Active accounts without a balance appear in
    ``accounts_without_balance`` and never contribute to totals. Missing or
    non-positive rates yield ``None`` for any equivalent that requires them.
    """
    active_accounts = {account.id: account for account in accounts if account.deleted_at is None}
    latest_by_account = _select_latest_balances(active_accounts, balances)

    valid_bcv = _positive_or_none(bcv_rate)
    valid_usdt = _positive_or_none(usdt_rate)

    account_balances: list[AccountAvailableBalance] = []
    accounts_without_balance: list[Account] = []
    raw_usd: Decimal | None = None
    raw_ves: Decimal | None = None

    for account in active_accounts.values():
        latest = latest_by_account.get(account.id)
        if latest is None:
            accounts_without_balance.append(account)
            continue

        if latest.currency is AccountCurrency.usd:
            raw_usd = latest.amount if raw_usd is None else raw_usd + latest.amount
        else:
            raw_ves = latest.amount if raw_ves is None else raw_ves + latest.amount

        account_balances.append(
            _to_account_available_balance(
                account=account,
                latest_balance=latest,
                bcv_rate=valid_bcv,
                usdt_rate=valid_usdt,
            )
        )

    return AvailableBalance(
        account_balances=tuple(account_balances),
        accounts_without_balance=tuple(accounts_without_balance),
        total_usd=_total_in_usd(raw_usd=raw_usd, raw_ves=raw_ves, rate=valid_bcv),
        total_ves=_total_in_ves(raw_usd=raw_usd, raw_ves=raw_ves, rate=valid_bcv),
        total_usd_usdt=_total_in_usd(raw_usd=raw_usd, raw_ves=raw_ves, rate=valid_usdt),
        total_ves_usdt=_total_in_ves(raw_usd=raw_usd, raw_ves=raw_ves, rate=valid_usdt),
    )


def _select_latest_balances(
    active_accounts: dict[UUID, Account],
    balances: Sequence[AccountBalance],
) -> dict[UUID, AccountBalance]:
    latest_by_account: dict[UUID, AccountBalance] = {}
    for balance in balances:
        account = active_accounts.get(balance.account_id)
        if account is None:
            continue
        validate_account_balance_currency(account=account, currency=balance.currency)
        if balance.amount < ZERO:
            raise InvalidAccountBalanceAmount("Account balance cannot be negative.")
        current = latest_by_account.get(account.id)
        if current is None or _is_more_recent(balance, current):
            latest_by_account[account.id] = balance
    return latest_by_account


def _is_more_recent(candidate: AccountBalance, current: AccountBalance) -> bool:
    return (candidate.recorded_on, candidate.created_at) > (current.recorded_on, current.created_at)


def _positive_or_none(rate: Decimal | None) -> Decimal | None:
    if rate is None or rate <= ZERO:
        return None
    return rate


def _to_account_available_balance(
    *,
    account: Account,
    latest_balance: AccountBalance,
    bcv_rate: Decimal | None,
    usdt_rate: Decimal | None,
) -> AccountAvailableBalance:
    amount = latest_balance.amount
    if latest_balance.currency is AccountCurrency.usd:
        return AccountAvailableBalance(
            account=account,
            latest_balance=latest_balance,
            usd_amount=quantize_money(amount),
            ves_amount=None if bcv_rate is None else quantize_money(amount * bcv_rate),
            usd_usdt_amount=quantize_money(amount),
            ves_usdt_amount=None if usdt_rate is None else quantize_money(amount * usdt_rate),
        )
    return AccountAvailableBalance(
        account=account,
        latest_balance=latest_balance,
        usd_amount=None if bcv_rate is None else quantize_money(amount / bcv_rate),
        ves_amount=quantize_money(amount),
        usd_usdt_amount=None if usdt_rate is None else quantize_money(amount / usdt_rate),
        ves_usdt_amount=quantize_money(amount),
    )


def _total_in_usd(
    *,
    raw_usd: Decimal | None,
    raw_ves: Decimal | None,
    rate: Decimal | None,
) -> Decimal | None:
    usd = ZERO if raw_usd is None else raw_usd
    if raw_ves is None:
        return quantize_money(usd)
    if rate is None:
        return None
    return quantize_money(usd + (raw_ves / rate))


def _total_in_ves(
    *,
    raw_usd: Decimal | None,
    raw_ves: Decimal | None,
    rate: Decimal | None,
) -> Decimal | None:
    ves = ZERO if raw_ves is None else raw_ves
    if raw_usd is None:
        return quantize_money(ves)
    if rate is None:
        return None
    return quantize_money((raw_usd * rate) + ves)
