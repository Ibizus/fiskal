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
from fiskal.i18n import translate
from fiskal.reports.cost_centers import build_cost_center_report
from fiskal.reports.helpers import TransactionFilter, date_range_shortcut
from fiskal.reports.views import ReportView
from fiskal.reports.yearly_summary import YearlySummary, build_yearly_report

YEAR_TO_DATE = "year_to_date"
LAST_MONTH = "last_month"
MONTHS_PER_YEAR = 12
OTHER_SLICE_THRESHOLD = 0.05


@dataclass(frozen=True)
class PeriodWindow:
    """The inclusive date window and reference year/month of a quick period.

    The balance chart shows the months of ``reference_year`` from January
    through ``reference_month`` (1-12), so "last month" in January still shows
    the previous year's completed months.
    """

    key: str
    from_date: date
    to_date: date
    reference_year: int
    reference_month: int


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
            reference_month=today.month,
        )
    if key == LAST_MONTH:
        from_date, to_date = date_range_shortcut("last_month", today)
        return PeriodWindow(
            key=key,
            from_date=from_date,
            to_date=to_date,
            reference_year=from_date.year,
            reference_month=from_date.month,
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


def _category_label(category: Category | None) -> str:
    if category is None:
        return ""
    if category.custom_name:
        return category.custom_name
    if category.name_key:
        return translate(category.name_key)
    return ""


def _cost_center_label(cost_center: CostCenter | None) -> str:
    if cost_center is None:
        return translate("reports.no_cost_center")
    if cost_center.custom_name:
        return cost_center.custom_name
    if cost_center.name_key:
        return translate(cost_center.name_key)
    return ""


def expense_slice_sets_by_category(
    session: Session, window: PeriodWindow
) -> tuple[SliceSet, ...]:
    """Return net expense per category inside ``window``, one set per currency.

    Built from the yearly summary (cash view) narrowed to the window, so the
    slices agree with the yearly summary table's category totals for those
    months.
    """
    filters = TransactionFilter(
        operation_date_from=window.from_date,
        operation_date_to=window.to_date,
    )
    report = build_yearly_report(
        session,
        window.reference_year,
        view=ReportView.CASH,
        filters=filters,
    )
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
                    label=_category_label(categories.get(line.category_id)),
                    amount_minor=line.total_minor,
                )
                for line in summary.expense_lines
                if line.total_minor != 0
            ),
        )
        for summary in report.summaries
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
                    label=_cost_center_label(cost_centers.get(line.cost_center_id)),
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
    """One currency's monthly income minus expenses for a reference year.

    ``months`` holds twelve signed balances, index 0 for January. Expenses are
    net of refunds, so each value is income plus the (negative) net expense.
    """

    currency_code: str
    months: tuple[int, ...]


def monthly_balances(
    session: Session, window: PeriodWindow
) -> tuple[MonthlyBalance, ...]:
    """Return income minus expenses per month for ``window.reference_year``.

    Built from the yearly summary (cash view) for the whole reference year, so
    the bars are the summary's monthly income and net-expense columns summed.
    """
    report = build_yearly_report(
        session,
        window.reference_year,
        view=ReportView.CASH,
    )
    return tuple(
        MonthlyBalance(
            currency_code=summary.currency_code,
            months=tuple(
                _monthly_balance(summary, month_index)
                for month_index in range(MONTHS_PER_YEAR)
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
    """A grouped pie plus the net refunds the pie never draws."""

    slices: tuple[PieSlice, ...]
    net_refunds: tuple[ExpenseSlice, ...]
    threshold: float
    grouped_count: int


def build_pie(
    slices: tuple[ExpenseSlice, ...],
    other_label: str,
    *,
    threshold: float = OTHER_SLICE_THRESHOLD,
) -> Pie:
    """Turn signed ``slices`` into a grouped pie of positive magnitudes.

    A slice whose magnitude is below ``threshold`` of the total is merged into
    one "other" slice labelled ``other_label``. A positive slice (a net refund)
    is never drawn and is returned in ``net_refunds`` for a note.
    """
    net_refunds = tuple(slice_ for slice_ in slices if slice_.amount_minor > 0)
    expenses = sorted(
        (slice_ for slice_ in slices if slice_.amount_minor < 0),
        key=lambda slice_: slice_.amount_minor,
    )
    if not expenses:
        return Pie(
            slices=(),
            net_refunds=net_refunds,
            threshold=threshold,
            grouped_count=0,
        )
    total = sum(-slice_.amount_minor for slice_ in expenses)
    kept: list[PieSlice] = []
    grouped: list[PieSlice] = []
    for slice_ in expenses:
        magnitude = -slice_.amount_minor
        item = PieSlice(label=slice_.label, amount_minor=magnitude)
        if magnitude / total >= threshold:
            kept.append(item)
        else:
            grouped.append(item)
    if grouped:
        kept.append(
            PieSlice(
                label=other_label,
                amount_minor=sum(item.amount_minor for item in grouped),
            )
        )
    return Pie(
        slices=tuple(kept),
        net_refunds=net_refunds,
        threshold=threshold,
        grouped_count=len(grouped),
    )
