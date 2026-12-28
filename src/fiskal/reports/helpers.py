"""Reusable report queries and filters.

All reports are built directly over the persisted transaction table; none
stores its own totals.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import Select, case, func, select
from sqlalchemy.orm import Session

from fiskal.db.models import Account, Category, Transaction
from fiskal.domain.enums import TransactionType

_INCOME_EXPENSE_TYPES = (
    TransactionType.EXPENSE.value,
    TransactionType.INCOME.value,
    TransactionType.REFUND.value,
)

_EXPENSE_TYPES = (
    TransactionType.EXPENSE.value,
    TransactionType.REFUND.value,
)

DATE_SHORTCUTS = ("this_month", "last_month", "this_year", "last_year")


def cash_account_ids(session: Session) -> frozenset[UUID]:
    """Return the ids of cash accounts (``is_cash``)."""
    return frozenset(
        session.execute(select(Account.id).where(Account.is_cash.is_(True))).scalars()
    )


def income_expense_transactions() -> Select[tuple[Transaction]]:
    """Return a query for transactions that count in income/expense totals.

    Internal transfers and savings/investment movements are excluded because
    they are neutral or reported in separate blocks.
    """
    return select(Transaction).where(
        Transaction.transaction_type.in_(_INCOME_EXPENSE_TYPES)
    )


def income_expense_total_minor(session: Session) -> int:
    """Return the signed net total of all counted transactions.

    Paired internal transfers are excluded by type; their other side is never
    counted either because it is also an ``internal_transfer``.
    """
    rows = session.execute(
        select(Transaction.amount_minor).where(
            Transaction.transaction_type.in_(_INCOME_EXPENSE_TYPES)
        )
    ).all()
    return sum(row[0] for row in rows)


@dataclass(frozen=True)
class TransactionFilter:
    """Optional filters for listing transactions.

    Account, category and cost center filters accept several values at once;
    values inside one filter combine as OR while different filters combine as
    AND. Empty means no restriction. Unclassified movements match only while
    the category and cost center filters are empty.
    """

    account_ids: tuple[UUID, ...] = ()
    transaction_type: str | None = None
    status: str | None = None
    validated_by_rule: bool | None = None
    query: str | None = None
    category_ids: tuple[UUID, ...] = ()
    cost_center_ids: tuple[UUID, ...] = ()
    nature: str | None = None  # "fixed" or "variable", from the category
    income_source: str | None = None  # work, benefit, rental or other
    operation_date_from: date | None = None
    operation_date_to: date | None = None


def _apply_classification_filters(
    statement: Select[tuple[Transaction]], filters: TransactionFilter
) -> Select[tuple[Transaction]]:
    """Add the category, cost center and category-derived filters."""
    if filters.category_ids:
        statement = statement.where(Transaction.category_id.in_(filters.category_ids))
    if filters.cost_center_ids:
        statement = statement.where(
            Transaction.cost_center_id.in_(filters.cost_center_ids)
        )
    if filters.category_ids or filters.cost_center_ids:
        # Unclassified movements match only while both catalog filters are
        # empty, even when a default cost center was filled in for them.
        statement = statement.where(Transaction.category_id.is_not(None))
    if filters.nature is not None:
        statement = statement.where(
            Transaction.category_id.in_(
                select(Category.id).where(Category.nature == filters.nature)
            )
        )
    if filters.income_source is not None:
        statement = statement.where(
            Transaction.category_id.in_(
                select(Category.id).where(
                    Category.income_source == filters.income_source
                )
            )
        )
    return statement


def _apply_filters(
    statement: Select[tuple[Transaction]], filters: TransactionFilter
) -> Select[tuple[Transaction]]:
    """Add every non-empty filter of ``filters`` to ``statement``."""
    if filters.account_ids:
        statement = statement.where(Transaction.account_id.in_(filters.account_ids))
    if filters.transaction_type is not None:
        statement = statement.where(
            Transaction.transaction_type == filters.transaction_type
        )
    if filters.status is not None:
        statement = statement.where(Transaction.status == filters.status)
    if filters.validated_by_rule is not None:
        statement = statement.where(
            Transaction.validated_by_rule.is_(filters.validated_by_rule)
        )
    statement = _apply_classification_filters(statement, filters)
    if filters.operation_date_from is not None:
        statement = statement.where(
            Transaction.operation_date >= filters.operation_date_from
        )
    if filters.operation_date_to is not None:
        statement = statement.where(
            Transaction.operation_date <= filters.operation_date_to
        )
    if filters.query:
        needle = f"%{filters.query.strip().lower()}%"
        statement = statement.where(
            Transaction.normalized_description.ilike(needle)
            | Transaction.counterparty.ilike(needle)
        )
    return statement


def list_transactions(
    session: Session,
    filters: TransactionFilter | None = None,
    *,
    limit: int = 500,
) -> list[Transaction]:
    """Return transactions matching ``filters``, newest first.

    ``query`` is a case-insensitive substring match over the normalized
    description and the counterparty. ``nature`` and ``income_source`` keep only
    movements whose category matches; unclassified movements never match them.
    """
    filters = filters or TransactionFilter()
    statement = _apply_filters(select(Transaction), filters)
    statement = statement.order_by(
        Transaction.operation_date.desc(),
        Transaction.id.desc(),
    ).limit(limit)
    return list(session.execute(statement).scalars())


def matching_transactions(
    session: Session, filters: TransactionFilter | None = None
) -> list[Transaction]:
    """Return every transaction matching ``filters``, without a display limit.

    Report builders use this instead of :func:`list_transactions` because a
    report must see the whole filtered set, ordered oldest first, and applies
    its own date and proration logic afterwards.
    """
    filters = filters or TransactionFilter()
    statement = _apply_filters(select(Transaction), filters)
    statement = statement.order_by(
        Transaction.operation_date,
        Transaction.id,
    )
    return list(session.execute(statement).scalars())


@dataclass(frozen=True)
class TransactionTotals:
    """Aggregate figures for a filtered set of transactions."""

    count: int
    income_minor: int
    expense_minor: int
    refund_minor: int
    refund_count: int

    @property
    def balance_minor(self) -> int:
        """Income plus expenses (the signed net of counted movements)."""
        return self.income_minor + self.expense_minor

    @property
    def has_refunds(self) -> bool:
        """Whether the filtered set contains any refund movement."""
        return self.refund_count > 0


def transaction_totals(
    session: Session, filters: TransactionFilter | None = None
) -> TransactionTotals:
    """Return totals for every transaction matching ``filters``.

    Unlike :func:`list_transactions`, this query is not capped at a display
    limit, so ``count`` covers the whole filtered set. Income is the sum of
    ``income`` movements; expenses are the sum of ``expense`` movements net of
    ``refund`` movements; balance is income plus expenses. ``refund_minor`` is
    the separate sum of ``refund`` movements and ``refund_count`` tells whether
    the filtered set contains any.
    """
    filters = filters or TransactionFilter()
    statement = _apply_filters(select(Transaction), filters)
    income = func.coalesce(
        func.sum(
            case(
                (
                    Transaction.transaction_type == TransactionType.INCOME.value,
                    Transaction.amount_minor,
                ),
                else_=0,
            )
        ),
        0,
    )
    expense = func.coalesce(
        func.sum(
            case(
                (
                    Transaction.transaction_type.in_(_EXPENSE_TYPES),
                    Transaction.amount_minor,
                ),
                else_=0,
            )
        ),
        0,
    )
    refund = func.coalesce(
        func.sum(
            case(
                (
                    Transaction.transaction_type == TransactionType.REFUND.value,
                    Transaction.amount_minor,
                ),
                else_=0,
            )
        ),
        0,
    )
    refund_count = func.coalesce(
        func.sum(
            case(
                (
                    Transaction.transaction_type == TransactionType.REFUND.value,
                    1,
                ),
                else_=0,
            )
        ),
        0,
    )
    row = session.execute(
        statement.with_only_columns(func.count(), income, expense, refund, refund_count)
    ).one()
    return TransactionTotals(
        count=int(row[0]),
        income_minor=int(row[1]),
        expense_minor=int(row[2]),
        refund_minor=int(row[3]),
        refund_count=int(row[4]),
    )


def _month_end(year: int, month: int) -> date:
    return date(year, month, calendar.monthrange(year, month)[1])


def date_range_shortcut(name: str, today: date) -> tuple[date, date]:
    """Return the inclusive operation-date range for a named shortcut.

    ``today`` is the reference day for the relative shortcuts; tests pass a
    fixed date so month and year boundaries are deterministic.
    """
    if name == "this_month":
        return date(today.year, today.month, 1), _month_end(today.year, today.month)
    if name == "last_month":
        if today.month == 1:
            year, month = today.year - 1, 12
        else:
            year, month = today.year, today.month - 1
        return date(year, month, 1), _month_end(year, month)
    if name == "this_year":
        return date(today.year, 1, 1), date(today.year, 12, 31)
    if name == "last_year":
        return date(today.year - 1, 1, 1), date(today.year - 1, 12, 31)
    raise ValueError(f"Unknown date shortcut: {name}")
