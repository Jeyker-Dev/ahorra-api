from cryptography.fernet import Fernet, InvalidToken

from app.binance.errors import CredentialDecryptionError


class CredentialCipher:
    """Fernet encryption for the Binance key and secret.

    Plaintext only exists inside this module and the signing code that receives
    the decrypted values; nothing here is ever logged.
    """

    def __init__(self, key: str) -> None:
        self._fernet = Fernet(key.encode())

    def encrypt(self, plaintext: str) -> str:
        """Encrypt a credential into a URL-safe token."""
        return self._fernet.encrypt(plaintext.encode()).decode()

    def decrypt(self, token: str) -> str:
        """Decrypt a stored token, raising CredentialDecryptionError when it cannot be read."""
        try:
            return self._fernet.decrypt(token.encode()).decode()
        except (InvalidToken, ValueError):
            raise CredentialDecryptionError(
                "Stored Binance credentials cannot be decrypted with the configured key."
            ) from None
