"""double charge dismissals.

Revision ID: b2e6d4f8a1c3
Revises: a1d5c9e3b7f2
Create Date: 2026-12-10 00:00:00.000000

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "b2e6d4f8a1c3"
down_revision: Union[str, None] = "a1d5c9e3b7f2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "double_charge_dismissals",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("counterparty_key", sa.String(length=255), nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("amount_minor", sa.Integer(), nullable=False),
        sa.Column("dismissed_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"]),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "account_id",
            "counterparty_key",
            "month",
            "amount_minor",
            name="uq_double_charge_dismissals_key",
        ),
    )


def downgrade() -> None:
    op.drop_table("double_charge_dismissals")
