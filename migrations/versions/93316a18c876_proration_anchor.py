"""per-category proration anchor.

Revision ID: 93316a18c876
Revises: c4e7f2a1b9d8
Create Date: 2026-12-04 00:00:00.000000

"""

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "93316a18c876"
down_revision: Union[str, None] = "c4e7f2a1b9d8"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    # Every existing category keeps the current behaviour: its default
    # proration period starts in the payment month. The new anchor column is
    # NOT NULL with that value as the server default, so existing rows change
    # nothing and new rows must always carry an anchor.
    with op.batch_alter_table("categories", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "proration_anchor",
                sa.String(length=20),
                server_default="payment_month",
                nullable=False,
            )
        )
        batch_op.create_check_constraint(
            "ck_categories_proration_anchor",
            "proration_anchor IN ('payment_month', 'calendar_year')",
        )


def downgrade() -> None:
    # Refuse to silently discard the owner's choice of a calendar-year anchor:
    # those categories must be switched back to the payment month first.
    if not context.is_offline_mode():
        bind = op.get_bind()
        if bind.exec_driver_sql(
            "SELECT 1 FROM categories "
            "WHERE proration_anchor = 'calendar_year' LIMIT 1"
        ).first():
            raise RuntimeError(
                "Downgrading would discard the calendar-year proration anchor "
                "from one or more categories; set them back to payment-month "
                "first."
            )

    with op.batch_alter_table("categories", schema=None) as batch_op:
        batch_op.drop_constraint(
            "ck_categories_proration_anchor", type_="check"
        )
        batch_op.drop_column("proration_anchor")
