"""recurring charge decisions.

Revision ID: a1d5c9e3b7f2
Revises: a9c3e5b7d201
Create Date: 2026-12-10 00:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "a1d5c9e3b7f2"
down_revision: Union[str, None] = "a9c3e5b7d201"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "recurring_charge_decisions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("counterparty_key", sa.String(length=255), nullable=False),
        sa.Column("currency_code", sa.String(length=3), nullable=False),
        sa.Column("decision", sa.String(length=10), nullable=False),
        sa.Column("decided_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "decision IN ('confirmed', 'dismissed')",
            name="ck_recurring_charge_decisions_decision",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "counterparty_key",
            "currency_code",
            name="uq_recurring_charge_decisions_key",
        ),
    )


def downgrade() -> None:
    op.drop_table("recurring_charge_decisions")
