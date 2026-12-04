"""Tests for the proration arithmetic used by the reports.

All data is synthetic; no personal or bank-specific information is used.
"""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy.orm import Session

from fiskal.db.models import Category
from fiskal.domain.enums import (
    CategoryKind,
    CategoryNature,
    ProrationAnchor,
    TransactionStatus,
)
from fiskal.reports.proration import (
    Month,
    month_of,
    month_range,
    proration_months,
    shift_month,
    split_across_months,
)
from tests.support.factories import _account, _transaction


def test_split_across_months_divides_evenly() -> None:
    """A whole-cent split keeps every month equal."""
    total = 1200
    month_count = 12
    part = 100

    assert split_across_months(total, month_count) == (part,) * month_count


def test_split_across_months_distributes_remainder_to_earliest_months() -> None:
    """The remainder lands one cent at a time on the earliest months."""
    total = 1000
    month_count = 12
    base = 83
    extra = 84
    remainder = total % month_count

    parts = split_across_months(total, month_count)

    assert sum(parts) == total
    assert parts[:remainder] == (extra,) * remainder
    assert parts[remainder:] == (base,) * (month_count - remainder)


def test_split_across_months_keeps_the_sign() -> None:
    """Negative amounts split into negative parts that add back exactly."""
    total = -1000
    month_count = 12
    base = -83
    extra = -84
    remainder = abs(total) % month_count

    parts = split_across_months(total, month_count)

    assert sum(parts) == total
    assert parts[:remainder] == (extra,) * remainder
    assert parts[remainder:] == (base,) * (month_count - remainder)


def test_split_across_months_handles_zero() -> None:
    """Zero splits into zero parts."""
    amount = 0
    month_count = 5

    assert split_across_months(amount, month_count) == (0,) * month_count


def test_split_across_months_rejects_nonpositive_count() -> None:
    """A month count must be positive."""
    amount = 1000
    with pytest.raises(ValueError):
        split_across_months(amount, 0)


def test_shift_month_crosses_year_boundary() -> None:
    """Shifting across December wraps into the next year."""
    assert shift_month(Month(2024, 12), 1) == Month(2025, 1)
    assert shift_month(Month(2024, 1), -1) == Month(2023, 12)


def test_month_range_inclusive() -> None:
    """A month range includes both ends and spans a year boundary."""
    assert month_range(Month(2024, 11), Month(2025, 2)) == (
        Month(2024, 11),
        Month(2024, 12),
        Month(2025, 1),
        Month(2025, 2),
    )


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


def test_proration_months_uses_explicit_period(session: Session) -> None:
    """A complete explicit period wins over the category default."""
    account = _account(session)
    category = _category_with_default(session, default_months=6)
    txn = _transaction(
        session,
        account=account,
        category=category,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 10),
        proration_start_date=date(2024, 1, 1),
        proration_end_date=date(2024, 12, 31),
    )

    months = proration_months(txn, category)

    assert months == month_range(Month(2024, 1), Month(2024, 12))


def test_proration_months_falls_back_to_category_default(session: Session) -> None:
    """Without a period, the category default spreads from the operation month."""
    account = _account(session)
    category = _category_with_default(session, default_months=3)
    txn = _transaction(
        session,
        account=account,
        category=category,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 10),
    )

    months = proration_months(txn, category)

    assert months == (Month(2024, 3), Month(2024, 4), Month(2024, 5))


def test_proration_months_anchors_to_the_calendar_year(session: Session) -> None:
    """A calendar-year anchor starts the default spread in January."""
    account = _account(session)
    category = _category_with_default(
        session, default_months=12, anchor=ProrationAnchor.CALENDAR_YEAR
    )
    txn = _transaction(
        session,
        account=account,
        category=category,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 6, 10),
    )

    months = proration_months(txn, category)

    assert months == month_range(Month(2024, 1), Month(2024, 12))


def test_proration_months_anchor_keeps_the_category_month_count(
    session: Session,
) -> None:
    """The anchor changes the start only; the month count stays the default."""
    account = _account(session)
    category = _category_with_default(
        session, default_months=3, anchor=ProrationAnchor.CALENDAR_YEAR
    )
    txn = _transaction(
        session,
        account=account,
        category=category,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 6, 10),
    )

    months = proration_months(txn, category)

    assert months == (Month(2024, 1), Month(2024, 2), Month(2024, 3))


def test_proration_months_explicit_period_overrides_calendar_anchor(
    session: Session,
) -> None:
    """A complete explicit period wins over a calendar-year anchor."""
    account = _account(session)
    category = _category_with_default(
        session, default_months=12, anchor=ProrationAnchor.CALENDAR_YEAR
    )
    txn = _transaction(
        session,
        account=account,
        category=category,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 6, 10),
        proration_start_date=date(2024, 7, 1),
        proration_end_date=date(2024, 9, 30),
    )

    months = proration_months(txn, category)

    assert months == (Month(2024, 7), Month(2024, 8), Month(2024, 9))


def test_proration_months_partial_period_stays_whole(session: Session) -> None:
    """A half-set period counts as no period, even with a category default."""
    account = _account(session)
    category = _category_with_default(session, default_months=6)
    txn = _transaction(
        session,
        account=account,
        category=category,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 10),
        proration_start_date=date(2024, 1, 1),
    )

    assert proration_months(txn, category) is None


def test_proration_months_none_without_period_or_default(session: Session) -> None:
    """No period and no category default means the movement stays whole."""
    account = _account(session)
    category = _category_with_default(session, default_months=None)
    txn = _transaction(
        session,
        account=account,
        category=category,
        status=TransactionStatus.VALIDATED,
        operation_date=date(2024, 3, 10),
    )

    assert proration_months(txn, category) is None
    assert month_of(date(2024, 3, 10)) == Month(2024, 3)
