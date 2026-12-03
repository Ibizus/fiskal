"""manual entries and recurring templates.

Revision ID: c4e7f2a1b9d8
Revises: f2b8d6a4c1e7
Create Date: 2026-12-03 00:00:00.000000

"""

from typing import Sequence, Union

from alembic import context, op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = "c4e7f2a1b9d8"
down_revision: Union[str, None] = "f2b8d6a4c1e7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    with op.batch_alter_table("accounts", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "is_cash",
                sa.Boolean(),
                server_default=sa.false(),
                nullable=False,
            )
        )

    op.create_table(
        "recurring_templates",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("description", sa.String(length=255), nullable=False),
        sa.Column("amount_minor", sa.Integer(), nullable=False),
        sa.Column("transaction_type", sa.String(length=20), nullable=False),
        sa.Column("category_id", sa.Uuid(), nullable=False),
        sa.Column("cost_center_id", sa.Uuid(), nullable=True),
        sa.Column("day_of_month", sa.Integer(), nullable=False),
        sa.Column("start_month", sa.Date(), nullable=False),
        sa.Column("end_month", sa.Date(), nullable=True),
        sa.Column(
            "is_active",
            sa.Boolean(),
            server_default=sa.true(),
            nullable=False,
        ),
        sa.CheckConstraint(
            "day_of_month >= 1 AND day_of_month <= 31",
            name="ck_recurring_templates_day_bounds",
        ),
        sa.CheckConstraint(
            "end_month IS NULL OR end_month >= start_month",
            name="ck_recurring_templates_month_range",
        ),
        sa.CheckConstraint(
            "transaction_type IN ('expense', 'income', 'savings_investment', 'refund')",
            name="ck_recurring_templates_type",
        ),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"]),
        sa.ForeignKeyConstraint(["category_id"], ["categories.id"]),
        sa.ForeignKeyConstraint(["cost_center_id"], ["cost_centers.id"]),
        sa.PrimaryKeyConstraint("id"),
    )

    op.create_table(
        "recurring_template_months",
        sa.Column("template_id", sa.Uuid(), nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        sa.ForeignKeyConstraint(["template_id"], ["recurring_templates.id"]),
        sa.PrimaryKeyConstraint("template_id", "month"),
    )

    with op.batch_alter_table("transactions", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column("recurring_template_id", sa.Uuid(), nullable=True)
        )
        batch_op.create_index(
            "ix_transactions_recurring_template_id",
            ["recurring_template_id"],
            unique=False,
        )
        batch_op.create_foreign_key(
            "fk_transactions_recurring_template_id_recurring_templates",
            "recurring_templates",
            ["recurring_template_id"],
            ["id"],
        )


def downgrade() -> None:
    # Never discard data silently: a cash account, a template or a generated
    # transaction is history, so each drop is refused while any of it exists.
    if not context.is_offline_mode():
        bind = op.get_bind()
        if bind.exec_driver_sql(
            "SELECT 1 FROM transactions WHERE recurring_template_id IS NOT NULL "
            "LIMIT 1"
        ).first():
            raise RuntimeError(
                "Downgrading would discard the template link from generated "
                "transactions; it must be done on a database with no generated "
                "transactions."
            )
        if bind.exec_driver_sql(
            "SELECT 1 FROM recurring_template_months LIMIT 1"
        ).first():
            raise RuntimeError(
                "Downgrading would discard the record of generated template "
                "months; it must be done on a database with no generated months."
            )
        if bind.exec_driver_sql(
            "SELECT 1 FROM recurring_templates LIMIT 1"
        ).first():
            raise RuntimeError(
                "Downgrading would discard recurring templates; it must be done "
                "on a database with no templates."
            )
        if bind.exec_driver_sql(
            "SELECT 1 FROM accounts WHERE is_cash = 1 LIMIT 1"
        ).first():
            raise RuntimeError(
                "Downgrading would discard the cash-account marker; it must be "
                "done on a database with no cash accounts."
            )

    with op.batch_alter_table("transactions", schema=None) as batch_op:
        batch_op.drop_constraint(
            "fk_transactions_recurring_template_id_recurring_templates",
            type_="foreignkey",
        )
        batch_op.drop_index("ix_transactions_recurring_template_id")
        batch_op.drop_column("recurring_template_id")
    op.drop_table("recurring_template_months")
    op.drop_table("recurring_templates")
    with op.batch_alter_table("accounts", schema=None) as batch_op:
        batch_op.drop_column("is_cash")
