"""closed months and the close, reopen and manual-change event log.

Revision ID: a9c3e5b7d201
Revises: 93316a18c876
Create Date: 2026-12-08 00:00:00.000000

"""

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "a9c3e5b7d201"
down_revision: Union[str, None] = "93316a18c876"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "closed_months",
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("closed_at", sa.DateTime(), nullable=False),
        sa.PrimaryKeyConstraint("month"),
    )
    op.create_table(
        "month_close_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("action", sa.String(length=10), nullable=False),
        sa.Column("months", sa.Text(), nullable=True),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
        sa.CheckConstraint(
            "action IN ('closed', 'reopened', 'manual')",
            name="ck_month_close_events_action",
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    with op.batch_alter_table("month_close_events", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_month_close_events_month"), ["month"], unique=False
        )


def downgrade() -> None:
    # Refuse to discard the owner's closed months and the month-close audit log.
    if not context.is_offline_mode():
        bind = op.get_bind()
        for table in ("closed_months", "month_close_events"):
            if bind.exec_driver_sql(f"SELECT 1 FROM {table} LIMIT 1").first():
                raise RuntimeError(
                    "Downgrading would discard closed months or the month "
                    "close history; reopen the months and clear the history first."
                )

    with op.batch_alter_table("month_close_events", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_month_close_events_month"))
    op.drop_table("month_close_events")
    op.drop_table("closed_months")
