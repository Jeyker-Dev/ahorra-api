"""create accounts and account_balances tables with sync triggers

Revision ID: 6541e5535353
Revises: bfc53e7bab89
Create Date: 2026-12-29 22:15:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "6541e5535353"
down_revision: str | Sequence[str] | None = "bfc53e7bab89"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_OLD_VALID_ENTITIES_SQL = (
    "entity IN ("
    "'income_rules', 'income_occurrences', 'expense_categories', 'expenses', "
    "'products', 'product_prices', 'shopping_lists', 'shopping_list_items', "
    "'goals', 'goal_contributions'"
    ")"
)

_NEW_VALID_ENTITIES_SQL = (
    "entity IN ("
    "'income_rules', 'income_occurrences', 'expense_categories', 'expenses', "
    "'products', 'product_prices', 'shopping_lists', 'shopping_list_items', "
    "'goals', 'goal_contributions', 'accounts', 'account_balances'"
    ")"
)

_TOMBSTONE_TRIGGERS: tuple[tuple[str, str], ...] = (
    ("tr_accounts_sync_tombstone", "accounts"),
    ("tr_account_balances_sync_tombstone", "account_balances"),
)


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("name", sa.String(length=50), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("currency", sa.String(length=16), nullable=False),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("char_length(btrim(name)) BETWEEN 1 AND 50", name="ck_accounts_name"),
        sa.CheckConstraint("kind IN ('cash', 'bank', 'binance')", name="ck_accounts_kind"),
        sa.CheckConstraint("currency IN ('usd', 'ves')", name="ck_accounts_currency"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_accounts_updated_at", "accounts", ["updated_at"], unique=False)

    op.create_table(
        "account_balances",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=18, scale=2), nullable=False),
        sa.Column("currency", sa.String(length=16), nullable=False),
        sa.Column("recorded_on", sa.Date(), nullable=False),
        sa.Column("bcv_rate_value", sa.Numeric(precision=18, scale=8), nullable=True),
        sa.Column("bcv_rate_date", sa.Date(), nullable=True),
        sa.Column("usdt_rate_value", sa.Numeric(precision=18, scale=8), nullable=True),
        sa.Column("usdt_rate_date", sa.Date(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("amount >= 0", name="ck_account_balances_amount_non_negative"),
        sa.CheckConstraint("currency IN ('usd', 'ves')", name="ck_account_balances_currency"),
        sa.CheckConstraint(
            "bcv_rate_value IS NULL OR bcv_rate_value > 0",
            name="ck_account_balances_bcv_rate_value_positive",
        ),
        sa.CheckConstraint(
            "usdt_rate_value IS NULL OR usdt_rate_value > 0",
            name="ck_account_balances_usdt_rate_value_positive",
        ),
        sa.CheckConstraint(
            "(bcv_rate_value IS NULL) = (bcv_rate_date IS NULL)",
            name="ck_account_balances_bcv_rate_pair",
        ),
        sa.CheckConstraint(
            "(usdt_rate_value IS NULL) = (usdt_rate_date IS NULL)",
            name="ck_account_balances_usdt_rate_pair",
        ),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_account_balances_account_id_recorded_on_created_at",
        "account_balances",
        ["account_id", "recorded_on", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_account_balances_created_at",
        "account_balances",
        ["created_at"],
        unique=False,
    )

    op.drop_constraint("ck_sync_tombstones_entity", "sync_tombstones", type_="check")
    op.create_check_constraint(
        "ck_sync_tombstones_entity",
        "sync_tombstones",
        _NEW_VALID_ENTITIES_SQL,
    )

    for trigger_name, table_name in _TOMBSTONE_TRIGGERS:
        op.execute(
            f"CREATE TRIGGER {trigger_name} "
            f"AFTER DELETE ON {table_name} "
            "FOR EACH ROW EXECUTE FUNCTION record_sync_tombstone();"
        )


def downgrade() -> None:
    """Downgrade schema."""
    for trigger_name, table_name in reversed(_TOMBSTONE_TRIGGERS):
        op.execute(f"DROP TRIGGER IF EXISTS {trigger_name} ON {table_name};")

    op.drop_index("ix_account_balances_created_at", table_name="account_balances")
    op.drop_index(
        "ix_account_balances_account_id_recorded_on_created_at",
        table_name="account_balances",
    )
    op.drop_table("account_balances")

    op.drop_index("ix_accounts_updated_at", table_name="accounts")
    op.drop_table("accounts")

    op.execute("DELETE FROM sync_tombstones WHERE entity IN ('accounts', 'account_balances')")
    op.drop_constraint("ck_sync_tombstones_entity", "sync_tombstones", type_="check")
    op.create_check_constraint(
        "ck_sync_tombstones_entity",
        "sync_tombstones",
        _OLD_VALID_ENTITIES_SQL,
    )
