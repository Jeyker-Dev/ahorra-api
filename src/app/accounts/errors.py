from app.errors import BusinessRuleError


class InvalidAccountName(BusinessRuleError):  # noqa: N818
    """Raised when an account name is blank or outside the 1..50 character limit."""


class InvalidAccountBalanceAmount(BusinessRuleError):  # noqa: N818
    """Raised when an account balance amount is negative."""


class AccountCurrencyMismatch(BusinessRuleError):  # noqa: N818
    """Raised when a recorded balance currency does not match its account currency."""


class AccountNotFound(BusinessRuleError):  # noqa: N818
    """Raised when an account does not exist or has been deleted."""
