from datetime import date, datetime
from decimal import Decimal
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Numeric,
    String,
    Uuid,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db import Base

_MAX_ACCOUNT_NAME_LENGTH = 50


class AccountModel(Base):
    """SQLAlchemy model for the accounts table."""

    __tablename__ = "accounts"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    name: Mapped[str] = mapped_column(String(_MAX_ACCOUNT_NAME_LENGTH))
    kind: Mapped[str] = mapped_column(String(16))
    currency: Mapped[str] = mapped_column(String(16))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index("ix_accounts_updated_at", "updated_at"),
        CheckConstraint(
            "char_length(btrim(name)) BETWEEN 1 AND 50",
            name="ck_accounts_name",
        ),
        CheckConstraint("kind IN ('cash', 'bank', 'binance')", name="ck_accounts_kind"),
        CheckConstraint("currency IN ('usd', 'ves')", name="ck_accounts_currency"),
    )


class AccountBalanceModel(Base):
    """SQLAlchemy model for the account_balances snapshot table."""

    __tablename__ = "account_balances"

    id: Mapped[UUID] = mapped_column(Uuid(as_uuid=True), primary_key=True)
    account_id: Mapped[UUID] = mapped_column(
        Uuid(as_uuid=True),
        ForeignKey("accounts.id", ondelete="RESTRICT"),
    )
    amount: Mapped[Decimal] = mapped_column(Numeric(18, 2))
    currency: Mapped[str] = mapped_column(String(16))
    recorded_on: Mapped[date] = mapped_column(Date)
    bcv_rate_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    bcv_rate_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    usdt_rate_value: Mapped[Decimal | None] = mapped_column(Numeric(18, 8), nullable=True)
    usdt_rate_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    __table_args__ = (
        Index(
            "ix_account_balances_account_id_recorded_on_created_at",
            "account_id",
            "recorded_on",
            "created_at",
        ),
        Index("ix_account_balances_created_at", "created_at"),
        CheckConstraint(
            "amount >= 0",
            name="ck_account_balances_amount_non_negative",
        ),
        CheckConstraint("currency IN ('usd', 'ves')", name="ck_account_balances_currency"),
        CheckConstraint(
            "bcv_rate_value IS NULL OR bcv_rate_value > 0",
            name="ck_account_balances_bcv_rate_value_positive",
        ),
        CheckConstraint(
            "usdt_rate_value IS NULL OR usdt_rate_value > 0",
            name="ck_account_balances_usdt_rate_value_positive",
        ),
        CheckConstraint(
            "(bcv_rate_value IS NULL) = (bcv_rate_date IS NULL)",
            name="ck_account_balances_bcv_rate_pair",
        ),
        CheckConstraint(
            "(usdt_rate_value IS NULL) = (usdt_rate_date IS NULL)",
            name="ck_account_balances_usdt_rate_pair",
        ),
    )
