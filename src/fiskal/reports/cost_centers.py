"""Cost-center report builder.

The cost-center view shows income, expenses and balance for every cost center
over a chosen period, grouped by currency. Income and expenses are the same
counted movements as everywhere else: internal transfers, unclassified and
pending rows and cash-account expenses are excluded and reported, and refunds
net against their expense category. Savings and investment movements are not
part of income or expenses, so they are not part of this view either.

Cash view puts every movement on its operation date. Real-cost view spreads a
prorated movement across the months of its period and keeps only the parts that
overlap the chosen period; a movement without a period stays on its date in
both views.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass, replace
from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from fiskal.db.models import Category, CostCenter, Transaction
from fiskal.domain.enums import TransactionType
from fiskal.reports.helpers import (
    TransactionFilter,
    cash_account_ids,
    matching_transactions,
)
from fiskal.reports.proration import Month, proration_months, split_across_months
from fiskal.reports.views import ReportView
from fiskal.reports.yearly_summary import ExcludedMovements, exclusion_reason


@dataclass(frozen=True)
class CostCenterLine:
    """Income, expenses and balance for one cost center, in minor units."""

    cost_center_id: UUID | None
    income_minor: int
    expense_minor: int

    @property
    def balance_minor(self) -> int:
        """Income plus expenses (the signed net of counted movements)."""
        return self.income_minor + self.expense_minor


@dataclass(frozen=True)
class CostCenterTotals:
    """Income, expenses and balance for the selected cost centers."""

    income_minor: int
    expense_minor: int

    @property
    def balance_minor(self) -> int:
        """Income plus expenses (the signed net of counted movements)."""
        return self.income_minor + self.expense_minor


@dataclass(frozen=True)
class CostCenterSummary:
    """One currency's figures, in integer minor units.

    ``detail`` follows the cost center filter; ``lines`` is the overview of
    every cost center, whatever the cost center filter.
    """

    currency_code: str
    detail: CostCenterTotals
    lines: tuple[CostCenterLine, ...]


@dataclass(frozen=True)
class CostCenterReport:
    """A cost-center result, one summary per currency, plus exclusions."""

    summaries: tuple[CostCenterSummary, ...]
    excluded: ExcludedMovements


def _in_period(day: date, from_date: date | None, to_date: date | None) -> bool:
    return not (
        (from_date is not None and day < from_date)
        or (to_date is not None and day > to_date)
    )


def _month_overlaps(month: Month, from_date: date | None, to_date: date | None) -> bool:
    """Return whether ``month`` overlaps the inclusive date range."""
    last_day = calendar.monthrange(month.year, month.month)[1]
    month_start = date(month.year, month.month, 1)
    month_end = date(month.year, month.month, last_day)
    return not (
        (to_date is not None and month_start > to_date)
        or (from_date is not None and month_end < from_date)
    )


def _period_contribution(
    txn: Transaction,
    category: Category | None,
    from_date: date | None,
    to_date: date | None,
    view: ReportView,
) -> int:
    """Return the part of one movement that falls inside the period.

    A refund always nets in the month it arrives, so it is never prorated.
    """
    is_refund = txn.transaction_type == TransactionType.REFUND.value
    months = (
        None
        if view is ReportView.CASH or is_refund
        else proration_months(txn, category)
    )
    if months is None:
        return (
            txn.amount_minor
            if _in_period(txn.operation_date, from_date, to_date)
            else 0
        )
    parts = split_across_months(txn.amount_minor, len(months))
    return sum(
        part
        for month, part in zip(months, parts, strict=True)
        if _month_overlaps(month, from_date, to_date)
    )


def _cost_center_sort_key(cost_center: CostCenter | None) -> tuple[str, str]:
    if cost_center is None:
        return ("", "")
    return (
        cost_center.custom_name or cost_center.name_key or "",
        str(cost_center.id),
    )


def _listed_cost_centers(
    cost_centers: dict[UUID, CostCenter],
    income: dict[str, dict[UUID | None, int]],
    expense: dict[str, dict[UUID | None, int]],
) -> list[UUID | None]:
    """Return the cost-center ids the overview lists."""
    listed: list[UUID | None] = list(cost_centers.keys())
    has_uncosted = any(
        None in by_center for table in (income, expense) for by_center in table.values()
    )
    if has_uncosted:
        listed.append(None)
    return listed


def build_cost_center_report(
    session: Session,
    *,
    view: ReportView,
    from_date: date | None = None,
    to_date: date | None = None,
    filters: TransactionFilter | None = None,
) -> CostCenterReport:
    """Build the cost-center view over the period under ``view`` and ``filters``.

    ``filters`` carries the account, category and cost center catalog filters
    only. The detail totals and the exclusion counts follow every filter. The
    overview applies the same filters except the cost center selection, so it
    lists every cost center in the profile, plus a "no cost center" line when
    uncosted movements are present and not filtered away.
    """
    categories = {
        category.id: category
        for category in session.execute(select(Category)).scalars()
    }
    cost_centers = {
        cost_center.id: cost_center
        for cost_center in session.execute(select(CostCenter)).scalars()
    }
    filters = filters or TransactionFilter()
    movements = matching_transactions(session, replace(filters, cost_center_ids=()))
    selected_ids = (
        {txn.id for txn in matching_transactions(session, filters)}
        if filters.cost_center_ids
        else None
    )

    income: dict[str, dict[UUID | None, int]] = {}
    expense: dict[str, dict[UUID | None, int]] = {}
    detail_income: dict[str, int] = {}
    detail_expense: dict[str, int] = {}
    excluded = ExcludedMovements()
    cash_ids = cash_account_ids(session)

    for txn in movements:
        selected = selected_ids is None or txn.id in selected_ids
        reason = exclusion_reason(txn, cash_ids)
        if reason is not None:
            if selected and _in_period(txn.operation_date, from_date, to_date):
                excluded = excluded.count(reason)
            continue
        if txn.transaction_type == TransactionType.SAVINGS_INVESTMENT.value:
            continue

        amount = _period_contribution(
            txn, categories.get(txn.category_id), from_date, to_date, view
        )
        if amount == 0:
            continue

        is_expense = txn.transaction_type in (
            TransactionType.EXPENSE.value,
            TransactionType.REFUND.value,
        )
        table = expense if is_expense else income
        by_center = table.setdefault(txn.currency_code, {})
        by_center[txn.cost_center_id] = by_center.get(txn.cost_center_id, 0) + amount
        if selected:
            detail = detail_expense if is_expense else detail_income
            detail[txn.currency_code] = detail.get(txn.currency_code, 0) + amount

    listed_ids = _listed_cost_centers(cost_centers, income, expense)
    summaries = []
    for currency in sorted(set(income) | set(expense)):
        lines = [
            CostCenterLine(
                cost_center_id=cost_center_id,
                income_minor=income.get(currency, {}).get(cost_center_id, 0),
                expense_minor=expense.get(currency, {}).get(cost_center_id, 0),
            )
            for cost_center_id in listed_ids
        ]
        lines.sort(
            key=lambda line: _cost_center_sort_key(
                cost_centers.get(line.cost_center_id)
            )
        )
        summaries.append(
            CostCenterSummary(
                currency_code=currency,
                detail=CostCenterTotals(
                    income_minor=detail_income.get(currency, 0),
                    expense_minor=detail_expense.get(currency, 0),
                ),
                lines=tuple(lines),
            )
        )

    return CostCenterReport(summaries=tuple(summaries), excluded=excluded)
