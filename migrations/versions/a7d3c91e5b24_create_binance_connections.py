"""create binance_connections table

Revision ID: a7d3c91e5b24
Revises: 6541e5535353
Create Date: 2026-12-30 12:00:00.000000

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "a7d3c91e5b24"
down_revision: str | Sequence[str] | None = "6541e5535353"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "binance_connections",
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("api_key_encrypted", sa.Text(), nullable=False),
        sa.Column("api_secret_encrypted", sa.Text(), nullable=False),
        sa.Column(
            "account_id",
            sa.Uuid(as_uuid=True),
            sa.ForeignKey("accounts.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_synced_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
    )
    # At most one connection: every row maps to the same constant index key.
    op.create_index(
        "uq_binance_connections_single",
        "binance_connections",
        [sa.text("(true)")],
        unique=True,
    )


def downgrade() -> None:
    op.drop_index("uq_binance_connections_single", table_name="binance_connections")
    op.drop_table("binance_connections")
