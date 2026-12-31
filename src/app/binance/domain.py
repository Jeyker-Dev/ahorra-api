from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Protocol
from uuid import UUID


@dataclass(frozen=True, slots=True)
class ApiRestrictions:
    """Permissions of a Binance API key, as reported by the restrictions endpoint."""

    ip_restrict: bool
    enable_reading: bool
    enable_withdrawals: bool
    enable_internal_transfer: bool
    permits_universal_transfer: bool
    enable_spot_and_margin_trading: bool
    enable_margin: bool
    enable_futures: bool
    enable_vanilla_options: bool
    enable_fix_api_trade: bool
    enable_portfolio_margin_trading: bool

    def violations(self) -> list[str]:
        """List the reasons this key is not acceptable; empty when it is read-only."""
        problems: list[str] = []
        if not self.enable_reading:
            problems.append("reading is not enabled")
        if not self.ip_restrict:
            problems.append("it is not restricted to trusted IP addresses")
        granted = {
            "withdrawals": self.enable_withdrawals,
            "internal transfers": self.enable_internal_transfer,
            "universal transfers": self.permits_universal_transfer,
            "spot and margin trading": self.enable_spot_and_margin_trading,
            "margin": self.enable_margin,
            "futures": self.enable_futures,
            "options": self.enable_vanilla_options,
            "FIX trading": self.enable_fix_api_trade,
            "portfolio margin trading": self.enable_portfolio_margin_trading,
        }
        problems.extend(f"{name} are enabled" for name, enabled in granted.items() if enabled)
        return problems


class BinanceGateway(Protocol):
    """Port for the two read-only Binance calls this application is allowed to make."""

    async def get_account_balances(self) -> Decimal: ...

    async def get_api_restrictions(self) -> ApiRestrictions: ...


@dataclass(frozen=True, slots=True)
class BinanceConnection:
    """The single stored Binance connection; credentials stay encrypted."""

    id: UUID
    api_key_encrypted: str
    api_secret_encrypted: str
    account_id: UUID
    created_at: datetime
    updated_at: datetime
    last_synced_at: datetime | None
    last_error: str | None
