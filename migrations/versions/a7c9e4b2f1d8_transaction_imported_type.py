"""transaction imported type.

Revision ID: a7c9e4b2f1d8
Revises: d7a3f9b1c5e2
Create Date: 2026-12-29 00:00:00.000000

"""

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "a7c9e4b2f1d8"
down_revision: Union[str, None] = "d7a3f9b1c5e2"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("transactions", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("imported_type", sa.String(length=20), nullable=True)
        )
        batch_op.create_check_constraint(
            batch_op.f("ck_transactions_imported_type"),
            "imported_type IN "
            "('expense', 'income', 'savings_investment', 'internal_transfer', "
            "'refund')",
        )


def downgrade() -> None:
    # Refuse to discard the bank-provided movement kind: it cannot be
    # reconstructed once the column is gone.
    if not context.is_offline_mode():
        bind = op.get_bind()
        if bind.exec_driver_sql(
            "SELECT 1 FROM transactions WHERE imported_type IS NOT NULL LIMIT 1"
        ).first():
            raise RuntimeError(
                "Downgrading would discard the bank-provided movement kind "
                "(imported_type); it must be done on a database with no "
                "imported kinds."
            )

    with op.batch_alter_table("transactions", schema=None) as batch_op:
        batch_op.drop_constraint(
            batch_op.f("ck_transactions_imported_type"), type_="check"
        )
        batch_op.drop_column("imported_type")
