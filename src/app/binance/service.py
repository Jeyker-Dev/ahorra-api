import logging
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import date, datetime
from decimal import Decimal
from typing import Protocol
from uuid import UUID, uuid4

from app.accounts.domain import Account, AccountBalance, AccountCurrency, AccountKind
from app.accounts.errors import AccountNotFound
from app.binance.crypto import CredentialCipher
from app.binance.domain import BinanceConnection, BinanceGateway
from app.binance.errors import (
    BinanceKeyNotAllowed,
    BinanceNotConfigured,
    BinanceRequestFailed,
    CredentialDecryptionError,
)
from app.clock import Clock, caracas_date

logger = logging.getLogger(__name__)

BINANCE_ACCOUNT_NAME = "Binance"
MAX_ERROR_LENGTH = 500

GatewayFactory = Callable[[str, str], BinanceGateway]


class BinanceConnectionRepository(Protocol):
    """Persistence port for the single Binance connection."""

    async def get(self) -> BinanceConnection | None: ...

    async def save(self, connection: BinanceConnection) -> BinanceConnection: ...

    async def delete(self) -> None: ...

    async def mark_synced(self, at: datetime) -> None: ...

    async def mark_failed(self, at: datetime, message: str) -> None: ...


class BinanceAccounts(Protocol):
    """The slice of AccountsService this feature uses."""

    async def create_account(
        self,
        *,
        name: str,
        kind: AccountKind,
        currency: AccountCurrency,
        account_id: UUID | None = None,
    ) -> Account: ...

    async def list_active_accounts_with_latest_balance(
        self,
    ) -> list[tuple[Account, AccountBalance | None]]: ...

    async def record_balance(
        self,
        account_id: UUID,
        *,
        amount: Decimal,
        currency: AccountCurrency,
        recorded_on: date,
        balance_id: UUID | None = None,
    ) -> AccountBalance: ...


@dataclass(frozen=True, slots=True)
class BinanceCollaborators:
    """Grouped collaborators injected into BinanceService."""

    connections: BinanceConnectionRepository
    accounts: BinanceAccounts
    gateways: GatewayFactory
    clock: Clock
    cipher: CredentialCipher | None


@dataclass(frozen=True, slots=True)
class ConnectionStatus:
    """What the API may reveal about the connection: never the credentials."""

    connected: bool
    last_synced_at: datetime | None
    last_error: str | None


class BinanceService:
    """Connects a read-only Binance key and snapshots its USDT balance."""

    def __init__(self, collaborators: BinanceCollaborators) -> None:
        self._connections = collaborators.connections
        self._accounts = collaborators.accounts
        self._gateways = collaborators.gateways
        self._clock = collaborators.clock
        self._cipher = collaborators.cipher

    async def connect(self, *, api_key: str, api_secret: str) -> UUID:
        """Verify the key is read-only, store it encrypted, and return the account id."""
        cipher = self._require_cipher()
        restrictions = await self._gateways(api_key, api_secret).get_api_restrictions()
        problems = restrictions.violations()
        if problems:
            raise BinanceKeyNotAllowed(
                "The Binance API key must be read-only and restricted to trusted IPs: "
                + "; ".join(problems)
                + "."
            )

        existing = await self._connections.get()
        account_id = await self._resolve_account_id(existing)
        now = self._clock.now()
        key_token = cipher.encrypt(api_key)
        secret_token = cipher.encrypt(api_secret)
        if existing is None:
            connection = BinanceConnection(
                id=uuid4(),
                api_key_encrypted=key_token,
                api_secret_encrypted=secret_token,
                account_id=account_id,
                created_at=now,
                updated_at=now,
                last_synced_at=None,
                last_error=None,
            )
        else:
            connection = replace(
                existing,
                api_key_encrypted=key_token,
                api_secret_encrypted=secret_token,
                account_id=account_id,
                updated_at=now,
                last_error=None,
            )
        saved = await self._connections.save(connection)
        return saved.account_id

    async def disconnect(self) -> None:
        """Remove the stored credentials; the account and its balances are kept."""
        await self._connections.delete()

    async def status(self) -> ConnectionStatus:
        """Report whether a connection exists and how its last sync went."""
        connection = await self._connections.get()
        if connection is None:
            return ConnectionStatus(connected=False, last_synced_at=None, last_error=None)
        return ConnectionStatus(
            connected=True,
            last_synced_at=connection.last_synced_at,
            last_error=connection.last_error,
        )

    async def sync(self) -> bool:
        """Record one USD balance from Binance; False when there is no connection.

        Failures are stored in last_error and re-raised so the CLI exits non-zero.
        """
        connection = await self._connections.get()
        if connection is None:
            return False
        try:
            amount = await self._fetch_usdt_balance(connection)
            now = self._clock.now()
            await self._accounts.record_balance(
                connection.account_id,
                amount=amount,
                currency=AccountCurrency.usd,
                recorded_on=caracas_date(now),
            )
        except (
            BinanceRequestFailed,
            BinanceNotConfigured,
            CredentialDecryptionError,
            AccountNotFound,
        ) as exc:
            await self._record_failure(str(exc))
            raise
        except Exception as exc:
            await self._record_failure(f"Unexpected error ({type(exc).__name__}).")
            raise
        await self._connections.mark_synced(now)
        return True

    async def _fetch_usdt_balance(self, connection: BinanceConnection) -> Decimal:
        cipher = self._require_cipher()
        gateway = self._gateways(
            cipher.decrypt(connection.api_key_encrypted),
            cipher.decrypt(connection.api_secret_encrypted),
        )
        return await gateway.get_account_balances()

    async def _record_failure(self, message: str) -> None:
        logger.error("Binance sync failed: %s", message)
        await self._connections.mark_failed(self._clock.now(), message[:MAX_ERROR_LENGTH])

    def _require_cipher(self) -> CredentialCipher:
        if self._cipher is None:
            raise BinanceNotConfigured("The Binance integration is not configured.")
        return self._cipher

    async def _resolve_account_id(self, existing: BinanceConnection | None) -> UUID:
        items = await self._accounts.list_active_accounts_with_latest_balance()
        active = [account for account, _ in items]
        if existing is not None and any(a.id == existing.account_id for a in active):
            return existing.account_id
        for account in active:
            if account.kind == AccountKind.binance and account.currency == AccountCurrency.usd:
                return account.id
        created = await self._accounts.create_account(
            name=BINANCE_ACCOUNT_NAME,
            kind=AccountKind.binance,
            currency=AccountCurrency.usd,
        )
        return created.id
