import httpx
from pydantic import SecretStr

from app.binance.client import BinanceClient
from app.binance.crypto import CredentialCipher
from app.binance.domain import BinanceGateway
from app.binance.errors import BinanceNotConfigured
from app.binance.service import GatewayFactory
from app.clock import Clock


def build_cipher(key: SecretStr | None) -> CredentialCipher | None:
    """Return the credential cipher, or None when the feature is not configured."""
    if key is None or not key.get_secret_value():
        return None
    try:
        return CredentialCipher(key.get_secret_value())
    except ValueError:
        raise BinanceNotConfigured(
            "The Binance encryption key is not a valid Fernet key."
        ) from None


def build_gateway_factory(http: httpx.AsyncClient, clock: Clock) -> GatewayFactory:
    """Return a factory creating a read-only Binance gateway for a key and secret."""

    def _factory(api_key: str, api_secret: str) -> BinanceGateway:
        return BinanceClient(http, api_key=api_key, api_secret=api_secret, clock=clock)

    return _factory
