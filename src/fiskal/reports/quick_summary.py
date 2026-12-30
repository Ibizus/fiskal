"""Quick-summary builders for the Home page charts.

The Home page shows two charts over a selectable period (year to date or last
month): a pie of expenses net of refunds, broken down by category or cost
center, and a balance chart of income minus expenses per month. Both reuse the
yearly summary and cost-center report builders, so the figures always agree
with the Reports tables; no totals are computed twice.

A refund nets against its expense category, exactly as the yearly summary does,
so the pie shows net expenses. A category or cost center whose refunds exceed
its expenses has a negative net expense: it is left out of the pie and returned
as a note instead. Movements in several currencies are never added together;
the builders return one slice set per currency, and the balance chart one line
per currency. Everything stays in integer minor units.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from fiskal.db.models import Category, CostCenter
from fiskal.reports.cost_centers import build_cost_center_report
from fiskal.reports.csv_export import category_name, cost_center_name
from fiskal.reports.helpers import TransactionFilter, date_range_shortcut
from fiskal.reports.views import ReportView
from fiskal.reports.yearly_summary import (
    YearlyReport,
    YearlySummary,
    build_yearly_report,
)

YEAR_TO_DATE = "year_to_date"
LAST_MONTH = "last_month"


@dataclass(frozen=True)
class PeriodWindow:
    """The inclusive date window and year of a quick period.

    Both charts cover exactly this window: January through today for "year to
    date", and only the previous calendar month for "last month". The window
    never crosses a year, so ``reference_year`` is the year of both dates.
    """

    key: str
    from_date: date
    to_date: date
    reference_year: int


def period_window(key: str, today: date) -> PeriodWindow:
    """Return the period window for ``key`` (``year_to_date`` or ``last_month``).

    ``today`` is the reference day for the relative periods; tests pass a
    fixed date so month and year boundaries are deterministic.
    """
    if key == YEAR_TO_DATE:
        return PeriodWindow(
            key=key,
            from_date=date(today.year, 1, 1),
            to_date=today,
            reference_year=today.year,
        )
    if key == LAST_MONTH:
        from_date, to_date = date_range_shortcut("last_month", today)
        return PeriodWindow(
            key=key,
            from_date=from_date,
            to_date=to_date,
            reference_year=from_date.year,
        )
    raise ValueError(f"Unknown period key: {key}")


@dataclass(frozen=True)
class ExpenseSlice:
    """One category or cost center's net expense, in minor units, signed.

    ``amount_minor`` is negative for a net expense and positive for a net
    refund (refunds exceeded the expenses of that slice). ``key`` is ``None``
    only for the cost-center view's "no cost center" line.
    """

    key: UUID | None
    label: str
    amount_minor: int


@dataclass(frozen=True)
class SliceSet:
    """One currency's expense slices."""

    currency_code: str
    slices: tuple[ExpenseSlice, ...]


def _window_report(session: Session, window: PeriodWindow) -> YearlyReport:
    """Return the yearly summary (cash view) narrowed to ``window``."""
    return build_yearly_report(
        session,
        window.reference_year,
        view=ReportView.CASH,
        filters=TransactionFilter(
            operation_date_from=window.from_date,
            operation_date_to=window.to_date,
        ),
    )


def expense_slice_sets_by_category(
    session: Session, window: PeriodWindow
) -> tuple[SliceSet, ...]:
    """Return net expense per category inside ``window``, one set per currency.

    Built from the yearly summary (cash view) narrowed to the window, so the
    slices agree with the yearly summary table's category totals for those
    months.
    """
    report = _window_report(session, window)
    categories = {
        category.id: category
        for category in session.execute(select(Category)).scalars()
    }
    return tuple(
        SliceSet(
            currency_code=summary.currency_code,
            slices=tuple(
                ExpenseSlice(
                    key=line.category_id,
                    label=category_name(categories.get(line.category_id), None),
                    amount_minor=line.total_minor,
                )
                for line in summary.expense_lines
                if line.total_minor != 0
            ),
        )
        for summary in report.summaries
        if summary.expense_lines or summary.income_lines
    )


def expense_slice_sets_by_cost_center(
    session: Session, window: PeriodWindow
) -> tuple[SliceSet, ...]:
    """Return net expense per cost center inside ``window``, one set per currency.

    Built from the cost-center view (cash view) over the same window, so the
    slices agree with that view's expense column for the period.
    """
    report = build_cost_center_report(
        session,
        view=ReportView.CASH,
        from_date=window.from_date,
        to_date=window.to_date,
    )
    cost_centers = {
        cost_center.id: cost_center
        for cost_center in session.execute(select(CostCenter)).scalars()
    }
    return tuple(
        SliceSet(
            currency_code=summary.currency_code,
            slices=tuple(
                ExpenseSlice(
                    key=line.cost_center_id,
                    label=cost_center_name(cost_centers.get(line.cost_center_id), None),
                    amount_minor=line.expense_minor,
                )
                for line in summary.lines
                if line.expense_minor != 0
            ),
        )
        for summary in report.summaries
    )


@dataclass(frozen=True)
class MonthlyBalance:
    """One currency's monthly income minus expenses inside a period window.

    ``months`` holds one signed balance per month of the window, starting at
    the month of ``from_date``. Expenses are net of refunds, so each value is
    income plus the (negative) net expense.
    """

    currency_code: str
    months: tuple[int, ...]


def monthly_balances(
    session: Session, window: PeriodWindow
) -> tuple[MonthlyBalance, ...]:
    """Return income minus expenses per month inside ``window``.

    Built from the yearly summary (cash view) narrowed to the window, so the
    bars are the summary's monthly income and net-expense columns summed. A
    currency without income or expenses in the window has no entry.
    """
    report = _window_report(session, window)
    return tuple(
        MonthlyBalance(
            currency_code=summary.currency_code,
            months=tuple(
                _monthly_balance(summary, month_index)
                for month_index in range(
                    window.from_date.month - 1, window.to_date.month
                )
            ),
        )
        for summary in report.summaries
        if summary.expense_lines or summary.income_lines
    )


def _monthly_balance(summary: YearlySummary, month_index: int) -> int:
    income = sum(line.months[month_index] for line in summary.income_lines)
    expense = sum(line.months[month_index] for line in summary.expense_lines)
    return income + expense


@dataclass(frozen=True)
class PieSlice:
    """One pie slice: a label and its positive expense magnitude."""

    label: str
    amount_minor: int


@dataclass(frozen=True)
class Pie:
    """The drawable slices plus the net refunds the pie never draws."""

    slices: tuple[PieSlice, ...]
    net_refunds: tuple[ExpenseSlice, ...]


def build_pie(slices: tuple[ExpenseSlice, ...]) -> Pie:
    """Turn signed ``slices`` into positive magnitudes, largest first.

    A positive slice (a net refund) is never drawn and is returned in
    ``net_refunds`` for a note.
    """
    expenses = sorted(
        (slice_ for slice_ in slices if slice_.amount_minor < 0),
        key=lambda slice_: slice_.amount_minor,
    )
    return Pie(
        slices=tuple(
            PieSlice(label=slice_.label, amount_minor=-slice_.amount_minor)
            for slice_ in expenses
        ),
        net_refunds=tuple(slice_ for slice_ in slices if slice_.amount_minor > 0),
    )
