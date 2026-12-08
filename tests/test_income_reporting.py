"""Tests for the income report helpers.

All data is synthetic; no personal or bank-specific information is used.
"""

from __future__ import annotations

from datetime import date
from functools import partial

from sqlalchemy.orm import Session

from fiskal.domain.enums import CategoryKind, TransactionStatus, TransactionType
from fiskal.reports.helpers import TransactionFilter
from fiskal.reports.income import (
    earned_income_minor,
    income_by_holder,
    income_summaries,
    labor_income_minor,
    other_inflows_minor,
    rental_income_minor,
    total_income,
    unattributed_income,
)
from tests.support.factories import (
    _account,
    _category,
    _person,
)
from tests.support.factories import _transaction as _any_transaction

_transaction = partial(_any_transaction, status=TransactionStatus.VALIDATED)


def _income_category(session: Session, *, key: str, income_source: str | None):
    return _category(
        session, key=key, kind=CategoryKind.INCOME, income_source=income_source
    )


def test_income_by_holder_groups_attributed_income(session: Session) -> None:
    """Attributed income is grouped per holder with the source split."""
    account = _account(session)
    work = _income_category(session, key="category.work", income_source="work")
    benefit = _income_category(session, key="category.benefit", income_source="benefit")
    rental = _income_category(session, key="category.rental", income_source="rental")
    other = _income_category(session, key="category.other", income_source="other")
    ada = _person(session, name="Ada")
    grace = _person(session, name="Grace")

    salary = 100_000
    bonus = 20_000
    allowance = 50_000
    rent = 30_000
    gift = 2_000
    _transaction(
        session, account=account, category=work, person=ada, amount_minor=salary
    )
    _transaction(
        session, account=account, category=work, person=ada, amount_minor=bonus
    )
    _transaction(
        session, account=account, category=benefit, person=grace, amount_minor=allowance
    )
    _transaction(
        session, account=account, category=rental, person=ada, amount_minor=rent
    )
    _transaction(
        session, account=account, category=other, person=grace, amount_minor=gift
    )

    holders = {holder.person_name: holder for holder in income_by_holder(session)}

    ada_labor = salary + bonus
    assert set(holders) == {"Ada", "Grace"}
    assert holders["Ada"].breakdown.labor_minor == ada_labor
    assert holders["Ada"].breakdown.rental_minor == rent
    assert holders["Ada"].breakdown.other_minor == 0
    assert holders["Ada"].breakdown.earned_minor == ada_labor + rent
    assert holders["Grace"].breakdown.labor_minor == allowance
    assert holders["Grace"].breakdown.other_minor == gift
    assert holders["Grace"].breakdown.earned_minor == allowance


def test_unattributed_and_total_income(session: Session) -> None:
    """Unattributed income is reported separately from the attributed total."""
    account = _account(session)
    work = _income_category(session, key="category.work", income_source="work")
    rental = _income_category(session, key="category.rental", income_source="rental")
    other = _income_category(session, key="category.other", income_source="other")
    ada = _person(session, name="Ada")

    salary = 100_000
    shared_rent = 10_000
    gift = 5_000
    _transaction(
        session, account=account, category=work, person=ada, amount_minor=salary
    )
    _transaction(session, account=account, category=rental, amount_minor=shared_rent)
    _transaction(session, account=account, category=other, amount_minor=gift)

    unattributed = unattributed_income(session)
    assert unattributed.labor_minor == 0
    assert unattributed.rental_minor == shared_rent
    assert unattributed.other_minor == gift
    assert unattributed.earned_minor == shared_rent

    total = total_income(session)
    assert total.labor_minor == salary
    assert total.rental_minor == shared_rent
    assert total.other_minor == gift
    assert total.earned_minor == salary + shared_rent


def test_scalar_helpers_match_the_breakdown(session: Session) -> None:
    """The scalar helpers return the matching breakdown fields."""
    account = _account(session)
    work = _income_category(session, key="category.work", income_source="work")
    benefit = _income_category(session, key="category.benefit", income_source="benefit")
    rental = _income_category(session, key="category.rental", income_source="rental")
    other = _income_category(session, key="category.other", income_source="other")

    wages = 70_000
    allowance = 30_000
    rent = 20_000
    gift = 7_000
    _transaction(session, account=account, category=work, amount_minor=wages)
    _transaction(session, account=account, category=benefit, amount_minor=allowance)
    _transaction(session, account=account, category=rental, amount_minor=rent)
    _transaction(session, account=account, category=other, amount_minor=gift)

    assert labor_income_minor(session) == wages + allowance
    assert rental_income_minor(session) == rent
    assert earned_income_minor(session) == wages + allowance + rent
    assert other_inflows_minor(session) == gift


def test_income_without_a_source_counts_as_other(session: Session) -> None:
    """Income whose category has no source is treated as other inflows."""
    account = _account(session)
    unsourced = _income_category(session, key="category.generic", income_source=None)

    amount = 4_000
    _transaction(session, account=account, category=unsourced, amount_minor=amount)

    breakdown = total_income(session)
    assert breakdown.labor_minor == 0
    assert breakdown.rental_minor == 0
    assert breakdown.other_minor == amount
    assert breakdown.earned_minor == 0


def test_pending_and_uncategorized_income_are_left_out(session: Session) -> None:
    """Pending or uncategorized income is left out, as in the yearly summary."""
    account = _account(session)
    work = _income_category(session, key="category.work", income_source="work")
    ada = _person(session, name="Ada")

    wages = 50_000
    _transaction(session, account=account, category=work, amount_minor=wages)
    _any_transaction(
        session, account=account, category=work, person=ada, amount_minor=7_000
    )
    _transaction(session, account=account, amount_minor=1_000)
    _transaction(session, account=account, person=ada, amount_minor=1_500)

    total = total_income(session)
    assert total.labor_minor == wages
    assert total.other_minor == 0
    assert income_by_holder(session) == []
    assert unattributed_income(session).labor_minor == wages


def test_income_is_scoped_to_the_year_and_filters(session: Session) -> None:
    """A year keeps only that year's income; the report filters apply."""
    account = _account(session)
    other_account = _account(session, name="Other")
    work = _income_category(session, key="category.work", income_source="work")

    in_year = 10_000
    earlier = 20_000
    other = 40_000
    _transaction(
        session,
        account=account,
        category=work,
        amount_minor=in_year,
        operation_date=date(2024, 3, 1),
    )
    _transaction(
        session,
        account=account,
        category=work,
        amount_minor=earlier,
        operation_date=date(2023, 3, 1),
    )
    _transaction(
        session,
        account=other_account,
        category=work,
        amount_minor=other,
        operation_date=date(2024, 6, 1),
    )

    assert total_income(session).labor_minor == in_year + earlier + other
    assert total_income(session, 2024).labor_minor == in_year + other
    only_first = TransactionFilter(account_ids=(account.id,))
    assert total_income(session, 2024, filters=only_first).labor_minor == in_year


def test_income_summaries_keep_currencies_apart(session: Session) -> None:
    """Each currency gets its own summary; amounts are never added together."""
    account = _account(session)
    work = _income_category(session, key="category.work", income_source="work")
    ada = _person(session, name="Ada")

    euros = 10_000
    dollars = 3_000
    _transaction(
        session, account=account, category=work, person=ada, amount_minor=euros
    )
    _transaction(
        session,
        account=account,
        category=work,
        amount_minor=dollars,
        currency_code="USD",
    )

    summaries = {item.currency_code: item for item in income_summaries(session)}
    assert set(summaries) == {"EUR", "USD"}
    assert [h.person_name for h in summaries["EUR"].holders] == ["Ada"]
    assert summaries["EUR"].total.labor_minor == euros
    assert summaries["USD"].holders == ()
    assert summaries["USD"].unattributed.labor_minor == dollars
    assert summaries["USD"].total.labor_minor == dollars


def test_refunds_and_transfers_are_not_income(session: Session) -> None:
    """Refunds, savings and internal transfers never count as income."""
    account = _account(session)
    work = _income_category(session, key="category.work", income_source="work")

    _transaction(
        session,
        account=account,
        category=work,
        amount_minor=1_000,
        transaction_type=TransactionType.REFUND,
    )
    _transaction(
        session,
        account=account,
        category=work,
        amount_minor=2_000,
        transaction_type=TransactionType.SAVINGS_INVESTMENT,
    )
    _transaction(
        session,
        account=account,
        category=work,
        amount_minor=3_000,
        transaction_type=TransactionType.INTERNAL_TRANSFER,
    )

    total = total_income(session)
    assert total.labor_minor == 0
    assert total.rental_minor == 0
    assert total.other_minor == 0
    assert total.earned_minor == 0
    assert income_by_holder(session) == []
    unattributed = unattributed_income(session)
    assert unattributed.labor_minor == 0
    assert unattributed.rental_minor == 0
    assert unattributed.other_minor == 0
    assert unattributed.earned_minor == 0
