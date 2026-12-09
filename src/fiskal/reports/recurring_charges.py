"""Recurring-charge report: proposals and confirmed recurring charges.

Movements are grouped by normalized counterparty (and currency, so currencies
are never mixed) and each group goes through the pure detector in
``fiskal.domain.recurring_charges``. Only charges are considered: movements of
type expense. Internal transfers, refunds, income, savings and the movements
generated from recurring templates are left out (a template movement is
recurring by construction).

The detector only proposes. The user's confirm or dismiss decision is stored in
``recurring_charge_decisions`` keyed by counterparty and currency, so it
survives re-imports. Decisions are user data: they never change a movement and
are allowed on closed months. A confirmed charge is listed while the detector
still finds it in the data. One counterparty can hold several recurring charges
(one per amount cluster); they share the counterparty's decision.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from fiskal.db.models import RecurringChargeDecision, Transaction
from fiskal.domain.enums import TransactionType
from fiskal.domain.recurring_charges import (
    Interval,
    Occurrence,
    detect_recurrences,
    normalize_counterparty,
)


class Decision(StrEnum):
    """The stored decisions on a proposed recurring charge."""

    CONFIRMED = "confirmed"
    DISMISSED = "dismissed"


@dataclass(frozen=True)
class RecurringCharge:
    """One detected recurring charge, with the user's decision if any.

    Amounts are positive integer minor units. ``last_increase_*`` are ``None``
    unless an older recurring charge of the same counterparty, at the same
    interval and a lower amount, ended before this one started.
    """

    counterparty_key: str
    name: str
    currency_code: str
    interval: Interval
    occurrence_count: int
    first_date: date
    last_date: date
    last_amount_minor: int
    last_increase_date: date | None
    last_increase_amount_minor: int | None
    previous_amount_minor: int | None
    decision: Decision | None


def _group_key(txn: Transaction) -> tuple[str, str] | None:
    key = normalize_counterparty(txn.counterparty or txn.normalized_description)
    return (key, txn.currency_code) if key else None


def _charges(session: Session) -> list[Transaction]:
    return list(
        session.execute(
            select(Transaction)
            .where(
                Transaction.transaction_type == TransactionType.EXPENSE.value,
                Transaction.amount_minor < 0,
                Transaction.recurring_template_id.is_(None),
            )
            .order_by(Transaction.operation_date, Transaction.id)
        ).scalars()
    )


def _decisions(session: Session) -> dict[tuple[str, str], Decision]:
    return {
        (row.counterparty_key, row.currency_code): Decision(row.decision)
        for row in session.execute(select(RecurringChargeDecision)).scalars()
    }


def detect_recurring_charges(session: Session) -> list[RecurringCharge]:
    """Return every detected recurring charge, newest last charge first.

    Charges are ordered by the date of their latest occurrence (most recent
    first), then by name and amount, so the order is stable.
    """
    groups: dict[tuple[str, str], list[Transaction]] = {}
    for txn in _charges(session):
        key = _group_key(txn)
        if key is not None:
            groups.setdefault(key, []).append(txn)
    decisions = _decisions(session)
    found: list[RecurringCharge] = []
    for key, txns in groups.items():
        latest = txns[-1]
        name = (latest.counterparty or latest.normalized_description).strip()
        occurrences = [Occurrence(t.operation_date, -t.amount_minor) for t in txns]
        for recurrence in detect_recurrences(occurrences):
            increase = recurrence.last_increase
            found.append(
                RecurringCharge(
                    counterparty_key=key[0],
                    name=name,
                    currency_code=key[1],
                    interval=recurrence.interval,
                    occurrence_count=len(recurrence.occurrences),
                    first_date=recurrence.occurrences[0].day,
                    last_date=recurrence.last.day,
                    last_amount_minor=recurrence.last.amount_minor,
                    last_increase_date=increase.day if increase else None,
                    last_increase_amount_minor=(
                        increase.amount_minor if increase else None
                    ),
                    previous_amount_minor=recurrence.previous_amount_minor,
                    decision=decisions.get(key),
                )
            )
    found.sort(
        key=lambda item: (
            -item.last_date.toordinal(),
            item.name,
            item.last_amount_minor,
        )
    )
    return found


def record_decision(
    session: Session,
    *,
    counterparty_key: str,
    currency_code: str,
    decision: Decision,
) -> None:
    """Store (or replace) the decision for a counterparty and currency.

    Recording the same decision again changes nothing.
    """
    row = session.execute(
        select(RecurringChargeDecision).where(
            RecurringChargeDecision.counterparty_key == counterparty_key,
            RecurringChargeDecision.currency_code == currency_code,
        )
    ).scalar_one_or_none()
    if row is None:
        session.add(
            RecurringChargeDecision(
                counterparty_key=counterparty_key,
                currency_code=currency_code,
                decision=decision.value,
            )
        )
    elif row.decision != decision.value:
        row.decision = decision.value
        row.decided_at = datetime.now(UTC)
    session.commit()


def clear_decision(
    session: Session, *, counterparty_key: str, currency_code: str
) -> None:
    """Forget the decision, so the charge is proposed again if still detected."""
    row = session.execute(
        select(RecurringChargeDecision).where(
            RecurringChargeDecision.counterparty_key == counterparty_key,
            RecurringChargeDecision.currency_code == currency_code,
        )
    ).scalar_one_or_none()
    if row is not None:
        session.delete(row)
        session.commit()
