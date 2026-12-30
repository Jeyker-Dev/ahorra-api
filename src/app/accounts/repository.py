from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.accounts.domain import Account, AccountBalance, AccountCurrency, AccountKind
from app.accounts.errors import AccountNotFound
from app.accounts.models import AccountBalanceModel, AccountModel


def _account_to_domain(model: AccountModel) -> Account:
    return Account(
        id=model.id,
        name=model.name,
        kind=AccountKind(model.kind),
        currency=AccountCurrency(model.currency),
        deleted_at=model.deleted_at,
        created_at=model.created_at,
        updated_at=model.updated_at,
    )


def _balance_to_domain(model: AccountBalanceModel) -> AccountBalance:
    return AccountBalance(
        id=model.id,
        account_id=model.account_id,
        amount=model.amount,
        currency=AccountCurrency(model.currency),
        recorded_on=model.recorded_on,
        bcv_rate_value=model.bcv_rate_value,
        bcv_rate_date=model.bcv_rate_date,
        usdt_rate_value=model.usdt_rate_value,
        usdt_rate_date=model.usdt_rate_date,
        created_at=model.created_at,
    )


class SqlAlchemyAccountRepository:
    """SQLAlchemy implementation of account persistence."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, account_id: UUID) -> Account | None:
        stmt = select(AccountModel).where(AccountModel.id == account_id)
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return _account_to_domain(model) if model is not None else None

    async def list_active(self) -> list[Account]:
        stmt = (
            select(AccountModel)
            .where(AccountModel.deleted_at.is_(None))
            .order_by(AccountModel.name.asc(), AccountModel.id.asc())
        )
        result = await self._session.execute(stmt)
        return [_account_to_domain(model) for model in result.scalars().all()]

    async def insert_if_absent(self, account: Account) -> tuple[Account, bool]:
        stmt = (
            pg_insert(AccountModel)
            .values(
                id=account.id,
                name=account.name,
                kind=account.kind.value,
                currency=account.currency.value,
                deleted_at=account.deleted_at,
                created_at=account.created_at,
                updated_at=account.updated_at,
            )
            .on_conflict_do_nothing(index_elements=[AccountModel.id])
            .returning(AccountModel.id)
        )
        result = await self._session.execute(stmt)
        inserted_id = result.scalar_one_or_none()
        await self._session.commit()
        if inserted_id is not None:
            return account, True

        existing = await self.get_by_id(account.id)
        assert existing is not None
        return existing, False

    async def update(self, account: Account) -> Account:
        model = await self._session.get(AccountModel, account.id)
        if model is None:
            raise AccountNotFound(f"Account {account.id} was not found.")
        model.name = account.name
        model.deleted_at = account.deleted_at
        model.updated_at = account.updated_at
        await self._session.commit()
        return _account_to_domain(model)

    async def list_changed_between(
        self,
        since: datetime | None,
        until: datetime,
    ) -> list[Account]:
        stmt = select(AccountModel).where(AccountModel.updated_at <= until)
        if since is not None:
            stmt = stmt.where(AccountModel.updated_at > since)
        stmt = stmt.order_by(AccountModel.updated_at.asc(), AccountModel.id.asc())
        result = await self._session.execute(stmt)
        return [_account_to_domain(model) for model in result.scalars().all()]


class SqlAlchemyAccountBalanceRepository:
    """SQLAlchemy implementation of account balance snapshot persistence."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def get_by_id(self, balance_id: UUID) -> AccountBalance | None:
        stmt = select(AccountBalanceModel).where(AccountBalanceModel.id == balance_id)
        result = await self._session.execute(stmt)
        model = result.scalar_one_or_none()
        return _balance_to_domain(model) if model is not None else None

    async def list_for_account(self, account_id: UUID) -> list[AccountBalance]:
        stmt = (
            select(AccountBalanceModel)
            .where(AccountBalanceModel.account_id == account_id)
            .order_by(
                AccountBalanceModel.recorded_on.desc(),
                AccountBalanceModel.created_at.desc(),
                AccountBalanceModel.id.asc(),
            )
        )
        result = await self._session.execute(stmt)
        return [_balance_to_domain(model) for model in result.scalars().all()]

    async def list_latest_for_accounts(
        self,
        account_ids: Sequence[UUID],
    ) -> dict[UUID, AccountBalance]:
        if not account_ids:
            return {}
        stmt = (
            select(AccountBalanceModel)
            .where(AccountBalanceModel.account_id.in_(account_ids))
            .ext(distinct_on(AccountBalanceModel.account_id))
            .order_by(
                AccountBalanceModel.account_id.asc(),
                AccountBalanceModel.recorded_on.desc(),
                AccountBalanceModel.created_at.desc(),
                AccountBalanceModel.id.asc(),
            )
        )
        result = await self._session.execute(stmt)
        return {model.account_id: _balance_to_domain(model) for model in result.scalars().all()}

    async def insert_if_absent(self, balance: AccountBalance) -> tuple[AccountBalance, bool]:
        stmt = (
            pg_insert(AccountBalanceModel)
            .values(
                id=balance.id,
                account_id=balance.account_id,
                amount=balance.amount,
                currency=balance.currency.value,
                recorded_on=balance.recorded_on,
                bcv_rate_value=balance.bcv_rate_value,
                bcv_rate_date=balance.bcv_rate_date,
                usdt_rate_value=balance.usdt_rate_value,
                usdt_rate_date=balance.usdt_rate_date,
                created_at=balance.created_at,
            )
            .on_conflict_do_nothing(index_elements=[AccountBalanceModel.id])
            .returning(AccountBalanceModel.id)
        )
        result = await self._session.execute(stmt)
        inserted_id = result.scalar_one_or_none()
        await self._session.commit()
        if inserted_id is not None:
            return balance, True

        existing = await self.get_by_id(balance.id)
        assert existing is not None
        return existing, False

    async def list_changed_between(
        self,
        since: datetime | None,
        until: datetime,
    ) -> list[AccountBalance]:
        stmt = select(AccountBalanceModel).where(AccountBalanceModel.created_at <= until)
        if since is not None:
            stmt = stmt.where(AccountBalanceModel.created_at > since)
        stmt = stmt.order_by(AccountBalanceModel.created_at.asc(), AccountBalanceModel.id.asc())
        result = await self._session.execute(stmt)
        return [_balance_to_domain(model) for model in result.scalars().all()]
