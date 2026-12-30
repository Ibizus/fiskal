"""Tests for the Home quick-summary builders.

All data is synthetic; no personal or bank-specific information is used.
"""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy.orm import Session

from fiskal import i18n
from fiskal.db.models import Category
from fiskal.domain.enums import (
    CategoryKind,
    TransactionStatus,
    TransactionType,
)
from fiskal.reports.quick_summary import (
    LAST_MONTH,
    YEAR_TO_DATE,
    ExpenseSlice,
    build_pie,
    expense_slice_sets_by_category,
    expense_slice_sets_by_cost_center,
    monthly_balances,
    period_window,
)
from tests.support.factories import (
    _account,
    _category,
    _cost_center,
    _transaction,
)

TODAY = date(2026, 12, 30)
YEAR = TODAY.year
TWELVE_MONTHS = 12


@pytest.fixture(autouse=True)
def _english_locale() -> None:
    """Keep label assertions independent of other tests' locale changes."""
    i18n.set_active_locale(i18n.DEFAULT_LOCALE)
    yield
    i18n.set_active_locale(i18n.DEFAULT_LOCALE)


def _expense_category(session: Session, key: str = "category.food") -> Category:
    return _category(session, key=key, kind=CategoryKind.EXPENSE)


def _income_category(session: Session, key: str = "category.income.work") -> Category:
    return _category(session, key=key, kind=CategoryKind.INCOME, income_source="work")


def _validated(
    session: Session,
    account,
    category: Category,
    amount_minor: int,
    *,
    cost_center=None,
    operation_date: date,
    transaction_type: TransactionType,
    currency_code: str = "EUR",
):
    return _transaction(
        session,
        account=account,
        category=category,
        cost_center=cost_center,
        amount_minor=amount_minor,
        transaction_type=transaction_type,
        status=TransactionStatus.VALIDATED,
        operation_date=operation_date,
        currency_code=currency_code,
    )


def _slice_for(slices, key) -> ExpenseSlice:
    for slice_ in slices:
        if slice_.key == key:
            return slice_
    raise AssertionError(f"slice {key} not found")


def test_period_window_year_to_date() -> None:
    """Year to date runs from January 1 through the reference day."""
    window = period_window(YEAR_TO_DATE, TODAY)

    assert window.from_date == date(2026, 1, 1)
    assert window.to_date == TODAY
    assert window.reference_year == YEAR


def test_period_window_last_month_inside_the_year() -> None:
    """Last month is the previous calendar month of the same year."""
    window = period_window(LAST_MONTH, TODAY)

    assert window.from_date == date(2026, 11, 1)
    assert window.to_date == date(2026, 11, 30)
    assert window.reference_year == YEAR


def test_period_window_last_month_backs_over_new_year() -> None:
    """Last month in January is December of the previous year."""
    window = period_window(LAST_MONTH, date(2027, 1, 15))

    assert window.from_date == date(2026, 12, 1)
    assert window.to_date == date(2026, 12, 31)
    assert window.reference_year == YEAR


def test_period_window_rejects_unknown_key() -> None:
    """An unknown period key is rejected instead of guessed."""
    with pytest.raises(ValueError):
        period_window("sometimes", TODAY)


def test_category_slices_net_refunds(session: Session) -> None:
    """Refunds reduce their category's expense slice."""
    account = _account(session)
    food = _expense_category(session)
    rent = _expense_category(session, key="category.housing")
    window = period_window(YEAR_TO_DATE, TODAY)
    food_expense = -1000
    rent_expense = -500
    rent_refund = 200
    rent_net = rent_expense + rent_refund
    _validated(
        session,
        account,
        food,
        food_expense,
        operation_date=date(2026, 3, 15),
        transaction_type=TransactionType.EXPENSE,
    )
    _validated(
        session,
        account,
        rent,
        rent_expense,
        operation_date=date(2026, 6, 15),
        transaction_type=TransactionType.EXPENSE,
    )
    _validated(
        session,
        account,
        rent,
        rent_refund,
        operation_date=date(2026, 6, 20),
        transaction_type=TransactionType.REFUND,
    )

    sets = expense_slice_sets_by_category(session, window)

    assert len(sets) == 1
    (slice_set,) = sets
    assert slice_set.currency_code == "EUR"
    assert _slice_for(slice_set.slices, food.id).amount_minor == food_expense
    assert _slice_for(slice_set.slices, rent.id).amount_minor == rent_net


def test_category_slice_refunds_exceeding_expenses_stay_positive(
    session: Session,
) -> None:
    """A category with more refunds than expenses nets positive."""
    account = _account(session)
    dining = _expense_category(session, key="category.dining")
    window = period_window(YEAR_TO_DATE, TODAY)
    dining_expense = -100
    dining_refund = 300
    dining_net = dining_expense + dining_refund
    _validated(
        session,
        account,
        dining,
        dining_expense,
        operation_date=date(2026, 4, 1),
        transaction_type=TransactionType.EXPENSE,
    )
    _validated(
        session,
        account,
        dining,
        dining_refund,
        operation_date=date(2026, 4, 2),
        transaction_type=TransactionType.REFUND,
    )

    sets = expense_slice_sets_by_category(session, window)

    assert _slice_for(sets[0].slices, dining.id).amount_minor == dining_net


def test_category_slices_exclude_unrelated_movements(session: Session) -> None:
    """Pending, unclassified, internal, cash and savings rows never appear."""
    account = _account(session)
    food = _expense_category(session)
    window = period_window(YEAR_TO_DATE, TODAY)
    counted_expense = -1000
    _validated(
        session,
        account,
        food,
        counted_expense,
        operation_date=date(2026, 2, 1),
        transaction_type=TransactionType.EXPENSE,
    )
    _validated(
        session,
        account,
        food,
        -900,
        operation_date=date(2026, 2, 2),
        transaction_type=TransactionType.EXPENSE,
    ).status = TransactionStatus.PENDING.value
    session.commit()
    _validated(
        session,
        account,
        None,
        -800,
        operation_date=date(2026, 2, 3),
        transaction_type=TransactionType.EXPENSE,
    )  # unclassified
    _validated(
        session,
        account,
        food,
        -700,
        operation_date=date(2026, 2, 4),
        transaction_type=TransactionType.INTERNAL_TRANSFER,
    )
    _validated(
        session,
        account,
        food,
        -600,
        operation_date=date(2026, 2, 5),
        transaction_type=TransactionType.SAVINGS_INVESTMENT,
    )

    sets = expense_slice_sets_by_category(session, window)

    assert len(sets) == 1
    assert [slice_.amount_minor for slice_ in sets[0].slices] == [counted_expense]


def test_category_slices_keep_currencies_apart(session: Session) -> None:
    """Movements in two currencies produce two slice sets."""
    account = _account(session)
    food = _expense_category(session)
    window = period_window(YEAR_TO_DATE, TODAY)
    _validated(
        session,
        account,
        food,
        -1000,
        operation_date=date(2026, 2, 1),
        transaction_type=TransactionType.EXPENSE,
        currency_code="EUR",
    )
    _validated(
        session,
        account,
        food,
        -700,
        operation_date=date(2026, 2, 2),
        transaction_type=TransactionType.EXPENSE,
        currency_code="USD",
    )

    sets = expense_slice_sets_by_category(session, window)

    assert {slice_set.currency_code for slice_set in sets} == {"EUR", "USD"}
    assert [slice_set.currency_code for slice_set in sets] == ["EUR", "USD"]


def test_cost_center_slices_net_refunds_and_uncosted(session: Session) -> None:
    """The cost-center pie nets refunds and keeps the no-cost-center line."""
    account = _account(session)
    home = _cost_center(session, key="costcenter.household")
    car = _cost_center(session, key="costcenter.car")
    food = _expense_category(session)
    window = period_window(YEAR_TO_DATE, TODAY)
    home_expense = -1000
    car_expense = -300
    car_refund = 100
    car_net = car_expense + car_refund
    uncosted_expense = -50
    _validated(
        session,
        account,
        food,
        home_expense,
        cost_center=home,
        operation_date=date(2026, 3, 1),
        transaction_type=TransactionType.EXPENSE,
    )
    _validated(
        session,
        account,
        food,
        car_expense,
        cost_center=car,
        operation_date=date(2026, 3, 2),
        transaction_type=TransactionType.EXPENSE,
    )
    _validated(
        session,
        account,
        food,
        car_refund,
        cost_center=car,
        operation_date=date(2026, 3, 3),
        transaction_type=TransactionType.REFUND,
    )
    _validated(
        session,
        account,
        food,
        uncosted_expense,
        cost_center=None,
        operation_date=date(2026, 3, 4),
        transaction_type=TransactionType.EXPENSE,
    )

    sets = expense_slice_sets_by_cost_center(session, window)

    assert len(sets) == 1
    slices = sets[0].slices
    assert _slice_for(slices, home.id).amount_minor == home_expense
    assert _slice_for(slices, car.id).amount_minor == car_net
    uncosted = _slice_for(slices, None)
    assert uncosted.amount_minor == uncosted_expense
    assert uncosted.label == "No cost center"


def test_monthly_balances_income_minus_expenses(session: Session) -> None:
    """Balance per month is income plus the net (refund-adjusted) expense."""
    account = _account(session)
    food = _expense_category(session)
    work = _income_category(session)
    window = period_window(YEAR_TO_DATE, TODAY)
    income = 5000
    expense = -2000
    refund = 300
    net_february = expense + refund
    _validated(
        session,
        account,
        work,
        income,
        operation_date=date(2026, 1, 15),
        transaction_type=TransactionType.INCOME,
    )
    _validated(
        session,
        account,
        food,
        expense,
        operation_date=date(2026, 2, 15),
        transaction_type=TransactionType.EXPENSE,
    )
    _validated(
        session,
        account,
        food,
        refund,
        operation_date=date(2026, 2, 20),
        transaction_type=TransactionType.REFUND,
    )

    balances = monthly_balances(session, window)

    assert len(balances) == 1
    months = balances[0].months
    assert len(months) == TWELVE_MONTHS
    assert months[0] == income
    assert months[1] == net_february
    assert sum(months[2:]) == 0


def test_monthly_balances_leave_savings_and_transfers_out(session: Session) -> None:
    """Savings and internal transfers change nothing in the balance chart."""
    account = _account(session)
    food = _expense_category(session)
    window = period_window(YEAR_TO_DATE, TODAY)
    _validated(
        session,
        account,
        food,
        -500,
        operation_date=date(2026, 3, 1),
        transaction_type=TransactionType.SAVINGS_INVESTMENT,
    )
    _validated(
        session,
        account,
        food,
        -400,
        operation_date=date(2026, 3, 2),
        transaction_type=TransactionType.INTERNAL_TRANSFER,
    )

    balances = monthly_balances(session, window)

    assert len(balances) == 0
    assert expense_slice_sets_by_category(session, window) == ()


def test_monthly_balances_stop_at_the_reference_day(session: Session) -> None:
    """A movement later in the current month is in neither chart."""
    account = _account(session)
    food = _expense_category(session)
    work = _income_category(session)
    window = period_window(YEAR_TO_DATE, date(2026, 3, 5))
    counted_expense = -700
    for amount, day, category, kind in (
        (counted_expense, 5, food, TransactionType.EXPENSE),
        (-900, 20, food, TransactionType.EXPENSE),
        (5000, 28, work, TransactionType.INCOME),
    ):
        _validated(
            session,
            account,
            category,
            amount,
            operation_date=date(2026, 3, day),
            transaction_type=kind,
        )

    (balance,) = monthly_balances(session, window)
    (slice_set,) = expense_slice_sets_by_category(session, window)

    assert balance.months == (0, 0, counted_expense)
    assert [s.amount_minor for s in slice_set.slices] == [counted_expense]


def test_monthly_balances_last_month_covers_only_that_month(session: Session) -> None:
    """The last-month balance holds one month and no neighbours."""
    account = _account(session)
    work = _income_category(session)
    november_income = 2000
    for amount, month in ((1000, 10), (november_income, 11), (4000, 12)):
        _validated(
            session,
            account,
            work,
            amount,
            operation_date=date(2026, month, 1),
            transaction_type=TransactionType.INCOME,
        )

    (balance,) = monthly_balances(session, period_window(LAST_MONTH, TODAY))

    assert balance.months == (november_income,)


def test_labels_follow_the_active_locale(session: Session) -> None:
    """Pie labels use the interface language, not the CSV export's English."""
    i18n.set_active_locale("es")
    account = _account(session)
    food = _expense_category(session)
    window = period_window(YEAR_TO_DATE, TODAY)
    _validated(
        session,
        account,
        food,
        -1000,
        operation_date=date(2026, 2, 1),
        transaction_type=TransactionType.EXPENSE,
    )

    (by_category,) = expense_slice_sets_by_category(session, window)
    (by_center,) = expense_slice_sets_by_cost_center(session, window)

    assert by_category.slices[0].label == i18n.translate("category.food", "es")
    assert by_center.slices[0].label == i18n.translate("reports.no_cost_center", "es")


def test_build_pie_draws_every_net_expense() -> None:
    """Every net expense is its own slice, however small, largest first."""
    slices = (
        ExpenseSlice(key=None, label="Small", amount_minor=-1),
        ExpenseSlice(key=None, label="Large", amount_minor=-9000),
        ExpenseSlice(key=None, label="Medium", amount_minor=-100),
    )

    pie = build_pie(slices)

    assert [(s.label, s.amount_minor) for s in pie.slices] == [
        ("Large", 9000),
        ("Medium", 100),
        ("Small", 1),
    ]
    assert pie.net_refunds == ()


def test_build_pie_keeps_net_refunds_out_of_the_pie() -> None:
    """A positive net refund is noted, never drawn as a slice."""
    slices = (
        ExpenseSlice(key=None, label="Dining", amount_minor=200),
        ExpenseSlice(key=None, label="Groceries", amount_minor=-1000),
    )

    pie = build_pie(slices)

    assert [s.label for s in pie.slices] == ["Groceries"]
    assert [s.label for s in pie.net_refunds] == ["Dining"]
    assert [s.amount_minor for s in pie.net_refunds] == [200]


def test_build_pie_empty() -> None:
    """No slices produce an empty pie."""
    pie = build_pie(())

    assert pie.slices == ()
    assert pie.net_refunds == ()
