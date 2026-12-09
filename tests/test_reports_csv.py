"""Tests for the CSV export of the reports.

All data is synthetic; no personal or bank-specific information is used.
"""

from __future__ import annotations

import csv
import io
from datetime import date

from sqlalchemy.orm import Session

from fiskal.domain.enums import CategoryKind, TransactionStatus, TransactionType
from fiskal.reports.cost_centers import build_cost_center_report
from fiskal.reports.csv_export import (
    cost_center_csv,
    format_decimal,
    income_csv,
    yearly_summary_csv,
)
from fiskal.reports.helpers import TransactionFilter
from fiskal.reports.income import income_summaries
from fiskal.reports.views import ReportView
from fiskal.reports.yearly_summary import build_yearly_report
from tests.support.factories import (
    _account,
    _category,
    _cost_center,
    _person,
    _transaction,
)

YEAR = 2024


def _rows(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text)))


def test_format_decimal_is_plain_and_sign_aware() -> None:
    """Decimals are plain, fixed to two places, with a leading minus."""
    assert format_decimal(0) == "0.00"
    assert format_decimal(5000) == "50.00"
    assert format_decimal(-1234) == "-12.34"


def test_yearly_summary_csv_has_english_headers_and_plain_amounts(
    session: Session,
) -> None:
    """The CSV keeps English headers, a currency column and plain decimals."""
    account = _account(session)
    food = _category(session, key="category.food")
    work = _category(session, key="category.income.work", kind=CategoryKind.INCOME)
    expense = -1234
    income = 5000
    _transaction(
        session,
        account=account,
        category=food,
        amount_minor=expense,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 15),
    )
    _transaction(
        session,
        account=account,
        category=work,
        amount_minor=income,
        transaction_type=TransactionType.INCOME,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 15),
    )

    report = build_yearly_report(session, YEAR, view=ReportView.CASH)
    rows = _rows(yearly_summary_csv(session, report))

    assert rows[0] == [
        "Category",
        "Kind",
        "Currency",
        *[f"{YEAR}-{month:02d}" for month in range(1, 13)],
        "Total",
    ]
    expense_row = next(row for row in rows if row[1] == "Expense")
    income_row = next(row for row in rows if row[1] == "Income")
    assert expense_row[0] == "Food"
    assert expense_row[2] == "EUR"
    # The March column sits at index 5 (Category, Kind, Currency, Jan, Feb, Mar).
    assert expense_row[5] == format_decimal(expense)
    assert expense_row[-1] == format_decimal(expense)
    assert income_row[0] == "Work income"
    assert income_row[5] == format_decimal(income)
    assert income_row[-1] == format_decimal(income)


def test_yearly_summary_csv_keeps_each_currency_in_its_own_column(
    session: Session,
) -> None:
    """Rows from different currencies never share a total."""
    account = _account(session)
    food = _category(session, key="category.food")
    _transaction(
        session,
        account=account,
        category=food,
        amount_minor=-1000,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.VALIDATED,
        currency_code="EUR",
    )
    _transaction(
        session,
        account=account,
        category=food,
        amount_minor=-2000,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.VALIDATED,
        currency_code="USD",
    )

    report = build_yearly_report(session, YEAR, view=ReportView.CASH)
    rows = _rows(yearly_summary_csv(session, report))

    currencies = {row[2] for row in rows[1:]}
    assert currencies == {"EUR", "USD"}


def test_cost_center_csv_has_income_expenses_and_balance(session: Session) -> None:
    """The cost-center CSV lists every line with its three figures."""
    account = _account(session)
    home = _cost_center(session, key="costcenter.household")
    food = _category(session, key="category.food")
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

    report = build_cost_center_report(
        session,
        view=ReportView.CASH,
        from_date=date(2024, 1, 1),
        to_date=date(2024, 12, 31),
    )
    rows = _rows(cost_center_csv(session, report))

    assert rows[0] == ["Cost center", "Currency", "Income", "Expenses", "Balance"]
    line = next(row for row in rows[1:] if row[0] == "Household")
    assert line[1] == "EUR"
    assert line[2] == "0.00"
    assert line[3] == format_decimal(expense)
    assert line[4] == format_decimal(expense)


def test_cost_center_csv_lists_every_cost_center_under_a_filter(
    session: Session,
) -> None:
    """Like the overview, the CSV keeps every cost center when one is chosen."""
    account = _account(session)
    home = _cost_center(session, key="costcenter.household")
    personal = _cost_center(session, key="costcenter.personal")
    food = _category(session, key="category.food")
    for cost_center, amount in ((home, -1000), (personal, -2500)):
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

    report = build_cost_center_report(
        session,
        view=ReportView.CASH,
        filters=TransactionFilter(cost_center_ids=(home.id,)),
    )
    rows = _rows(cost_center_csv(session, report))

    by_name = {row[0]: row for row in rows[1:]}
    assert set(by_name) == {"Household", "Personal"}
    assert by_name["Personal"][3] == format_decimal(-2500)


def test_income_csv_lists_holders_unattributed_and_total(session: Session) -> None:
    """The income CSV has one row per holder, then unattributed and total.

    Only the chosen year's validated, categorized income is exported, and each
    currency keeps its own rows.
    """
    account = _account(session)
    work = _category(
        session, key="category.work", kind=CategoryKind.INCOME, income_source="work"
    )
    rental = _category(
        session,
        key="category.rental",
        kind=CategoryKind.INCOME,
        income_source="rental",
    )
    ada = _person(session, name="Ada")
    validated = TransactionStatus.VALIDATED
    _transaction(
        session,
        account=account,
        category=work,
        person=ada,
        amount_minor=1000,
        status=validated,
    )
    _transaction(
        session, account=account, category=rental, amount_minor=250, status=validated
    )
    _transaction(
        session,
        account=account,
        category=work,
        amount_minor=400,
        status=validated,
        currency_code="USD",
    )
    _transaction(session, account=account, category=work, amount_minor=700)
    _transaction(session, account=account, amount_minor=800, status=validated)
    _transaction(
        session,
        account=account,
        category=work,
        amount_minor=900,
        status=validated,
        operation_date=date(YEAR - 1, 6, 1),
    )

    assert _rows(income_csv(income_summaries(session, YEAR))) == [
        ["Holder", "Currency", "Labor", "Rental", "Earned", "Other inflows"],
        ["Ada", "EUR", "10.00", "0.00", "10.00", "0.00"],
        ["Unattributed", "EUR", "0.00", "2.50", "2.50", "0.00"],
        ["Total", "EUR", "10.00", "2.50", "12.50", "0.00"],
        ["Unattributed", "USD", "4.00", "0.00", "4.00", "0.00"],
        ["Total", "USD", "4.00", "0.00", "4.00", "0.00"],
    ]
