"""Tests for the cost-center report builder.

All data is synthetic; no personal or bank-specific information is used.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from fiskal.db.models import Category
from fiskal.domain.enums import (
    CategoryKind,
    TransactionStatus,
    TransactionType,
)
from fiskal.reports.cost_centers import build_cost_center_report
from fiskal.reports.helpers import TransactionFilter
from fiskal.reports.views import ReportView
from tests.support.factories import (
    _account,
    _category,
    _cost_center,
    _transaction,
)

YEAR_START = date(2024, 1, 1)
YEAR_END = date(2024, 12, 31)
MARCH_START = date(2024, 3, 1)
MARCH_END = date(2024, 3, 31)


def _expense_category(session: Session, key: str = "category.food") -> Category:
    return _category(session, key=key, kind=CategoryKind.EXPENSE)


def _income_category(session: Session, key: str = "category.income.work") -> Category:
    return _category(session, key=key, kind=CategoryKind.INCOME, income_source="work")


def _line_by_center(lines, cost_center_id):
    for line in lines:
        if line.cost_center_id == cost_center_id:
            return line
    return None


def test_cost_center_view_shows_income_expenses_and_balance(
    session: Session,
) -> None:
    """A cost center gets income, expenses and their signed net balance."""
    account = _account(session)
    home = _cost_center(session, key="costcenter.household")
    food = _expense_category(session)
    work = _income_category(session)
    expense = -1000
    income = 5000
    _transaction(
        session,
        account=account,
        category=food,
        cost_center=home,
        amount_minor=expense,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 15),
    )
    _transaction(
        session,
        account=account,
        category=work,
        cost_center=home,
        amount_minor=income,
        transaction_type=TransactionType.INCOME,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 15),
    )

    report = build_cost_center_report(
        session, view=ReportView.CASH, from_date=YEAR_START, to_date=YEAR_END
    )

    assert len(report.summaries) == 1
    line = _line_by_center(report.summaries[0].lines, home.id)
    assert line is not None
    assert line.income_minor == income
    assert line.expense_minor == expense
    assert line.balance_minor == income + expense


def test_overview_lists_cost_centers_and_uncosted_movements(session: Session) -> None:
    """The overview includes every cost center and a no-cost-center line."""
    account = _account(session)
    home = _cost_center(session, key="costcenter.household")
    food = _expense_category(session)
    home_expense = -1000
    uncosted_expense = -700
    _transaction(
        session,
        account=account,
        category=food,
        cost_center=home,
        amount_minor=home_expense,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 15),
    )
    _transaction(
        session,
        account=account,
        category=food,
        cost_center=None,
        amount_minor=uncosted_expense,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 15),
    )

    report = build_cost_center_report(
        session, view=ReportView.CASH, from_date=YEAR_START, to_date=YEAR_END
    )

    ids = {line.cost_center_id for line in report.summaries[0].lines}
    assert ids == {home.id, None}
    home_line = _line_by_center(report.summaries[0].lines, home.id)
    uncosted_line = _line_by_center(report.summaries[0].lines, None)
    assert home_line.expense_minor == home_expense
    assert uncosted_line.expense_minor == uncosted_expense


def test_cash_and_real_cost_views_differ_for_a_prorated_movement(
    session: Session,
) -> None:
    """Cash shows the whole amount on the payment month; real cost shows a twelfth."""
    account = _account(session)
    home = _cost_center(session, key="costcenter.household")
    housing = _category(session, key="category.housing", kind=CategoryKind.EXPENSE)
    annual = -1200
    monthly = -100
    _transaction(
        session,
        account=account,
        category=housing,
        cost_center=home,
        amount_minor=annual,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 15),
        proration_start_date=date(2024, 1, 1),
        proration_end_date=date(2024, 12, 31),
    )

    cash = build_cost_center_report(
        session, view=ReportView.CASH, from_date=MARCH_START, to_date=MARCH_END
    )
    real = build_cost_center_report(
        session, view=ReportView.REAL_COST, from_date=MARCH_START, to_date=MARCH_END
    )

    cash_line = _line_by_center(cash.summaries[0].lines, home.id)
    real_line = _line_by_center(real.summaries[0].lines, home.id)
    assert cash_line.expense_minor == annual
    assert real_line.expense_minor == monthly


def test_period_restricts_the_movements_counted(session: Session) -> None:
    """Movements outside the period do not count."""
    account = _account(session)
    home = _cost_center(session, key="costcenter.household")
    food = _expense_category(session)
    in_period = -1000
    _transaction(
        session,
        account=account,
        category=food,
        cost_center=home,
        amount_minor=in_period,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 15),
    )
    _transaction(
        session,
        account=account,
        category=food,
        cost_center=home,
        amount_minor=-2000,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 6, 15),
    )

    report = build_cost_center_report(
        session, view=ReportView.CASH, from_date=MARCH_START, to_date=MARCH_END
    )

    line = _line_by_center(report.summaries[0].lines, home.id)
    assert line.expense_minor == in_period


def test_cost_center_filter_narrows_detail_but_not_overview(
    session: Session,
) -> None:
    """The cost center filter drives the detail; the overview lists them all."""
    account = _account(session)
    home = _cost_center(session, key="costcenter.household")
    car = _cost_center(session, key="costcenter.personal")
    food = _expense_category(session)
    home_expense = -1000
    car_expense = -2000
    for cost_center, amount in ((home, home_expense), (car, car_expense)):
        _transaction(
            session,
            account=account,
            category=food,
            cost_center=cost_center,
            amount_minor=amount,
            transaction_type=TransactionType.EXPENSE,
            status=TransactionStatus.VALIDATED,
            operation_date=date(2024, 3, 15),
        )
    _transaction(
        session,
        account=account,
        category=food,
        cost_center=car,
        amount_minor=-300,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.PENDING,
        operation_date=date(2024, 3, 16),
    )

    report = build_cost_center_report(
        session,
        view=ReportView.CASH,
        from_date=YEAR_START,
        to_date=YEAR_END,
        filters=TransactionFilter(cost_center_ids=(home.id,)),
    )

    summary = report.summaries[0]
    assert summary.detail.expense_minor == home_expense
    assert summary.detail.income_minor == 0
    assert summary.detail.balance_minor == home_expense
    ids = {line.cost_center_id for line in summary.lines}
    assert ids == {home.id, car.id}
    assert _line_by_center(summary.lines, home.id).expense_minor == home_expense
    assert _line_by_center(summary.lines, car.id).expense_minor == car_expense
    assert report.excluded.total == 0


def test_catalog_filters_other_than_cost_center_apply_to_the_overview(
    session: Session,
) -> None:
    """Account and category filters still narrow the overview."""
    account = _account(session)
    home = _cost_center(session, key="costcenter.household")
    car = _cost_center(session, key="costcenter.personal")
    food = _expense_category(session)
    housing = _expense_category(session, key="category.housing")
    food_expense = -1000
    for cost_center, category, amount in (
        (home, food, food_expense),
        (car, housing, -2000),
    ):
        _transaction(
            session,
            account=account,
            category=category,
            cost_center=cost_center,
            amount_minor=amount,
            transaction_type=TransactionType.EXPENSE,
            status=TransactionStatus.VALIDATED,
            operation_date=date(2024, 3, 15),
        )

    report = build_cost_center_report(
        session,
        view=ReportView.CASH,
        from_date=YEAR_START,
        to_date=YEAR_END,
        filters=TransactionFilter(category_ids=(food.id,), cost_center_ids=(car.id,)),
    )

    summary = report.summaries[0]
    assert summary.detail.expense_minor == 0
    assert _line_by_center(summary.lines, home.id).expense_minor == food_expense
    assert _line_by_center(summary.lines, car.id).expense_minor == 0


def test_savings_movements_are_not_part_of_the_cost_center_view(
    session: Session,
) -> None:
    """Savings and investment movements do not change income or expenses."""
    account = _account(session)
    home = _cost_center(session, key="costcenter.household")
    food = _expense_category(session)
    expense = -1000
    _transaction(
        session,
        account=account,
        category=food,
        cost_center=home,
        amount_minor=expense,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 15),
    )
    _transaction(
        session,
        account=account,
        category=food,
        cost_center=home,
        amount_minor=-5000,
        transaction_type=TransactionType.SAVINGS_INVESTMENT,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 15),
    )

    report = build_cost_center_report(
        session, view=ReportView.CASH, from_date=YEAR_START, to_date=YEAR_END
    )

    line = _line_by_center(report.summaries[0].lines, home.id)
    assert line.expense_minor == expense
    assert line.balance_minor == expense


def test_exclusions_are_reported_for_the_period(session: Session) -> None:
    """Internal transfers, unclassified and pending rows are counted."""
    account = _account(session)
    home = _cost_center(session, key="costcenter.household")
    food = _expense_category(session)
    _transaction(
        session,
        account=account,
        category=food,
        cost_center=home,
        amount_minor=-500,
        transaction_type=TransactionType.INTERNAL_TRANSFER,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 15),
    )
    _transaction(
        session,
        account=account,
        cost_center=home,
        amount_minor=-700,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 15),
    )
    _transaction(
        session,
        account=account,
        category=food,
        cost_center=home,
        amount_minor=-900,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.PENDING,
        operation_date=date(2024, 3, 15),
    )

    report = build_cost_center_report(
        session, view=ReportView.CASH, from_date=YEAR_START, to_date=YEAR_END
    )

    assert report.excluded.internal_transfer == 1
    assert report.excluded.unclassified == 1
    assert report.excluded.pending == 1


def test_movements_in_two_currencies_are_grouped(session: Session) -> None:
    """Two currencies produce two summaries instead of one mixed total."""
    account = _account(session)
    home = _cost_center(session, key="costcenter.household")
    food = _expense_category(session)
    eur = -1000
    usd = -2000
    _transaction(
        session,
        account=account,
        category=food,
        cost_center=home,
        amount_minor=eur,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 15),
        currency_code="EUR",
    )
    _transaction(
        session,
        account=account,
        category=food,
        cost_center=home,
        amount_minor=usd,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 15),
        currency_code="USD",
    )

    report = build_cost_center_report(
        session, view=ReportView.CASH, from_date=YEAR_START, to_date=YEAR_END
    )

    assert [summary.currency_code for summary in report.summaries] == ["EUR", "USD"]
    eur_line = _line_by_center(report.summaries[0].lines, home.id)
    usd_line = _line_by_center(report.summaries[1].lines, home.id)
    assert eur_line.expense_minor == eur
    assert usd_line.expense_minor == usd


def test_cash_account_expenses_are_left_out_and_reported(session: Session) -> None:
    """Cash-account expenses do not add to the totals; income does."""
    wallet = _account(session, name="Wallet")
    wallet.is_cash = True
    session.commit()
    home = _cost_center(session, key="costcenter.household")
    food = _expense_category(session)
    work = _income_category(session)
    cash_income = 300
    for amount, kind, category in (
        (-1000, TransactionType.EXPENSE, food),
        (cash_income, TransactionType.INCOME, work),
    ):
        _transaction(
            session,
            account=wallet,
            category=category,
            cost_center=home,
            amount_minor=amount,
            transaction_type=kind,
            status=TransactionStatus.VALIDATED,
            operation_date=date(2024, 3, 15),
        )

    report = build_cost_center_report(
        session, view=ReportView.CASH, from_date=YEAR_START, to_date=YEAR_END
    )

    line = _line_by_center(report.summaries[0].lines, home.id)
    assert line.expense_minor == 0
    assert line.income_minor == cash_income
    assert report.excluded.cash_expense == 1
