"""Proration arithmetic shared by the report builders.

A prorated movement is spread evenly across the calendar months from its
proration start month through its end month inclusive in the real-cost view,
and shown whole on its operation date in the cash view. ADR 0001 requires
integer arithmetic with a deterministic distribution of the remainder, so the
monthly parts always add back to the exact original amount.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from fiskal.db.models import Category, Transaction
from fiskal.domain.enums import ProrationAnchor

MONTHS_IN_YEAR = 12


@dataclass(frozen=True, order=True)
class Month:
    """A calendar month identified by year and month (1-12)."""

    year: int
    month: int

    def __post_init__(self) -> None:
        """Reject a month number outside the calendar."""
        if not 1 <= self.month <= MONTHS_IN_YEAR:
            raise ValueError(f"invalid month: {self.month}")


def month_of(day: date) -> Month:
    """Return the month a date belongs to."""
    return Month(day.year, day.month)


def shift_month(month: Month, offset: int) -> Month:
    """Return ``month`` moved by ``offset`` whole months."""
    zero_based = month.year * 12 + (month.month - 1) + offset
    year, month_index = divmod(zero_based, 12)
    return Month(year, month_index + 1)


def month_range(start: Month, end: Month) -> tuple[Month, ...]:
    """Return every month from ``start`` through ``end`` inclusive."""
    if end < start:
        raise ValueError("proration period ends before it starts")
    months: list[Month] = []
    current = start
    while current <= end:
        months.append(current)
        current = shift_month(current, 1)
    return tuple(months)


def split_across_months(amount_minor: int, month_count: int) -> tuple[int, ...]:
    """Split ``amount_minor`` evenly across ``month_count`` months.

    The whole-cent part is spread first and the remainder is distributed one
    minor unit at a time to the earliest months, so the parts always add back
    to ``amount_minor`` exactly. The sign of ``amount_minor`` is kept on every
    part.
    """
    if month_count <= 0:
        raise ValueError("month_count must be positive")
    magnitude = abs(amount_minor)
    base, remainder = divmod(magnitude, month_count)
    parts = [base + (1 if index < remainder else 0) for index in range(month_count)]
    if amount_minor < 0:
        return tuple(-part for part in parts)
    return tuple(parts)


def proration_months(
    txn: Transaction, category: Category | None
) -> tuple[Month, ...] | None:
    """Return the months a movement is spread over, or ``None`` when whole.

    A complete explicit period (both ``proration_start_date`` and
    ``proration_end_date``) wins. Otherwise a movement with no period at all
    follows its category's ``default_proration_months``. The period starts in
    the month of its operation date when the category anchors proration to the
    payment month, or in January of the operation date's year when it anchors
    to the calendar year. A partially set period counts as no period and stays
    whole on its date, as does a movement whose category has no default.
    """
    if txn.proration_start_date is not None and txn.proration_end_date is not None:
        return month_range(
            month_of(txn.proration_start_date), month_of(txn.proration_end_date)
        )
    if (
        txn.proration_start_date is None
        and txn.proration_end_date is None
        and category is not None
        and category.default_proration_months
    ):
        if category.proration_anchor == ProrationAnchor.CALENDAR_YEAR.value:
            start = Month(txn.operation_date.year, 1)
        else:
            start = month_of(txn.operation_date)
        return month_range(
            start, shift_month(start, category.default_proration_months - 1)
        )
    return None
