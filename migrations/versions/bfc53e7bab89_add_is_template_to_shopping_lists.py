"""add is_template to shopping_lists

Revision ID: bfc53e7bab89
Revises: 4f6219ffb698
Create Date: 2026-12-21 14:37:49.590766

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "bfc53e7bab89"
down_revision: str | Sequence[str] | None = "4f6219ffb698"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column(
        "shopping_lists",
        sa.Column(
            "is_template",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_column("shopping_lists", "is_template")
