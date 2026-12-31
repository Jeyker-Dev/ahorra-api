from app.errors import BusinessRuleError


class BinanceNotConfigured(BusinessRuleError):  # noqa: N818
    """Raised when the Binance integration has no valid encryption key configured."""


class CredentialDecryptionError(BusinessRuleError):
    """Raised when stored Binance credentials cannot be decrypted with the configured key."""


class BinanceRequestFailed(BusinessRuleError):  # noqa: N818
    """Raised when a Binance request fails; the message never carries the signed URL."""


class BinanceKeyNotAllowed(BusinessRuleError):  # noqa: N818
    """Raised when an API key is not read-only, IP-restricted and free of trading rights."""
