from decimal import ROUND_HALF_EVEN, Decimal

from app.accounts.domain import Account, AccountCurrency
from app.accounts.errors import (
    AccountCurrencyMismatch,
    InvalidAccountBalanceAmount,
    InvalidAccountName,
)

ACCOUNT_NAME_MIN_LENGTH = 1
ACCOUNT_NAME_MAX_LENGTH = 50
MONEY_QUANTUM = Decimal("0.01")
ZERO = Decimal("0")


def quantize_money(value: Decimal) -> Decimal:
    """Round a Decimal monetary value to two decimal places using round-half-even."""
    return value.quantize(MONEY_QUANTUM, rounding=ROUND_HALF_EVEN)


def normalize_account_name(raw_name: str) -> str:
    """Trim raw_name and validate its length is within 1..50 characters."""
    trimmed = raw_name.strip()
    if len(trimmed) < ACCOUNT_NAME_MIN_LENGTH or len(trimmed) > ACCOUNT_NAME_MAX_LENGTH:
        raise InvalidAccountName(
            f"Account name must be between {ACCOUNT_NAME_MIN_LENGTH} "
            f"and {ACCOUNT_NAME_MAX_LENGTH} characters."
        )
    return trimmed


def normalize_account_balance_amount(amount: Decimal) -> Decimal:
    """Validate that amount is not negative and round half-even to two decimals."""
    if amount < ZERO:
        raise InvalidAccountBalanceAmount("Account balance cannot be negative.")
    return quantize_money(amount)


def validate_account_balance_currency(
    *,
    account: Account,
    currency: AccountCurrency,
) -> None:
    """Validate that currency matches account.currency."""
    if currency != account.currency:
        raise AccountCurrencyMismatch("Account balance currency must match the account currency.")
