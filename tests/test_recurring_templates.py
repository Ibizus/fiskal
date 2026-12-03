"""Tests for the recurring template service and generation."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from fiskal.db.models import RecurringTemplateMonth, Transaction
from fiskal.domain.enums import CategoryKind, TransactionStatus, TransactionType
from fiskal.entries import (
    EntriesError,
    ManualEntrySpec,
    RecurringTemplateSpec,
    create_template,
    delete_manual_entry,
    generate_missing_months,
    set_template_active,
    update_manual_entry,
    update_template,
)
from tests.support.factories import _account, _category

BASE_AMOUNT_MINOR = -3000
EDITED_AMOUNT_MINOR = -5000


def _spec(
    account,
    category,
    *,
    day: int = 5,
    start: date = date(2023, 1, 1),
    end: date | None = None,
    amount: int = BASE_AMOUNT_MINOR,
    transaction_type: TransactionType | str = TransactionType.EXPENSE,
    description: str = "Sports classes",
    cost_center=None,
) -> RecurringTemplateSpec:
    return RecurringTemplateSpec(
        account_id=account.id,
        description=description,
        amount_minor=amount,
        transaction_type=transaction_type,
        category_id=category.id,
        cost_center_id=cost_center.id if cost_center is not None else None,
        day_of_month=day,
        start_month=start,
        end_month=end,
    )


def _by_month(session: Session) -> dict[tuple[int, int], Transaction]:
    rows = session.execute(
        select(Transaction).order_by(Transaction.operation_date)
    ).scalars()
    return {(row.operation_date.year, row.operation_date.month): row for row in rows}


def test_create_template_stores_normalized_fields(session: Session) -> None:
    """A template normalizes its month boundaries and stays inactive-free."""
    account = _account(session)
    category = _category(session)

    template = create_template(
        session,
        _spec(account, category, start=date(2023, 2, 15), end=date(2023, 4, 9)),
    )

    assert template.start_month == date(2023, 2, 1)
    assert template.end_month == date(2023, 4, 1)
    assert template.is_active is True
    assert template.transaction_type == TransactionType.EXPENSE.value


def test_catch_up_generates_all_past_months(session: Session) -> None:
    """A start month in the past creates every missing month at once."""
    account = _account(session)
    category = _category(session)
    create_template(session, _spec(account, category, day=15))

    created = generate_missing_months(session, as_of=date(2023, 4, 30))

    months = _by_month(session)
    assert created == len(months)
    assert set(months) == {(2023, 1), (2023, 2), (2023, 3), (2023, 4)}
    assert {row.operation_date.day for row in months.values()} == {15}
    assert all(
        row.status == TransactionStatus.VALIDATED.value for row in months.values()
    )
    assert all(row.recurring_template_id is not None for row in months.values())


def test_generation_is_idempotent(session: Session) -> None:
    """Running catch-up twice never creates the same month twice."""
    account = _account(session)
    category = _category(session)
    create_template(session, _spec(account, category))

    first = generate_missing_months(session, as_of=date(2023, 3, 31))
    second = generate_missing_months(session, as_of=date(2023, 3, 31))
    expected = {(2023, 1), (2023, 2), (2023, 3)}

    assert first == len(expected)
    assert second == 0
    assert set(_by_month(session)) == expected


def test_day_beyond_month_length_falls_on_last_day(session: Session) -> None:
    """A day such as 31 lands on the last day of a shorter month."""
    account = _account(session)
    category = _category(session)
    create_template(session, _spec(account, category, day=31))

    generate_missing_months(session, as_of=date(2023, 2, 28))

    months = _by_month(session)
    assert months[(2023, 1)].operation_date == date(2023, 1, 31)
    assert months[(2023, 2)].operation_date == date(2023, 2, 28)


def test_end_month_bounds_generation(session: Session) -> None:
    """An optional end month stops generation after that month."""
    account = _account(session)
    category = _category(session)
    create_template(session, _spec(account, category, end=date(2023, 3, 1)))

    generate_missing_months(session, as_of=date(2023, 6, 30))

    assert set(_by_month(session)) == {(2023, 1), (2023, 2), (2023, 3)}


def test_deactivation_stops_generation(session: Session) -> None:
    """A deactivated template generates nothing and keeps nothing new."""
    account = _account(session)
    category = _category(session)
    template = create_template(session, _spec(account, category))
    generate_missing_months(session, as_of=date(2023, 1, 31))
    set_template_active(session, template.id, active=False)

    created = generate_missing_months(session, as_of=date(2023, 4, 30))

    assert created == 0
    assert len(_by_month(session)) == 1


def test_reactivation_catches_up_missing_months(session: Session) -> None:
    """Reactivating backfills months generated while the template was inactive."""
    account = _account(session)
    category = _category(session)
    template = create_template(session, _spec(account, category))
    generate_missing_months(session, as_of=date(2023, 1, 31))
    set_template_active(session, template.id, active=False)
    generate_missing_months(session, as_of=date(2023, 3, 31))
    assert len(_by_month(session)) == 1

    set_template_active(session, template.id, active=True)
    generate_missing_months(session, as_of=date(2023, 3, 31))

    assert set(_by_month(session)) == {(2023, 1), (2023, 2), (2023, 3)}


def test_edit_affects_only_future_months(session: Session) -> None:
    """Editing a template never rewrites transactions already generated."""
    account = _account(session)
    category = _category(session)
    template = create_template(session, _spec(account, category, day=5))
    generate_missing_months(session, as_of=date(2023, 2, 28))

    update_template(
        session,
        template.id,
        _spec(account, category, day=20, amount=EDITED_AMOUNT_MINOR),
    )
    generate_missing_months(session, as_of=date(2023, 4, 30))

    months = _by_month(session)
    assert months[(2023, 1)].operation_date == date(2023, 1, 5)
    assert months[(2023, 1)].amount_minor == BASE_AMOUNT_MINOR
    assert months[(2023, 2)].operation_date == date(2023, 2, 5)
    assert months[(2023, 3)].operation_date == date(2023, 3, 20)
    assert months[(2023, 3)].amount_minor == EDITED_AMOUNT_MINOR
    assert months[(2023, 4)].operation_date == date(2023, 4, 20)


def test_template_validates_day_and_end_month(session: Session) -> None:
    """Invalid day and month ranges are refused."""
    account = _account(session)
    category = _category(session)

    with pytest.raises(EntriesError) as exc:
        create_template(session, _spec(account, category, day=32))
    assert exc.value.key == "entries.error.day_invalid"

    with pytest.raises(EntriesError) as exc:
        create_template(
            session,
            _spec(account, category, start=date(2023, 4, 1), end=date(2023, 1, 1)),
        )
    assert exc.value.key == "entries.error.end_month_before_start"


def test_template_validates_category_kind(session: Session) -> None:
    """An expense category cannot back an income template."""
    account = _account(session)
    expense = _category(session)
    income = _category(session, key="category.income", kind=CategoryKind.INCOME)

    create_template(
        session,
        _spec(
            account,
            income,
            amount=5000,
            transaction_type=TransactionType.INCOME,
            description="Meal-voucher income",
        ),
    )

    with pytest.raises(EntriesError) as exc:
        create_template(
            session,
            _spec(
                account,
                expense,
                amount=5000,
                transaction_type=TransactionType.INCOME,
            ),
        )
    assert exc.value.key == "entries.error.category_kind_mismatch"


def test_deleted_generated_entry_is_not_recreated(session: Session) -> None:
    """A month whose generated entry was deleted stays deleted."""
    account = _account(session)
    category = _category(session)
    create_template(session, _spec(account, category))
    generate_missing_months(session, as_of=date(2023, 3, 31))
    delete_manual_entry(session, _by_month(session)[(2023, 2)].id)

    created = generate_missing_months(session, as_of=date(2023, 4, 30))

    assert created == 1
    assert set(_by_month(session)) == {(2023, 1), (2023, 3), (2023, 4)}


def test_generated_entry_moved_to_another_month_is_not_recreated(
    session: Session,
) -> None:
    """Editing a generated entry's date never regenerates its original month."""
    account = _account(session)
    category = _category(session)
    create_template(session, _spec(account, category))
    generate_missing_months(session, as_of=date(2023, 1, 31))
    january = _by_month(session)[(2023, 1)]
    update_manual_entry(
        session,
        january.id,
        ManualEntrySpec(
            account_id=account.id,
            operation_date=date(2023, 2, 1),
            description=january.original_description,
            amount_minor=january.amount_minor,
            transaction_type=january.transaction_type,
            category_id=category.id,
            cost_center_id=None,
        ),
    )

    created = generate_missing_months(session, as_of=date(2023, 2, 28))

    rows = session.execute(select(Transaction)).scalars().all()
    assert created == 1
    assert sorted(row.operation_date for row in rows) == [
        date(2023, 2, 1),
        date(2023, 2, 5),
    ]
    months = session.execute(select(RecurringTemplateMonth.month)).scalars().all()
    assert sorted(months) == [date(2023, 1, 1), date(2023, 2, 1)]


@pytest.mark.parametrize(
    ("transaction_type", "amount", "kind", "key"),
    [
        (
            TransactionType.EXPENSE,
            3000,
            CategoryKind.EXPENSE,
            "entries.error.amount_must_be_negative",
        ),
        (
            TransactionType.INCOME,
            -3000,
            CategoryKind.INCOME,
            "entries.error.amount_must_be_positive",
        ),
    ],
)
def test_template_rejects_sign_mismatch(
    session: Session,
    transaction_type: TransactionType,
    amount: int,
    kind: CategoryKind,
    key: str,
) -> None:
    """A template's amount sign must match its type, on create and on edit."""
    account = _account(session)
    category = _category(session, key=f"category.{kind.value}", kind=kind)

    with pytest.raises(EntriesError) as exc:
        create_template(
            session,
            _spec(account, category, amount=amount, transaction_type=transaction_type),
        )
    assert exc.value.key == key

    template = create_template(
        session,
        _spec(account, category, amount=-amount, transaction_type=transaction_type),
    )
    with pytest.raises(EntriesError) as exc:
        update_template(
            session,
            template.id,
            _spec(account, category, amount=amount, transaction_type=transaction_type),
        )
    assert exc.value.key == key
