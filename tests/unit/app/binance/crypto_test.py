import pytest
from cryptography.fernet import Fernet

from app.binance.crypto import CredentialCipher
from app.binance.errors import CredentialDecryptionError


def test_encrypt_then_decrypt_returns_the_original_values() -> None:
    cipher = CredentialCipher(Fernet.generate_key().decode())

    token = cipher.encrypt("my-api-secret")

    assert token != "my-api-secret"
    assert "my-api-secret" not in token
    assert cipher.decrypt(token) == "my-api-secret"


def test_decrypt_with_a_wrong_key_raises_the_named_error() -> None:
    token = CredentialCipher(Fernet.generate_key().decode()).encrypt("my-api-secret")
    other = CredentialCipher(Fernet.generate_key().decode())

    with pytest.raises(CredentialDecryptionError) as exc_info:
        other.decrypt(token)

    assert "my-api-secret" not in str(exc_info.value)


def test_decrypt_garbage_raises_the_named_error() -> None:
    cipher = CredentialCipher(Fernet.generate_key().decode())

    with pytest.raises(CredentialDecryptionError):
        cipher.decrypt("not-a-fernet-token")
