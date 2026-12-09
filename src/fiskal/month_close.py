"""Month close: lock a reviewed month and record reopening.

A month is identified by its first day and covers the transactions whose
``operation_date`` falls in it. Closing is manual and only allowed once the
month's review is done (no pending, unpaired movement is left). A closed month
rejects import, reclassification and internal-transfer pairing until it is
explicitly reopened. Manual entries and user-initiated template generation may
still change it, but only when the caller acknowledges every closed month
affected. Closing, reopening and every acknowledged manual change are recorded
in one event log.

The enforcement lives here and in the services that call these helpers, not in
the UI: every service that writes transactions asks :func:`closed_month_of` or
filters with :func:`outside_closed_months`.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime

from sqlalchemy import ColumnElement, and_, func, not_, or_, select, true
from sqlalchemy.orm import Session

from fiskal.db.models import ClosedMonth, MonthCloseEvent, Transaction
from fiskal.domain.enums import TransactionStatus

ACTION_CLOSED = "closed"
ACTION_REOPENED = "reopened"
ACTION_MANUAL = "manual"
_DECEMBER = 12


class MonthCloseError(Exception):
    """Raised when a month cannot be closed or reopened.

    ``key`` is the translation key of the reason, for the interface.
    """

    def __init__(self, message: str, key: str = "months.error.invalid") -> None:
        """Store the English reason and its translation key."""
        super().__init__(message)
        self.key = key


def month_start(day: date) -> date:
    """Return the first day of the month that contains ``day``."""
    return day.replace(day=1)


def next_month(month: date) -> date:
    """Return the first day of the month after ``month``."""
    if month.month == _DECEMBER:
        return date(month.year + 1, 1, 1)
    return date(month.year, month.month + 1, 1)


def closed_months(session: Session) -> set[date]:
    """Return the first day of every closed month."""
    return set(session.execute(select(ClosedMonth.month)).scalars())


def closed_months_among(session: Session, days: Iterable[date]) -> tuple[date, ...]:
    """Return the closed months that contain any of ``days``, oldest first."""
    wanted = {month_start(day) for day in days}
    if not wanted:
        return ()
    return tuple(sorted(wanted & closed_months(session)))


def closed_month_of(session: Session, days: Iterable[date]) -> date | None:
    """Return the earliest closed month that contains any of ``days``, if any."""
    closed = closed_months_among(session, days)
    return closed[0] if closed else None


def format_months(months: Iterable[date]) -> str:
    """Return ``months`` as a comma-separated ``YYYY-MM`` list."""
    return ", ".join(f"{month:%Y-%m}" for month in months)


def unacknowledged(months: Iterable[date], acknowledged: Iterable[date]) -> bool:
    """Return whether any of ``months`` is missing from ``acknowledged``."""
    covered = {month_start(month) for month in acknowledged}
    return any(month not in covered for month in months)


def record_manual_change(session: Session, months: Sequence[date]) -> None:
    """Log one acknowledged manual change to the closed ``months``.

    The caller commits it together with the change itself. Nothing is logged
    when ``months`` is empty.
    """
    if not months:
        return
    session.add(
        MonthCloseEvent(
            month=min(months),
            action=ACTION_MANUAL,
            months=format_months(sorted(months)),
            occurred_at=datetime.now(UTC),
        )
    )


def outside_closed_months(
    session: Session, column: ColumnElement[date] | None = None
) -> ColumnElement[bool]:
    """Return a condition that keeps rows whose date is not in a closed month.

    ``column`` defaults to ``Transaction.operation_date``. With no closed
    month the condition is always true.
    """
    date_column = Transaction.operation_date if column is None else column
    ranges = [
        and_(date_column >= month, date_column < next_month(month))
        for month in sorted(closed_months(session))
    ]
    if not ranges:
        return true()
    return not_(or_(*ranges))


def _require_month_start(month: date) -> None:
    if month.day != 1:
        raise MonthCloseError("a month is identified by its first day")


def pending_count(session: Session, month: date) -> int:
    """Return the pending, unpaired movements of ``month`` (the open review)."""
    return int(
        session.execute(
            select(func.count())
            .select_from(Transaction)
            .where(
                Transaction.operation_date >= month,
                Transaction.operation_date < next_month(month),
                Transaction.status == TransactionStatus.PENDING.value,
                Transaction.paired_transaction_id.is_(None),
            )
        ).scalar_one()
    )


def close_month(session: Session, month: date) -> ClosedMonth:
    """Close ``month`` by hand once its review is done.

    Refused when the month is already closed, has no movement, or still has a
    pending movement (including one held by an open transfer proposal).
    """
    _require_month_start(month)
    if session.get(ClosedMonth, month) is not None:
        raise MonthCloseError(
            "the month is already closed", "months.error.already_closed"
        )
    transactions = session.execute(
        select(func.count())
        .select_from(Transaction)
        .where(
            Transaction.operation_date >= month,
            Transaction.operation_date < next_month(month),
        )
    ).scalar_one()
    if transactions == 0:
        raise MonthCloseError(
            "the month has no movements to close", "months.error.no_movements"
        )
    if pending_count(session, month) > 0:
        raise MonthCloseError(
            "the month still has pending movements", "months.error.pending"
        )
    now = datetime.now(UTC)
    closed = ClosedMonth(month=month, closed_at=now)
    session.add(closed)
    session.add(MonthCloseEvent(month=month, action=ACTION_CLOSED, occurred_at=now))
    session.commit()
    return closed


def reopen_month(session: Session, month: date) -> MonthCloseEvent:
    """Reopen a closed month and record the reopening."""
    _require_month_start(month)
    closed = session.get(ClosedMonth, month)
    if closed is None:
        raise MonthCloseError("the month is not closed", "months.error.not_closed")
    event = MonthCloseEvent(
        month=month, action=ACTION_REOPENED, occurred_at=datetime.now(UTC)
    )
    session.delete(closed)
    session.add(event)
    session.commit()
    return event


@dataclass(frozen=True)
class MonthStatus:
    """One month with movements, as the month-close page lists it."""

    month: date
    transaction_count: int
    pending_count: int
    is_closed: bool


def list_month_statuses(session: Session) -> list[MonthStatus]:
    """Return every month that has movements or is closed, newest first."""
    closed = closed_months(session)
    totals: dict[date, int] = {}
    pending: dict[date, int] = {}
    rows = session.execute(
        select(
            Transaction.operation_date,
            Transaction.status,
            Transaction.paired_transaction_id,
        )
    ).all()
    for operation_date, status, paired_id in rows:
        month = month_start(operation_date)
        totals[month] = totals.get(month, 0) + 1
        if status == TransactionStatus.PENDING.value and paired_id is None:
            pending[month] = pending.get(month, 0) + 1
    months = set(totals) | closed
    return [
        MonthStatus(
            month=month,
            transaction_count=totals.get(month, 0),
            pending_count=pending.get(month, 0),
            is_closed=month in closed,
        )
        for month in sorted(months, reverse=True)
    ]


def list_events(session: Session, *, limit: int = 50) -> list[MonthCloseEvent]:
    """Return the most recent close, reopen and manual-change events, newest first."""
    return list(
        session.execute(
            select(MonthCloseEvent)
            .order_by(MonthCloseEvent.occurred_at.desc(), MonthCloseEvent.id)
            .limit(limit)
        ).scalars()
    )


__all__ = [
    "ACTION_CLOSED",
    "ACTION_MANUAL",
    "ACTION_REOPENED",
    "MonthCloseError",
    "MonthStatus",
    "close_month",
    "closed_month_of",
    "closed_months",
    "closed_months_among",
    "format_months",
    "list_events",
    "list_month_statuses",
    "month_start",
    "next_month",
    "outside_closed_months",
    "pending_count",
    "record_manual_change",
    "reopen_month",
    "unacknowledged",
]
