"""Tests for the yearly summary report builder.

All data is synthetic; no personal or bank-specific information is used.
"""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from fiskal.db.models import Category, CostCenter
from fiskal.domain.enums import (
    CategoryKind,
    CategoryNature,
    ProrationAnchor,
    TransactionStatus,
    TransactionType,
)
from fiskal.reports.helpers import TransactionFilter
from fiskal.reports.views import ReportView
from fiskal.reports.yearly_summary import available_years, build_yearly_report
from tests.support.factories import (
    _account,
    _category,
    _cost_center,
    _transaction,
)

YEAR = 2024
WITHDRAWAL = 5000
INCOME_AMOUNT = 2000


def _expense_category(session: Session, key: str = "category.food") -> Category:
    return _category(session, key=key, kind=CategoryKind.EXPENSE)


def _income_category(session: Session, key: str = "category.income.work") -> Category:
    return _category(session, key=key, kind=CategoryKind.INCOME, income_source="work")


def _category_with_default(
    session: Session,
    *,
    default_months: int | None,
    anchor: ProrationAnchor = ProrationAnchor.PAYMENT_MONTH,
) -> Category:
    category = Category(
        name_key="category.housing",
        kind=CategoryKind.EXPENSE.value,
        nature=CategoryNature.FIXED.value,
        default_proration_months=default_months,
        proration_anchor=anchor.value,
    )
    session.add(category)
    session.commit()
    return category


def _expense(
    session: Session,
    account,
    category: Category,
    amount_minor: int,
    *,
    month: int,
    year: int = YEAR,
    cost_center: CostCenter | None = None,
    proration_start: date | None = None,
    proration_end: date | None = None,
):
    return _transaction(
        session,
        account=account,
        category=category,
        amount_minor=amount_minor,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.VALIDATED,
        operation_date=date(year, month, 15),
        cost_center=cost_center,
        proration_start_date=proration_start,
        proration_end_date=proration_end,
    )


def _months_for(lines, category_id) -> tuple[int, ...]:
    for line in lines:
        if line.category_id == category_id:
            return line.months
    return (0,) * 12


def _line_total(lines, category_id) -> int:
    for line in lines:
        if line.category_id == category_id:
            return line.total_minor
    return 0


def test_cash_view_places_movement_on_its_operation_date(session: Session) -> None:
    """Cash view contributes whole to the operation month."""
    account = _account(session)
    food = _expense_category(session)
    amount = -1000
    _expense(session, account, food, amount, month=3)

    report = build_yearly_report(session, YEAR, view=ReportView.CASH)

    assert len(report.summaries) == 1
    summary = report.summaries[0]
    assert summary.currency_code == "EUR"
    months = _months_for(summary.expense_lines, food.id)
    assert months[2] == amount
    assert sum(months) == amount
    assert _line_total(summary.expense_lines, food.id) == amount


def test_real_cost_view_spreads_a_prorated_movement_evenly(
    session: Session,
) -> None:
    """An annual insurance shows one twelfth in every month of its period."""
    account = _account(session)
    housing = _expense_category(session, key="category.housing")
    annual = -1200
    monthly = -100
    _expense(
        session,
        account,
        housing,
        annual,
        month=1,
        proration_start=date(2024, 1, 1),
        proration_end=date(2024, 12, 31),
    )

    report = build_yearly_report(session, YEAR, view=ReportView.REAL_COST)

    months = _months_for(report.summaries[0].expense_lines, housing.id)
    assert months == (monthly,) * 12
    assert _line_total(report.summaries[0].expense_lines, housing.id) == annual


def test_real_cost_view_distributes_the_remainder_to_earliest_months(
    session: Session,
) -> None:
    """A remainder that does not divide evenly lands on the earliest months."""
    account = _account(session)
    housing = _expense_category(session, key="category.housing")
    annual = -1000
    base = -83
    extra = -84
    remainder = abs(annual) % 12
    _expense(
        session,
        account,
        housing,
        annual,
        month=1,
        proration_start=date(2024, 1, 1),
        proration_end=date(2024, 12, 31),
    )

    report = build_yearly_report(session, YEAR, view=ReportView.REAL_COST)

    months = _months_for(report.summaries[0].expense_lines, housing.id)
    assert sum(months) == annual
    assert months[:remainder] == (extra,) * remainder
    assert months[remainder:] == (base,) * (12 - remainder)


def test_real_cost_view_one_month_period(session: Session) -> None:
    """A one-month period keeps the whole amount in that month."""
    account = _account(session)
    housing = _expense_category(session, key="category.housing")
    amount = -500
    _expense(
        session,
        account,
        housing,
        amount,
        month=3,
        proration_start=date(2024, 3, 1),
        proration_end=date(2024, 3, 31),
    )

    report = build_yearly_report(session, YEAR, view=ReportView.REAL_COST)

    months = _months_for(report.summaries[0].expense_lines, housing.id)
    assert months[2] == amount
    assert sum(months) == amount


def test_real_cost_view_period_crossing_a_year_boundary(session: Session) -> None:
    """Only the months inside the chosen year are reported."""
    account = _account(session)
    housing = _expense_category(session, key="category.housing")
    total = -300
    monthly = -100
    _expense(
        session,
        account,
        housing,
        total,
        month=12,
        year=2024,
        proration_start=date(2024, 12, 1),
        proration_end=date(2025, 2, 28),
    )

    report_2024 = build_yearly_report(session, 2024, view=ReportView.REAL_COST)
    report_2025 = build_yearly_report(session, 2025, view=ReportView.REAL_COST)

    months_2024 = _months_for(report_2024.summaries[0].expense_lines, housing.id)
    months_2025 = _months_for(report_2025.summaries[0].expense_lines, housing.id)
    assert months_2024[11] == monthly
    assert sum(months_2024) == monthly
    assert months_2025[0] == monthly
    assert months_2025[1] == monthly
    assert sum(months_2025) == total + 100


def test_real_cost_view_period_starting_before_the_year(session: Session) -> None:
    """A movement started in a previous year still reports its later months."""
    account = _account(session)
    housing = _expense_category(session, key="category.housing")
    annual = -1200
    monthly = -100
    _expense(
        session,
        account,
        housing,
        annual,
        month=6,
        year=2024,
        proration_start=date(2024, 6, 1),
        proration_end=date(2025, 5, 31),
    )

    report = build_yearly_report(session, 2025, view=ReportView.REAL_COST)

    months = _months_for(report.summaries[0].expense_lines, housing.id)
    assert months[:5] == (monthly,) * 5
    assert sum(months) == monthly * 5


def test_category_default_proration_applies_in_real_cost_view(
    session: Session,
) -> None:
    """A movement without a period follows its category's default months."""
    account = _account(session)
    housing = _category_with_default(session, default_months=3)
    total = -300
    monthly = -100
    _expense(session, account, housing, total, month=3)

    report = build_yearly_report(session, YEAR, view=ReportView.REAL_COST)

    months = _months_for(report.summaries[0].expense_lines, housing.id)
    assert months[2] == monthly
    assert months[3] == monthly
    assert months[4] == monthly
    assert sum(months) == total


def test_calendar_year_anchor_spreads_a_june_payment_jan_to_dec(
    session: Session,
) -> None:
    """A June payment anchored to the calendar year fills January to December."""
    account = _account(session)
    housing = _category_with_default(
        session, default_months=12, anchor=ProrationAnchor.CALENDAR_YEAR
    )
    annual = -1200
    monthly = -100
    _expense(session, account, housing, annual, month=6)

    report = build_yearly_report(session, YEAR, view=ReportView.REAL_COST)

    months = _months_for(report.summaries[0].expense_lines, housing.id)
    assert months == (monthly,) * 12
    assert sum(months) == annual


def test_calendar_year_anchor_distributes_remainder_to_january(
    session: Session,
) -> None:
    """The deterministic remainder rule keeps the earliest month first."""
    account = _account(session)
    housing = _category_with_default(
        session, default_months=12, anchor=ProrationAnchor.CALENDAR_YEAR
    )
    annual = -1000
    base = -83
    extra = -84
    remainder = abs(annual) % 12
    _expense(session, account, housing, annual, month=6)

    report = build_yearly_report(session, YEAR, view=ReportView.REAL_COST)

    months = _months_for(report.summaries[0].expense_lines, housing.id)
    assert sum(months) == annual
    assert months[:remainder] == (extra,) * remainder
    assert months[remainder:] == (base,) * (12 - remainder)


def test_filters_apply(session: Session) -> None:
    """Account, category and cost center filters narrow the report."""
    first = _account(session, name="First")
    second = _account(session, name="Second")
    food = _expense_category(session)
    other = _expense_category(session, key="category.other")
    home = _cost_center(session, key="costcenter.household")
    kept = -1000
    _expense(session, first, food, kept, month=1, cost_center=home)
    _expense(session, second, other, -2000, month=1, cost_center=home)

    report = build_yearly_report(
        session,
        YEAR,
        view=ReportView.CASH,
        filters=TransactionFilter(
            account_ids=(first.id,),
            category_ids=(food.id,),
            cost_center_ids=(home.id,),
        ),
    )

    assert len(report.summaries) == 1
    lines = report.summaries[0].expense_lines
    assert [line.category_id for line in lines] == [food.id]
    assert _line_total(lines, food.id) == kept


def test_internal_transfers_unclassified_and_pending_are_excluded(
    session: Session,
) -> None:
    """Left-out movements are reported with their reasons."""
    account = _account(session)
    food = _expense_category(session)
    _transaction(
        session,
        account=account,
        amount_minor=-500,
        transaction_type=TransactionType.INTERNAL_TRANSFER,
        status=TransactionStatus.VALIDATED,
        category=food,
    )
    _transaction(
        session,
        account=account,
        amount_minor=-700,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.VALIDATED,
    )
    _transaction(
        session,
        account=account,
        amount_minor=-900,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.PENDING,
        category=food,
    )

    report = build_yearly_report(session, YEAR, view=ReportView.CASH)

    internal = 1
    unclassified = 1
    pending = 1
    assert report.excluded.internal_transfer == internal
    assert report.excluded.unclassified == unclassified
    assert report.excluded.pending == pending
    assert report.excluded.total == internal + unclassified + pending
    assert not report.summaries


def test_movements_in_two_currencies_are_never_added(session: Session) -> None:
    """Each currency gets its own summary."""
    account = _account(session)
    food = _expense_category(session)
    eur = -1000
    usd = -2000
    _transaction(
        session,
        account=account,
        category=food,
        amount_minor=eur,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.VALIDATED,
        currency_code="EUR",
    )
    _transaction(
        session,
        account=account,
        category=food,
        amount_minor=usd,
        transaction_type=TransactionType.EXPENSE,
        status=TransactionStatus.VALIDATED,
        currency_code="USD",
    )

    report = build_yearly_report(session, YEAR, view=ReportView.CASH)

    assert [summary.currency_code for summary in report.summaries] == ["EUR", "USD"]
    assert _line_total(report.summaries[0].expense_lines, food.id) == eur
    assert _line_total(report.summaries[1].expense_lines, food.id) == usd


def test_refunds_net_against_their_category(session: Session) -> None:
    """A refund reduces the expense total of its own category."""
    account = _account(session)
    food = _expense_category(session)
    expense = -1000
    refund = 200
    _expense(session, account, food, expense, month=3)
    _transaction(
        session,
        account=account,
        category=food,
        amount_minor=refund,
        transaction_type=TransactionType.REFUND,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 20),
    )

    report = build_yearly_report(session, YEAR, view=ReportView.CASH)

    months = _months_for(report.summaries[0].expense_lines, food.id)
    assert months[2] == expense + refund
    assert _line_total(report.summaries[0].expense_lines, food.id) == expense + refund


def test_refunds_are_not_prorated_in_real_cost_view(session: Session) -> None:
    """A refund nets in its arrival month even with a proration period."""
    account = _account(session)
    food = _expense_category(session)
    refund = 1200
    _transaction(
        session,
        account=account,
        category=food,
        amount_minor=refund,
        transaction_type=TransactionType.REFUND,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 15),
        proration_start_date=date(2024, 1, 1),
        proration_end_date=date(2024, 12, 31),
    )

    report = build_yearly_report(session, YEAR, view=ReportView.REAL_COST)

    months = _months_for(report.summaries[0].expense_lines, food.id)
    assert months[2] == refund
    assert sum(months) == refund


def test_income_and_expense_are_kept_apart(session: Session) -> None:
    """Income categories and expense categories land in separate blocks."""
    account = _account(session)
    food = _expense_category(session)
    work = _income_category(session)
    expense = -1000
    income = 5000
    _expense(session, account, food, expense, month=1)
    _transaction(
        session,
        account=account,
        category=work,
        amount_minor=income,
        transaction_type=TransactionType.INCOME,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 1, 15),
    )

    report = build_yearly_report(session, YEAR, view=ReportView.CASH)

    summary = report.summaries[0]
    assert [line.category_id for line in summary.expense_lines] == [food.id]
    assert [line.category_id for line in summary.income_lines] == [work.id]
    assert _line_total(summary.income_lines, work.id) == income


def test_savings_are_reported_in_a_separate_block(session: Session) -> None:
    """Savings and investment movements never mix into income or expenses."""
    account = _account(session)
    food = _expense_category(session)
    expense = -1000
    saved = -5000
    _expense(session, account, food, expense, month=1)
    _transaction(
        session,
        account=account,
        category=food,
        amount_minor=saved,
        transaction_type=TransactionType.SAVINGS_INVESTMENT,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 1, 15),
    )

    report = build_yearly_report(session, YEAR, view=ReportView.CASH)

    summary = report.summaries[0]
    assert _line_total(summary.expense_lines, food.id) == expense
    assert summary.savings_months[0] == saved
    assert summary.savings_total_minor == saved


def test_available_years_spans_data_and_today(session: Session) -> None:
    """Selectable years include every year a movement touches."""
    account = _account(session)
    housing = _expense_category(session, key="category.housing")
    _expense(session, account, housing, -1000, month=1, year=2022)
    _expense(
        session,
        account,
        housing,
        -1000,
        month=6,
        year=2024,
        proration_start=date(2024, 6, 1),
        proration_end=date(2025, 5, 31),
    )

    first_year = 2022
    latest_operation_year = 2024
    last_proration_year = 2025
    options, default = available_years(session)

    assert options[0] <= first_year
    assert options[-1] >= last_proration_year
    assert default == latest_operation_year


def test_available_years_include_a_category_default_spread(session: Session) -> None:
    """A category-default spread crossing into a later year keeps it selectable."""
    account = _account(session)
    yearly = _category_with_default(session, default_months=12)
    payment_year = date.today().year + 1
    _expense(session, account, yearly, -1200, month=12, year=payment_year)

    options, default = available_years(session)

    assert payment_year + 1 in options
    assert default == payment_year


def test_default_year_ignores_an_annual_insurance_spread(session: Session) -> None:
    """An annual insurance paid in March keeps the default on its payment year."""
    account = _account(session)
    insurance = _category_with_default(session, default_months=12)
    this_year = date.today().year
    _expense(session, account, insurance, -1200, month=3, year=this_year)

    options, default = available_years(session)

    assert this_year + 1 in options
    assert default == this_year


def test_calendar_year_anchor_keeps_the_payment_year_selectable(
    session: Session,
) -> None:
    """A calendar-year spread never reaches into the next year."""
    account = _account(session)
    insurance = _category_with_default(
        session, default_months=12, anchor=ProrationAnchor.CALENDAR_YEAR
    )
    this_year = date.today().year
    _expense(session, account, insurance, -1200, month=6, year=this_year)

    options, default = available_years(session)

    assert this_year in options
    assert this_year + 1 not in options
    assert default == this_year


def _cash_account(session: Session):
    account = _account(session, name="Wallet")
    account.is_cash = True
    session.commit()
    return account


def _bank_withdrawal(session: Session, bank, misc, kind: TransactionType):
    return _transaction(
        session,
        account=bank,
        category=misc,
        amount_minor=-WITHDRAWAL,
        transaction_type=kind,
        status=TransactionStatus.VALIDATED,
        operation_date=date(YEAR, 3, 10),
    )


def test_withdrawal_is_counted_once_with_cash_expense_left_out(
    session: Session,
) -> None:
    """The bank withdrawal counts; the matching cash-account expense does not."""
    bank = _account(session)
    wallet = _cash_account(session)
    misc = _expense_category(session, "category.miscellaneous")
    food = _expense_category(session)
    _bank_withdrawal(session, bank, misc, TransactionType.EXPENSE)
    _expense(session, wallet, food, -WITHDRAWAL, month=3)

    report = build_yearly_report(session, YEAR, view=ReportView.CASH)

    summary = report.summaries[0]
    assert sum(line.total_minor for line in summary.expense_lines) == -WITHDRAWAL
    assert _line_total(summary.expense_lines, misc.id) == -WITHDRAWAL
    assert _line_total(summary.expense_lines, food.id) == 0
    assert report.excluded.cash_expense == 1
    assert report.excluded.total == 1


def test_cash_account_income_is_counted(session: Session) -> None:
    """Income in a cash account counts as income."""
    wallet = _cash_account(session)
    work = _income_category(session)
    _transaction(
        session,
        account=wallet,
        category=work,
        amount_minor=INCOME_AMOUNT,
        transaction_type=TransactionType.INCOME,
        status=TransactionStatus.VALIDATED,
        operation_date=date(YEAR, 4, 1),
    )

    report = build_yearly_report(session, YEAR, view=ReportView.CASH)

    assert _line_total(report.summaries[0].income_lines, work.id) == INCOME_AMOUNT
    assert report.excluded.cash_expense == 0


def test_withdrawal_marked_as_savings_is_not_counted_as_spending(
    session: Session,
) -> None:
    """A withdrawal set to savings leaves spending empty, even with cash spend."""
    bank = _account(session)
    wallet = _cash_account(session)
    misc = _expense_category(session, "category.miscellaneous")
    food = _expense_category(session)
    _bank_withdrawal(session, bank, misc, TransactionType.SAVINGS_INVESTMENT)
    _expense(session, wallet, food, -WITHDRAWAL, month=3)

    report = build_yearly_report(session, YEAR, view=ReportView.CASH)

    summary = report.summaries[0]
    assert summary.expense_lines == ()
    assert summary.savings_total_minor == -WITHDRAWAL
    assert report.excluded.cash_expense == 1
