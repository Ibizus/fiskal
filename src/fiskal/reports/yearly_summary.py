"""Yearly summary report builder.

The yearly summary is a matrix of categories by month for one chosen year.
Expense and income movements are kept apart; savings and investments appear in
a separate block. Internal transfers are not counted, refunds net against their
category, and unclassified or pending movements are excluded with a reported
count. Expense movements of cash accounts are excluded too (the bank cash
withdrawal is the expense), while cash-account income counts normally.

Cash view puts every movement on its operation date. Real-cost view spreads a
prorated movement evenly across the months of its proration period; a movement
without a period stays on its date in both views. Movements in more than one
currency are never added together: the builder returns one summary per
currency.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from fiskal.db.models import Category, Transaction
from fiskal.domain.enums import TransactionStatus, TransactionType
from fiskal.reports.helpers import (
    TransactionFilter,
    cash_account_ids,
    matching_transactions,
)
from fiskal.reports.proration import (
    Month,
    month_of,
    proration_months,
    split_across_months,
)
from fiskal.reports.views import ReportView

MONTHS_PER_YEAR = 12


@dataclass(frozen=True)
class ExcludedMovements:
    """Movements a report leaves out, with one reason each."""

    internal_transfer: int = 0
    unclassified: int = 0
    pending: int = 0
    cash_expense: int = 0

    @property
    def total(self) -> int:
        """The number of movements left out for any reason."""
        return (
            self.internal_transfer
            + self.unclassified
            + self.pending
            + self.cash_expense
        )

    def count(self, reason: str) -> ExcludedMovements:
        """Return a copy with ``reason`` incremented by one."""
        if reason == "internal_transfer":
            return replace(self, internal_transfer=self.internal_transfer + 1)
        if reason == "unclassified":
            return replace(self, unclassified=self.unclassified + 1)
        if reason == "cash_expense":
            return replace(self, cash_expense=self.cash_expense + 1)
        return replace(self, pending=self.pending + 1)


def exclusion_reason(
    txn: Transaction, cash_account_ids: frozenset[UUID] = frozenset()
) -> str | None:
    """Return why a movement is left out, or ``None`` when it is counted.

    Cash is counted once: the bank withdrawal is the expense, so expense and
    refund movements of a cash account (``cash_account_ids``) are left out.
    Cash-account income still counts, because it never passed through the bank.
    """
    if txn.transaction_type == TransactionType.INTERNAL_TRANSFER.value:
        return "internal_transfer"
    if txn.account_id in cash_account_ids and txn.transaction_type in (
        TransactionType.EXPENSE.value,
        TransactionType.REFUND.value,
    ):
        return "cash_expense"
    if txn.category_id is None:
        return "unclassified"
    if txn.status == TransactionStatus.PENDING.value:
        return "pending"
    return None


@dataclass(frozen=True)
class CategoryMonthLine:
    """One category's amounts across the twelve months of a year."""

    category_id: UUID
    months: tuple[int, ...]
    total_minor: int


@dataclass(frozen=True)
class YearlySummary:
    """The yearly matrix for one currency, in integer minor units."""

    year: int
    currency_code: str
    expense_lines: tuple[CategoryMonthLine, ...]
    income_lines: tuple[CategoryMonthLine, ...]
    savings_months: tuple[int, ...]
    savings_total_minor: int


@dataclass(frozen=True)
class YearlyReport:
    """A yearly summary result, one summary per currency, plus exclusions."""

    year: int
    summaries: tuple[YearlySummary, ...]
    excluded: ExcludedMovements


def available_years(session: Session) -> tuple[list[int], int]:
    """Return the selectable years and the default year.

    The default is the latest operation-date year, so the page opens on the
    newest year that has data; a year reached only through a proration spread
    or the current year without movements is never the default.
    The range spans from the earliest year any movement touches (including the
    months it is spread over in the real-cost view, whether from an explicit
    period or its category's default) through the latest such year or the
    current year, so a prorated period crossing into a later year stays
    selectable.
    """
    categories = {
        category.id: category
        for category in session.execute(select(Category)).scalars()
    }
    today = date.today()
    operation_years: set[int] = set()
    data_years: set[int] = set()
    for txn in session.execute(select(Transaction)).scalars():
        operation_years.add(txn.operation_date.year)
        data_years.add(txn.operation_date.year)
        if txn.transaction_type == TransactionType.REFUND.value:
            continue
        months = proration_months(txn, categories.get(txn.category_id))
        if months is not None:
            data_years.update((months[0].year, months[-1].year))
    if data_years:
        default = max(operation_years)
        low = min(*data_years, today.year)
        high = max(*data_years, today.year)
        return list(range(low, high + 1)), default
    return [today.year], today.year


def _empty_months() -> list[int]:
    return [0] * MONTHS_PER_YEAR


def _contributions(
    txn: Transaction, category: Category | None, year: int, view: ReportView
) -> tuple[tuple[Month, int], ...]:
    """Return ``(month, amount)`` pairs that fall inside ``year``.

    Cash view contributes whole to the operation month. Real-cost view splits a
    prorated movement and keeps only the parts whose month is in ``year``. A
    refund always nets in the month it arrives, whatever the view.
    """
    is_refund = txn.transaction_type == TransactionType.REFUND.value
    if view is ReportView.CASH or is_refund:
        if txn.operation_date.year == year:
            return ((month_of(txn.operation_date), txn.amount_minor),)
        return ()

    months = proration_months(txn, category)
    if months is None:
        if txn.operation_date.year == year:
            return ((month_of(txn.operation_date), txn.amount_minor),)
        return ()

    parts = split_across_months(txn.amount_minor, len(months))
    return tuple(
        (month, part)
        for month, part in zip(months, parts, strict=True)
        if month.year == year
    )


def _category_sort_key(category: Category | None) -> tuple[str, str]:
    if category is None:
        return ("", "")
    return (category.custom_name or category.name_key or "", str(category.id))


def _build_lines(
    by_category: dict[UUID, list[int]], categories: dict[UUID, Category]
) -> tuple[CategoryMonthLine, ...]:
    lines = [
        CategoryMonthLine(
            category_id=category_id,
            months=tuple(months),
            total_minor=sum(months),
        )
        for category_id, months in by_category.items()
    ]
    lines.sort(key=lambda line: _category_sort_key(categories.get(line.category_id)))
    return tuple(lines)


def build_yearly_report(
    session: Session,
    year: int,
    *,
    view: ReportView,
    filters: TransactionFilter | None = None,
) -> YearlyReport:
    """Build the yearly summary for ``year`` under ``view`` and ``filters``.

    ``filters`` carries the account, category and cost center catalog filters
    only; date and proration placement is this builder's job.
    """
    categories = {
        category.id: category
        for category in session.execute(select(Category)).scalars()
    }
    movements = matching_transactions(session, filters)
    year_start = date(year, 1, 1)
    year_end = date(year, 12, 31)

    expense: dict[str, dict[UUID, list[int]]] = {}
    income: dict[str, dict[UUID, list[int]]] = {}
    savings: dict[str, list[int]] = {}
    excluded = ExcludedMovements()
    cash_ids = cash_account_ids(session)

    for txn in movements:
        reason = exclusion_reason(txn, cash_ids)
        if reason is not None:
            if year_start <= txn.operation_date <= year_end:
                excluded = excluded.count(reason)
            continue

        category = categories.get(txn.category_id)
        contributions = _contributions(txn, category, year, view)
        if not contributions:
            continue

        currency = txn.currency_code
        if txn.transaction_type in (
            TransactionType.EXPENSE.value,
            TransactionType.REFUND.value,
        ):
            months = expense.setdefault(currency, {}).setdefault(
                txn.category_id, _empty_months()
            )
        elif txn.transaction_type == TransactionType.INCOME.value:
            months = income.setdefault(currency, {}).setdefault(
                txn.category_id, _empty_months()
            )
        else:
            months = savings.setdefault(currency, _empty_months())
        for month, amount in contributions:
            months[month.month - 1] += amount

    summaries = []
    for currency in sorted(set(expense) | set(income) | set(savings)):
        savings_months = tuple(savings.get(currency, _empty_months()))
        summaries.append(
            YearlySummary(
                year=year,
                currency_code=currency,
                expense_lines=_build_lines(expense.get(currency, {}), categories),
                income_lines=_build_lines(income.get(currency, {}), categories),
                savings_months=savings_months,
                savings_total_minor=sum(savings_months),
            )
        )
    return YearlyReport(year=year, summaries=tuple(summaries), excluded=excluded)
