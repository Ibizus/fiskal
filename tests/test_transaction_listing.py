"""Tests for the filtered transaction listing and totals service."""

from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from fiskal.db.models import Category
from fiskal.domain.enums import (
    CategoryKind,
    CategoryNature,
    TransactionStatus,
    TransactionType,
)
from fiskal.reports.helpers import (
    TransactionFilter,
    date_range_shortcut,
    list_transactions,
    transaction_totals,
)
from tests.support.factories import (
    _account,
    _bulk_transactions,
    _category,
    _cost_center,
    _transaction,
)


def test_list_transactions_filters_by_account(session: Session) -> None:
    """Only the chosen account's transactions are returned."""
    first = _account(session, name="First")
    second = _account(session, name="Second")
    _transaction(session, account=first, description="first movement")
    _transaction(session, account=second, description="second movement")

    result = list_transactions(session, TransactionFilter(account_ids=(first.id,)))

    assert [txn.account_id for txn in result] == [first.id]
    assert len(result) == 1


def test_list_transactions_filters_by_several_accounts(session: Session) -> None:
    """Several accounts combine as OR inside the account filter."""
    first = _account(session, name="First")
    second = _account(session, name="Second")
    third = _account(session, name="Third")
    _transaction(session, account=first, description="first movement")
    _transaction(session, account=second, description="second movement")
    _transaction(session, account=third, description="third movement")

    result = list_transactions(
        session, TransactionFilter(account_ids=(first.id, second.id))
    )

    assert {txn.original_description for txn in result} == {
        "first movement",
        "second movement",
    }


def test_list_transactions_filters_by_type_status_and_query(session: Session) -> None:
    """Type, status and text filters combine."""
    account = _account(session)
    food = _category(session, key="category.food")
    pending = _transaction(session, account=account, description="grocery store")
    _transaction(
        session,
        account=account,
        description="cash withdrawal",
        status=TransactionStatus.VALIDATED,
        category=food,
        transaction_type=TransactionType.EXPENSE,
    )

    result = list_transactions(
        session,
        TransactionFilter(
            transaction_type=TransactionType.EXPENSE.value,
            status=TransactionStatus.PENDING.value,
            query="grocery",
        ),
    )

    assert [txn.id for txn in result] == [pending.id]


def test_list_transactions_returns_newest_first(session: Session) -> None:
    """Rows are ordered newest first."""
    account = _account(session)
    older = _transaction(session, account=account, day=1, description="older")
    newer = _transaction(session, account=account, day=28, description="newer")

    result = list_transactions(session)

    assert [txn.id for txn in result] == [newer.id, older.id]


def _fixed_category(session: Session, key: str) -> Category:
    category = Category(
        name_key=key,
        kind=CategoryKind.EXPENSE.value,
        nature=CategoryNature.FIXED.value,
    )
    session.add(category)
    session.commit()
    return category


def test_list_transactions_filters_by_category_and_cost_center(
    session: Session,
) -> None:
    """Category and cost center filters accept several values and combine."""
    account = _account(session)
    food = _category(session, key="category.food")
    other = _category(session, key="category.other")
    home = _cost_center(session, key="costcenter.household")
    car = _cost_center(session, key="costcenter.other")
    _transaction(
        session, account=account, description="a", category=food, cost_center=home
    )
    _transaction(
        session, account=account, description="b", category=food, cost_center=car
    )
    _transaction(
        session, account=account, description="c", category=other, cost_center=home
    )
    _transaction(
        session, account=account, description="d", category=other, cost_center=car
    )

    by_category = list_transactions(
        session, TransactionFilter(category_ids=(food.id, other.id))
    )
    by_center = list_transactions(
        session, TransactionFilter(cost_center_ids=(home.id, car.id))
    )
    both = list_transactions(
        session,
        TransactionFilter(category_ids=(food.id,), cost_center_ids=(home.id,)),
    )

    assert {t.original_description for t in by_category} == {"a", "b", "c", "d"}
    assert {t.original_description for t in by_center} == {"a", "b", "c", "d"}
    assert [t.original_description for t in both] == ["a"]


def test_list_transactions_filters_by_nature(session: Session) -> None:
    """Fixed/variable derives from the category; unclassified rows never match."""
    account = _account(session)
    rent = _fixed_category(session, "category.rent")
    food = _category(session, key="category.food")
    _transaction(session, account=account, description="rent", category=rent)
    _transaction(session, account=account, description="food", category=food)
    _transaction(session, account=account, description="none")

    fixed = list_transactions(session, TransactionFilter(nature="fixed"))
    variable = list_transactions(session, TransactionFilter(nature="variable"))
    combined = list_transactions(
        session, TransactionFilter(nature="fixed", query="food")
    )

    assert [t.original_description for t in fixed] == ["rent"]
    assert [t.original_description for t in variable] == ["food"]
    assert combined == []


def test_list_transactions_filters_by_income_source(session: Session) -> None:
    """The income source filter spans every category with the same source."""
    account = _account(session)
    rent_one = _category(
        session, key="category.rent1", kind=CategoryKind.INCOME, income_source="rental"
    )
    rent_two = _category(
        session, key="category.rent2", kind=CategoryKind.INCOME, income_source="rental"
    )
    work = _category(
        session, key="category.work", kind=CategoryKind.INCOME, income_source="work"
    )
    _transaction(
        session,
        account=account,
        description="rent one",
        category=rent_one,
        amount_minor=1_000,
    )
    _transaction(
        session,
        account=account,
        description="rent two",
        category=rent_two,
        amount_minor=2_000,
    )
    _transaction(
        session,
        account=account,
        description="salary",
        category=work,
        amount_minor=3_000,
    )

    rental = list_transactions(session, TransactionFilter(income_source="rental"))
    work_only = list_transactions(session, TransactionFilter(income_source="work"))

    assert {t.original_description for t in rental} == {"rent one", "rent two"}
    assert [t.original_description for t in work_only] == ["salary"]


def test_list_transactions_unclassified_needs_empty_catalog_filters(
    session: Session,
) -> None:
    """Unclassified movements match only while category and cost center are empty."""
    account = _account(session)
    food = _category(session, key="category.food")
    home = _cost_center(session, key="costcenter.household")
    _transaction(session, account=account, description="none")
    _transaction(
        session, account=account, description="food", category=food, cost_center=home
    )
    _transaction(
        session, account=account, description="pending default", cost_center=home
    )

    all_rows = list_transactions(session)
    by_category = list_transactions(session, TransactionFilter(category_ids=(food.id,)))
    by_center = list_transactions(
        session, TransactionFilter(cost_center_ids=(home.id,))
    )

    assert {t.original_description for t in all_rows} == {
        "none",
        "food",
        "pending default",
    }
    assert [t.original_description for t in by_category] == ["food"]
    assert [t.original_description for t in by_center] == ["food"]


def test_list_transactions_filters_by_operation_date_inclusive(
    session: Session,
) -> None:
    """The operation date range includes both bounds."""
    account = _account(session)
    _transaction(session, account=account, day=1, description="first")
    _transaction(session, account=account, day=15, description="middle")
    _transaction(session, account=account, day=31, description="last")

    from_mid = list_transactions(
        session, TransactionFilter(operation_date_from=date(2024, 1, 15))
    )
    to_mid = list_transactions(
        session, TransactionFilter(operation_date_to=date(2024, 1, 15))
    )
    exact = list_transactions(
        session,
        TransactionFilter(
            operation_date_from=date(2024, 1, 15),
            operation_date_to=date(2024, 1, 15),
        ),
    )

    assert {t.original_description for t in from_mid} == {"middle", "last"}
    assert {t.original_description for t in to_mid} == {"first", "middle"}
    assert [t.original_description for t in exact] == ["middle"]


def test_date_range_shortcuts_at_month_and_year_boundaries() -> None:
    """Shortcuts return inclusive ranges, including year and leap-month edges."""
    assert date_range_shortcut("this_month", date(2024, 2, 15)) == (
        date(2024, 2, 1),
        date(2024, 2, 29),
    )
    assert date_range_shortcut("last_month", date(2024, 1, 15)) == (
        date(2023, 12, 1),
        date(2023, 12, 31),
    )
    assert date_range_shortcut("last_month", date(2024, 3, 1)) == (
        date(2024, 2, 1),
        date(2024, 2, 29),
    )
    assert date_range_shortcut("this_year", date(2024, 6, 1)) == (
        date(2024, 1, 1),
        date(2024, 12, 31),
    )
    assert date_range_shortcut("last_year", date(2024, 6, 1)) == (
        date(2023, 1, 1),
        date(2023, 12, 31),
    )


def test_transaction_totals_matches_income_and_expense_semantics(
    session: Session,
) -> None:
    """Income, expenses and balance reuse the documented income/expense split."""
    account = _account(session)
    work = _category(
        session, key="category.work", kind=CategoryKind.INCOME, income_source="work"
    )
    food = _category(session, key="category.food")
    salary = 5_000
    groceries = -1_000
    coffee = -500
    refund = 200
    savings = -9_000
    created = [
        _transaction(session, account=account, category=work, amount_minor=salary),
        _transaction(session, account=account, category=food, amount_minor=groceries),
        _transaction(session, account=account, category=food, amount_minor=coffee),
        _transaction(
            session,
            account=account,
            category=food,
            amount_minor=refund,
            transaction_type=TransactionType.REFUND,
        ),
        _transaction(
            session,
            account=account,
            amount_minor=savings,
            transaction_type=TransactionType.SAVINGS_INVESTMENT,
        ),
    ]

    totals = transaction_totals(session)

    assert totals.count == len(created)
    assert totals.income_minor == salary
    assert totals.expense_minor == groceries + coffee + refund
    assert totals.refund_minor == refund
    assert totals.refund_count == 1
    assert totals.has_refunds
    assert totals.balance_minor == salary + groceries + coffee + refund


def test_transaction_totals_refund_filter_reports_raw_net(session: Session) -> None:
    """A refund-only filter keeps the raw signed net in expenses and balance."""
    account = _account(session)
    refund = 1_607_46
    _transaction(
        session,
        account=account,
        category=_category(session, key="category.food"),
        amount_minor=refund,
        transaction_type=TransactionType.REFUND,
    )

    totals = transaction_totals(
        session,
        TransactionFilter(transaction_type=TransactionType.REFUND.value),
    )

    assert totals.count == 1
    assert totals.income_minor == 0
    assert totals.refund_minor == refund
    assert totals.refund_count == 1
    assert totals.has_refunds
    assert totals.expense_minor == refund
    assert totals.balance_minor == refund


def test_transaction_totals_without_refunds_have_zero_refund_total(
    session: Session,
) -> None:
    """Without refunds the separate refund total is zero and absent."""
    account = _account(session)
    expense = -1_000
    _transaction(session, account=account, amount_minor=expense)

    totals = transaction_totals(session)

    assert totals.refund_minor == 0
    assert totals.refund_count == 0
    assert not totals.has_refunds
    assert totals.expense_minor == expense
    assert totals.balance_minor == expense


def test_transaction_totals_covers_more_rows_than_the_display_cap(
    session: Session,
) -> None:
    """Totals are computed over the whole filtered set, beyond the 500-row list."""
    account = _account(session)
    expense_count = 600
    income_count = 10
    display_cap = 500
    _bulk_transactions(
        session,
        account=account,
        description="expense",
        count=expense_count,
        amount_minor=-1_000,
    )
    _bulk_transactions(
        session,
        account=account,
        description="income",
        count=income_count,
        amount_minor=2_000,
    )

    totals = transaction_totals(session)
    listed = list_transactions(session, limit=display_cap)

    assert totals.count == expense_count + income_count
    assert totals.income_minor == income_count * 2_000
    assert totals.expense_minor == expense_count * -1_000
    assert totals.balance_minor == income_count * 2_000 + expense_count * -1_000
    assert len(listed) == display_cap
