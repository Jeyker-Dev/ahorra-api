import ast
from dataclasses import FrozenInstanceError
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from uuid import UUID, uuid4

import pytest

import app.accounts.available as available_module
import app.accounts.domain as domain_module
import app.accounts.errors as errors_module
import app.accounts.rules as rules_module
from app.accounts.available import compute_available_balance
from app.accounts.domain import Account, AccountBalance, AccountCurrency, AccountKind
from app.accounts.errors import (
    AccountCurrencyMismatch,
    InvalidAccountBalanceAmount,
    InvalidAccountName,
)
from app.accounts.rules import (
    normalize_account_balance_amount,
    normalize_account_name,
    validate_account_balance_currency,
)

NOW = datetime(2026, 12, 29, 12, 0, tzinfo=UTC)
FORBIDDEN_IMPORTS = ("sqlalchemy", "fastapi", "pydantic", "httpx")


def _make_account(
    *,
    account_id: UUID | None = None,
    name: str = "Cash USD",
    kind: AccountKind = AccountKind.cash,
    currency: AccountCurrency = AccountCurrency.usd,
    deleted_at: datetime | None = None,
) -> Account:
    return Account(
        id=account_id or uuid4(),
        name=name,
        kind=kind,
        currency=currency,
        deleted_at=deleted_at,
        created_at=NOW,
        updated_at=NOW,
    )


def _make_balance(
    *,
    account_id: UUID,
    amount: Decimal = Decimal("100.00"),
    currency: AccountCurrency = AccountCurrency.usd,
    recorded_on: date = date(2026, 12, 29),
    created_at: datetime = NOW,
) -> AccountBalance:
    return AccountBalance(
        id=uuid4(),
        account_id=account_id,
        amount=amount,
        currency=currency,
        recorded_on=recorded_on,
        bcv_rate_value=Decimal("50.00"),
        bcv_rate_date=date(2026, 12, 29),
        usdt_rate_value=Decimal("60.00"),
        usdt_rate_date=date(2026, 12, 29),
        created_at=created_at,
    )


def _imported_roots(module_file: Path) -> set[str]:
    tree = ast.parse(module_file.read_text(encoding="utf-8"))
    roots: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            roots.add(node.module.split(".")[0])
    return roots


def test_accounts_modules_do_not_import_framework_libraries() -> None:
    for module in (domain_module, errors_module, rules_module, available_module):
        assert module.__file__ is not None
        imported = _imported_roots(Path(module.__file__))
        for forbidden in FORBIDDEN_IMPORTS:
            assert forbidden not in imported, f"{module.__name__} imports {forbidden}"


def test_entities_are_frozen_and_enums_have_expected_values() -> None:
    assert [kind.value for kind in AccountKind] == ["cash", "bank", "binance"]
    assert [currency.value for currency in AccountCurrency] == ["usd", "ves"]

    account = _make_account()
    balance = _make_balance(account_id=account.id)

    with pytest.raises(FrozenInstanceError):
        account.name = "Other"  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        balance.amount = Decimal("1.00")  # type: ignore[misc]


def test_latest_balance_wins_by_recorded_on_even_if_older_was_created_later() -> None:
    account = _make_account(currency=AccountCurrency.usd)
    newer_record_created_earlier = _make_balance(
        account_id=account.id,
        amount=Decimal("250.00"),
        currency=AccountCurrency.usd,
        recorded_on=date(2026, 12, 29),
        created_at=datetime(2026, 12, 29, 8, 0, tzinfo=UTC),
    )
    older_record_created_later = _make_balance(
        account_id=account.id,
        amount=Decimal("99.00"),
        currency=AccountCurrency.usd,
        recorded_on=date(2026, 12, 28),
        created_at=datetime(2026, 12, 29, 20, 0, tzinfo=UTC),
    )

    result = compute_available_balance(
        [account],
        [newer_record_created_earlier, older_record_created_later],
        bcv_rate=Decimal("50.00"),
        usdt_rate=Decimal("60.00"),
    )

    assert len(result.account_balances) == 1
    assert result.account_balances[0].latest_balance == newer_record_created_earlier
    assert result.total_usd == Decimal("250.00")


def test_same_recorded_on_breaks_ties_by_created_at() -> None:
    account = _make_account(currency=AccountCurrency.usd)
    earlier = _make_balance(
        account_id=account.id,
        amount=Decimal("100.00"),
        recorded_on=date(2026, 12, 29),
        created_at=datetime(2026, 12, 29, 9, 0, tzinfo=UTC),
    )
    later = _make_balance(
        account_id=account.id,
        amount=Decimal("150.00"),
        recorded_on=date(2026, 12, 29),
        created_at=datetime(2026, 12, 29, 10, 0, tzinfo=UTC),
    )

    result = compute_available_balance(
        [account],
        [earlier, later],
        bcv_rate=Decimal("50.00"),
        usdt_rate=Decimal("60.00"),
    )

    assert result.account_balances[0].latest_balance == later
    assert result.total_usd == Decimal("150.00")


def test_changing_current_rates_does_not_mutate_stored_rates_on_balance() -> None:
    account = _make_account(currency=AccountCurrency.ves)
    balance = AccountBalance(
        id=uuid4(),
        account_id=account.id,
        amount=Decimal("1000.00"),
        currency=AccountCurrency.ves,
        recorded_on=date(2026, 12, 29),
        bcv_rate_value=Decimal("40.00"),
        bcv_rate_date=date(2026, 12, 1),
        usdt_rate_value=Decimal("45.00"),
        usdt_rate_date=date(2026, 12, 1),
        created_at=NOW,
    )

    first = compute_available_balance(
        [account],
        [balance],
        bcv_rate=Decimal("50.00"),
        usdt_rate=Decimal("60.00"),
    )
    second = compute_available_balance(
        [account],
        [balance],
        bcv_rate=Decimal("100.00"),
        usdt_rate=Decimal("125.00"),
    )

    assert first.total_usd == Decimal("20.00")
    assert second.total_usd == Decimal("10.00")
    assert balance.bcv_rate_value == Decimal("40.00")
    assert balance.bcv_rate_date == date(2026, 12, 1)
    assert balance.usdt_rate_value == Decimal("45.00")
    assert balance.usdt_rate_date == date(2026, 12, 1)


def test_currency_mismatch_is_rejected() -> None:
    usd_account = _make_account(currency=AccountCurrency.usd)

    with pytest.raises(AccountCurrencyMismatch):
        validate_account_balance_currency(account=usd_account, currency=AccountCurrency.ves)

    wrong_balance = _make_balance(
        account_id=usd_account.id,
        amount=Decimal("10.00"),
        currency=AccountCurrency.ves,
    )
    with pytest.raises(AccountCurrencyMismatch):
        compute_available_balance(
            [usd_account],
            [wrong_balance],
            bcv_rate=Decimal("50.00"),
            usdt_rate=Decimal("60.00"),
        )


@pytest.mark.parametrize("bad_amount", [Decimal("-0.01"), Decimal("-0.001"), Decimal("-100")])
def test_negative_balance_amount_is_rejected(bad_amount: Decimal) -> None:
    with pytest.raises(InvalidAccountBalanceAmount):
        normalize_account_balance_amount(bad_amount)

    account = _make_account(currency=AccountCurrency.usd)
    bad_balance = _make_balance(account_id=account.id, amount=bad_amount)
    with pytest.raises(InvalidAccountBalanceAmount):
        compute_available_balance(
            [account],
            [bad_balance],
            bcv_rate=Decimal("50.00"),
            usdt_rate=Decimal("60.00"),
        )


def test_zero_balance_amount_is_accepted() -> None:
    assert normalize_account_balance_amount(Decimal("0")) == Decimal("0.00")

    account = _make_account(currency=AccountCurrency.usd)
    zero_balance = _make_balance(account_id=account.id, amount=Decimal("0"))
    result = compute_available_balance(
        [account],
        [zero_balance],
        bcv_rate=Decimal("50.00"),
        usdt_rate=Decimal("60.00"),
    )

    assert len(result.account_balances) == 1
    assert result.accounts_without_balance == ()
    assert result.total_usd == Decimal("0.00")
    assert result.total_ves == Decimal("0.00")


def test_deleted_account_is_excluded_from_totals_and_missing_list() -> None:
    active = _make_account(name="Active", currency=AccountCurrency.usd)
    deleted = _make_account(
        name="Closed",
        currency=AccountCurrency.usd,
        deleted_at=NOW,
    )
    active_balance = _make_balance(account_id=active.id, amount=Decimal("50.00"))
    deleted_balance = _make_balance(
        account_id=deleted.id,
        amount=Decimal("999.00"),
        currency=AccountCurrency.ves,  # Ignored because account is deleted
    )

    result = compute_available_balance(
        [active, deleted],
        [active_balance, deleted_balance],
        bcv_rate=Decimal("50.00"),
        usdt_rate=Decimal("60.00"),
    )

    assert [item.account for item in result.account_balances] == [active]
    assert result.accounts_without_balance == ()
    assert result.total_usd == Decimal("50.00")
    assert result.total_ves == Decimal("2500.00")


def test_active_account_without_balance_is_listed_and_adds_zero() -> None:
    funded = _make_account(name="Bank", kind=AccountKind.bank, currency=AccountCurrency.usd)
    empty = _make_account(name="Binance", kind=AccountKind.binance, currency=AccountCurrency.usd)
    funded_balance = _make_balance(account_id=funded.id, amount=Decimal("80.00"))

    result = compute_available_balance(
        [funded, empty],
        [funded_balance],
        bcv_rate=Decimal("50.00"),
        usdt_rate=Decimal("60.00"),
    )

    assert [item.account for item in result.account_balances] == [funded]
    assert result.accounts_without_balance == (empty,)
    assert result.total_usd == Decimal("80.00")
    assert result.total_ves == Decimal("4000.00")

    only_empty = compute_available_balance(
        [empty],
        [],
        bcv_rate=Decimal("50.00"),
        usdt_rate=Decimal("60.00"),
    )
    assert only_empty.account_balances == ()
    assert only_empty.accounts_without_balance == (empty,)
    assert only_empty.total_usd == Decimal("0.00")
    assert only_empty.total_ves == Decimal("0.00")


def test_usd_and_ves_conversion_at_passed_rates() -> None:
    usd_account = _make_account(name="USD Cash", currency=AccountCurrency.usd)
    ves_account = _make_account(
        name="VES Bank", kind=AccountKind.bank, currency=AccountCurrency.ves
    )
    usd_balance = _make_balance(
        account_id=usd_account.id,
        amount=Decimal("10.00"),
        currency=AccountCurrency.usd,
    )
    ves_balance = _make_balance(
        account_id=ves_account.id,
        amount=Decimal("1000.00"),
        currency=AccountCurrency.ves,
    )

    result = compute_available_balance(
        [usd_account, ves_account],
        [usd_balance, ves_balance],
        bcv_rate=Decimal("50.00"),
        usdt_rate=Decimal("80.00"),
    )

    usd_entry, ves_entry = result.account_balances
    assert usd_entry.usd_amount == Decimal("10.00")
    assert usd_entry.ves_amount == Decimal("500.00")
    assert usd_entry.usd_usdt_amount == Decimal("10.00")
    assert usd_entry.ves_usdt_amount == Decimal("800.00")

    assert ves_entry.usd_amount == Decimal("20.00")
    assert ves_entry.ves_amount == Decimal("1000.00")
    assert ves_entry.usd_usdt_amount == Decimal("12.50")
    assert ves_entry.ves_usdt_amount == Decimal("1000.00")

    assert result.total_usd == Decimal("30.00")
    assert result.total_ves == Decimal("1500.00")
    assert result.total_usd_usdt == Decimal("22.50")
    assert result.total_ves_usdt == Decimal("1800.00")


@pytest.mark.parametrize("bad_rate", [None, Decimal("0"), Decimal("-10.00")])
def test_missing_or_non_positive_rate_gives_null_equivalents(bad_rate: Decimal | None) -> None:
    usd_account = _make_account(name="USD", currency=AccountCurrency.usd)
    ves_account = _make_account(name="VES", currency=AccountCurrency.ves)
    usd_balance = _make_balance(
        account_id=usd_account.id,
        amount=Decimal("10.00"),
        currency=AccountCurrency.usd,
    )
    ves_balance = _make_balance(
        account_id=ves_account.id,
        amount=Decimal("500.00"),
        currency=AccountCurrency.ves,
    )

    result = compute_available_balance(
        [usd_account, ves_account],
        [usd_balance, ves_balance],
        bcv_rate=bad_rate,
        usdt_rate=bad_rate,
    )

    usd_entry, ves_entry = result.account_balances
    assert usd_entry.usd_amount == Decimal("10.00")
    assert usd_entry.ves_amount is None
    assert usd_entry.usd_usdt_amount == Decimal("10.00")
    assert usd_entry.ves_usdt_amount is None

    assert ves_entry.usd_amount is None
    assert ves_entry.ves_amount == Decimal("500.00")
    assert ves_entry.usd_usdt_amount is None
    assert ves_entry.ves_usdt_amount == Decimal("500.00")

    assert result.total_usd is None
    assert result.total_ves is None
    assert result.total_usd_usdt is None
    assert result.total_ves_usdt is None


def test_zero_ves_balance_with_missing_rate_still_yields_null_usd_total() -> None:
    ves_account = _make_account(name="VES", currency=AccountCurrency.ves)
    ves_balance = _make_balance(
        account_id=ves_account.id,
        amount=Decimal("0.00"),
        currency=AccountCurrency.ves,
    )

    result = compute_available_balance(
        [ves_account],
        [ves_balance],
        bcv_rate=None,
        usdt_rate=None,
    )

    assert result.total_usd is None
    assert result.total_usd_usdt is None
    assert result.total_ves == Decimal("0.00")
    assert result.total_ves_usdt == Decimal("0.00")


def test_account_name_validation_trims_and_enforces_bounds() -> None:
    assert normalize_account_name("  A  ") == "A"
    assert normalize_account_name("x" * 50) == "x" * 50

    for invalid in ("", "   ", "\t\n", "x" * 51):
        with pytest.raises(InvalidAccountName):
            normalize_account_name(invalid)


def test_half_cent_rounding_uses_round_half_even() -> None:
    # Even digit stays even; odd digit rounds up to even.
    assert normalize_account_balance_amount(Decimal("1.005")) == Decimal("1.00")
    assert normalize_account_balance_amount(Decimal("1.015")) == Decimal("1.02")

    ves_account = _make_account(name="VES", currency=AccountCurrency.ves)
    even_balance = _make_balance(
        account_id=ves_account.id,
        amount=Decimal("100.50"),
        currency=AccountCurrency.ves,
    )
    odd_balance = _make_balance(
        account_id=ves_account.id,
        amount=Decimal("101.50"),
        currency=AccountCurrency.ves,
    )

    even_result = compute_available_balance(
        [ves_account],
        [even_balance],
        bcv_rate=Decimal("100"),
        usdt_rate=Decimal("100"),
    )
    odd_result = compute_available_balance(
        [ves_account],
        [odd_balance],
        bcv_rate=Decimal("100"),
        usdt_rate=Decimal("100"),
    )

    # 100.50 / 100 = 1.005 -> 1.00; 101.50 / 100 = 1.015 -> 1.02
    assert even_result.total_usd == Decimal("1.00")
    assert odd_result.total_usd == Decimal("1.02")
