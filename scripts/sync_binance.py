import asyncio
import logging
import sys

import httpx

from app.binance.cli import open_binance_service
from app.clock import Clock
from app.config import Settings, get_settings
from app.errors import BusinessRuleError
from app.rates.cli import run_cli


async def run(
    *,
    settings: Settings,
    http_client: httpx.AsyncClient | None = None,
    clock: Clock | None = None,
) -> int:
    """Record one balance snapshot from Binance; returns the process exit code."""
    async with open_binance_service(settings, http_client=http_client, clock=clock) as service:
        try:
            synced = await service.sync()
        except BusinessRuleError:
            # Already logged and stored in last_error without any secret.
            return 1
        except Exception as exc:
            # Never print the exception itself: only its type, so no secret can leak.
            print(f"Error: unexpected failure ({type(exc).__name__}).", file=sys.stderr)
            return 1
    print("Binance balance recorded." if synced else "No Binance connection; nothing to do.")
    return 0


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
    return run_cli(lambda: asyncio.run(run(settings=get_settings())))


if __name__ == "__main__":
    raise SystemExit(main())
