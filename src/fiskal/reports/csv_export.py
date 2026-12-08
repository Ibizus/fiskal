"""CSV export for the yearly summary, cost-center and income views.

The text is built with English headers and plain decimal amounts so the file is
locale-independent. Each row carries its currency in its own column. Amounts
are converted from integer minor units without floating point.
"""

from __future__ import annotations

import csv
import io
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from fiskal.db.models import Category, CostCenter
from fiskal.i18n import translate
from fiskal.reports.cost_centers import CostCenterReport
from fiskal.reports.income import (
    IncomeBreakdown,
    income_by_holder,
    total_income,
    unattributed_income,
)
from fiskal.reports.yearly_summary import YearlyReport

_ENGLISH = "en"


def format_decimal(amount_minor: int) -> str:
    """Format integer minor units as a plain decimal with no locale formatting."""
    sign = "-" if amount_minor < 0 else ""
    whole, fraction = divmod(abs(amount_minor), 100)
    return f"{sign}{whole}.{fraction:02d}"


def category_name(category: Category | None) -> str:
    """Return the English display name for a category."""
    if category is None:
        return ""
    if category.custom_name:
        return category.custom_name
    if category.name_key:
        return translate(category.name_key, _ENGLISH)
    return ""


def cost_center_name(cost_center: CostCenter | None) -> str:
    """Return the English display name for a cost center."""
    if cost_center is None:
        return translate("reports.no_cost_center", _ENGLISH)
    if cost_center.custom_name:
        return cost_center.custom_name
    if cost_center.name_key:
        return translate(cost_center.name_key, _ENGLISH)
    return ""


def _categories(session: Session) -> dict[UUID, Category]:
    return {
        category.id: category
        for category in session.execute(select(Category)).scalars()
    }


def _cost_centers(session: Session) -> dict[UUID, CostCenter]:
    return {
        cost_center.id: cost_center
        for cost_center in session.execute(select(CostCenter)).scalars()
    }


def yearly_summary_csv(session: Session, report: YearlyReport) -> str:
    """Build the yearly summary CSV text for ``report``."""
    categories = _categories(session)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(
        [
            "Category",
            "Kind",
            "Currency",
            *[f"{report.year}-{month:02d}" for month in range(1, 13)],
            "Total",
        ]
    )
    for summary in report.summaries:
        for line in summary.expense_lines:
            writer.writerow(
                [
                    category_name(categories.get(line.category_id)),
                    "Expense",
                    summary.currency_code,
                    *(format_decimal(value) for value in line.months),
                    format_decimal(line.total_minor),
                ]
            )
        for line in summary.income_lines:
            writer.writerow(
                [
                    category_name(categories.get(line.category_id)),
                    "Income",
                    summary.currency_code,
                    *(format_decimal(value) for value in line.months),
                    format_decimal(line.total_minor),
                ]
            )
        if any(value for value in summary.savings_months):
            writer.writerow(
                [
                    translate("type.savings_investment", _ENGLISH),
                    "Savings",
                    summary.currency_code,
                    *(format_decimal(value) for value in summary.savings_months),
                    format_decimal(summary.savings_total_minor),
                ]
            )
    return buffer.getvalue()


def cost_center_csv(session: Session, report: CostCenterReport) -> str:
    """Build the cost-center view CSV text for ``report``."""
    cost_centers = _cost_centers(session)
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Cost center", "Currency", "Income", "Expenses", "Balance"])
    for summary in report.summaries:
        for line in summary.lines:
            writer.writerow(
                [
                    cost_center_name(cost_centers.get(line.cost_center_id)),
                    summary.currency_code,
                    format_decimal(line.income_minor),
                    format_decimal(line.expense_minor),
                    format_decimal(line.balance_minor),
                ]
            )
    return buffer.getvalue()


def _income_row(label: str, breakdown: IncomeBreakdown) -> list[str]:
    return [
        label,
        format_decimal(breakdown.labor_minor),
        format_decimal(breakdown.rental_minor),
        format_decimal(breakdown.earned_minor),
        format_decimal(breakdown.other_minor),
    ]


def income_csv(session: Session) -> str:
    """Build the income view CSV text: one row per holder, then the totals."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow(["Holder", "Labor", "Rental", "Earned", "Other inflows"])
    for holder in income_by_holder(session):
        writer.writerow(_income_row(holder.person_name, holder.breakdown))
    writer.writerow(_income_row("Unattributed", unattributed_income(session)))
    writer.writerow(_income_row("Total", total_income(session)))
    return buffer.getvalue()
