"""add kind to goals

Bumping updated_at on backfilled rows is not reversed on downgrade.

Revision ID: 4f6219ffb698
Revises: 9c4f2a8b1d0e
Create Date: 2026-12-02 10:51:14.134233

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "4f6219ffb698"
down_revision: str | Sequence[str] | None = "9c4f2a8b1d0e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column("goals", sa.Column("kind", sa.String(length=16), nullable=True))
    op.execute("UPDATE goals SET kind = 'savings'")
    op.execute("UPDATE goals SET updated_at = now() WHERE kind = 'savings'")
    op.alter_column("goals", "kind", nullable=False)
    op.create_check_constraint("ck_goals_kind", "goals", "kind IN ('savings', 'investment')")


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_constraint("ck_goals_kind", "goals", type_="check")
    op.drop_column("goals", "kind")
