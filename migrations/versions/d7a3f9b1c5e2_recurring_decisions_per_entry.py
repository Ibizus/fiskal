"""recurring charge decisions per entry.

Revision ID: d7a3f9b1c5e2
Revises: b2e6d4f8a1c3
Create Date: 2026-12-11 00:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "d7a3f9b1c5e2"
down_revision: Union[str, None] = "b2e6d4f8a1c3"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def _create(key_column: str) -> None:
    op.create_table(
        "recurring_charge_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column(key_column, sa.String(length=255), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("decision", sa.String(length=10), nullable=False),
        sa.Column("decided_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "decision IN ('confirmed', 'dismissed')",
            name="ck_recurring_charge_decisions_decision",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            key_column,
            "currency_code",
            name="uq_recurring_charge_decisions_key",
        ),
    )


def upgrade() -> None:
    # Decisions stored per counterparty cannot be mapped to entries; the
    # captain approved discarding them.
    op.drop_table("recurring_charge_decisions")
    _create("entry_key")


def downgrade() -> None:
    op.drop_table("recurring_charge_decisions")
    _create("counterparty_key")
