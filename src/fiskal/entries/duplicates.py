"""Possible duplicate lookup for manual entries and template generation.

A possible duplicate is an existing movement in the same account with exactly
the same amount and an operation date within :data:`DUPLICATE_WINDOW_DAYS` days
of the new one. The description is deliberately not compared: the same payment
often reads differently in the bank statement and in a hand-typed entry. The
lookup only informs; it never blocks saving.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from fiskal.db.models import Transaction

DUPLICATE_WINDOW_DAYS = 3
"""Days either side of the new date that still count as a close date."""


@dataclass(frozen=True)
class DuplicateMatch:
    """A snapshot of an existing movement that may duplicate a new entry."""

    transaction_id: UUID
    operation_date: date
    description: str
    amount_minor: int


def find_possible_duplicates(
    session: Session,
    *,
    account_id: UUID,
    operation_date: date,
    amount_minor: int,
    exclude_ids: frozenset[UUID] = frozenset(),
) -> list[DuplicateMatch]:
    """Return the movements that may duplicate a new entry, oldest first.

    Matches share ``account_id`` and ``amount_minor`` exactly and fall within
    :data:`DUPLICATE_WINDOW_DAYS` days either side of ``operation_date``,
    edges included. Descriptions are ignored. ``exclude_ids`` leaves out
    movements that are not duplicates, such as the entry being edited.
    """
    window = timedelta(days=DUPLICATE_WINDOW_DAYS)
    statement = (
        select(Transaction)
        .where(
            Transaction.account_id == account_id,
            Transaction.amount_minor == amount_minor,
            Transaction.operation_date >= operation_date - window,
            Transaction.operation_date <= operation_date + window,
        )
        .order_by(Transaction.operation_date, Transaction.id)
    )
    return [
        DuplicateMatch(
            transaction_id=txn.id,
            operation_date=txn.operation_date,
            description=txn.original_description,
            amount_minor=txn.amount_minor,
        )
        for txn in session.execute(statement).scalars()
        if txn.id not in exclude_ids
    ]
