"""Recurring-charge report: proposals and confirmed recurring charges.

Movements are grouped by entry (normalized counterparty plus stable digit
words) and currency, so currencies are never mixed, and each group goes
through the pure detector in ``fiskal.domain.recurring_charges``. Only charges
are considered: movements of type expense. Internal transfers, refunds,
income, savings and the movements generated from recurring templates are left
out (a template movement is recurring by construction).

The detector only proposes. The user's confirm or dismiss decision is stored in
``recurring_charge_decisions`` keyed by entry and currency, so it survives
re-imports. An entry is the counterparty plus the stable digit words of its
description (see ``entry_keys``), so two loans that differ only by their number
decide independently; the amount is not part of it, so a price increase keeps
the decision. Decisions are user data: they never change a movement and are
allowed on closed months. A confirmed charge is listed while the detector
still finds it in the data. One entry can hold several amount clusters (before
and after a price change); they share the entry's decision.

The detector thresholds are profile settings (``profile_settings``, validated
by ``DetectionSettings``). Notices need no table of their own: a proposal
without a decision is a "new recurrence" notice, and a confirmed charge with an
increase is an "amount increase" notice until the owner acknowledges it, which
is remembered in ``profile_settings`` too. Confirming a charge acknowledges the
increases it already shows, so only later increases raise a notice.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime
from enum import StrEnum

from sqlalchemy import select
from sqlalchemy.orm import Session

from fiskal.db.models import RecurringChargeDecision, Transaction
from fiskal.domain.enums import TransactionType
from fiskal.domain.recurring_charges import (
    DEFAULT_SETTINGS,
    DetectionSettings,
    Interval,
    Occurrence,
    detect_recurrences,
    entry_keys,
    normalize_counterparty,
)
from fiskal.profile_settings import get_setting, set_setting

TOLERANCE_KEY = "recurring.amount_tolerance_percent"
MIN_OCCURRENCES_KEY = "recurring.min_occurrences"
MIN_OCCURRENCES_ANNUAL_KEY = "recurring.min_occurrences_annual"
_ACK_PREFIX = "recurring_ack:"


class Decision(StrEnum):
    """The stored decisions on a proposed recurring charge."""

    CONFIRMED = "confirmed"
    DISMISSED = "dismissed"


@dataclass(frozen=True)
class RecurringCharge:
    """One detected recurring charge, with the user's decision if any.

    Amounts are positive integer minor units. ``last_increase_*`` are ``None``
    unless an older recurring charge of the same entry, at the same
    interval and a lower amount, ended before this one started.
    """

    entry_key: str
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
    increase_notice: bool = False


def _stored_int(session: Session, key: str, default: int) -> int:
    raw = get_setting(session, key)
    try:
        return int(raw) if raw is not None else default
    except ValueError:
        return default


def load_detection_settings(session: Session) -> DetectionSettings:
    """Return the stored thresholds, with the defaults for unset or invalid values."""
    try:
        return DetectionSettings(
            _stored_int(
                session, TOLERANCE_KEY, DEFAULT_SETTINGS.amount_tolerance_percent
            ),
            _stored_int(session, MIN_OCCURRENCES_KEY, DEFAULT_SETTINGS.min_occurrences),
            _stored_int(
                session,
                MIN_OCCURRENCES_ANNUAL_KEY,
                DEFAULT_SETTINGS.min_occurrences_annual,
            ),
        )
    except ValueError:
        return DEFAULT_SETTINGS


def save_detection_settings(session: Session, settings: DetectionSettings) -> None:
    """Store the thresholds; ``settings`` is already validated by its constructor."""
    set_setting(session, TOLERANCE_KEY, str(settings.amount_tolerance_percent))
    set_setting(session, MIN_OCCURRENCES_KEY, str(settings.min_occurrences))
    set_setting(
        session, MIN_OCCURRENCES_ANNUAL_KEY, str(settings.min_occurrences_annual)
    )


def _ack_key(charge: RecurringCharge) -> str:
    """Key of the acknowledgement of this charge's current increase.

    Hashed to fit the settings key column whatever the counterparty length.
    """
    raw = "|".join(
        (
            charge.currency_code,
            charge.entry_key,
            charge.interval.value,
            str(charge.last_increase_amount_minor),
        )
    )
    return _ACK_PREFIX + hashlib.sha256(raw.encode()).hexdigest()[:40]


def acknowledge_increase(session: Session, charge: RecurringCharge) -> None:
    """Remember that the owner saw the increase shown by ``charge``."""
    if charge.last_increase_amount_minor is not None:
        set_setting(session, _ack_key(charge), "1")


def pending_proposal_count(session: Session) -> int:
    """Return how many detected charges still wait for a decision."""
    return sum(1 for c in detect_recurring_charges(session) if c.decision is None)


def _groups(session: Session) -> dict[tuple[str, str], list[Transaction]]:
    """Group the charges by (entry key, currency)."""
    by_counterparty: dict[tuple[str, str], list[Transaction]] = {}
    for txn in _charges(session):
        base = normalize_counterparty(txn.counterparty or txn.normalized_description)
        if base:
            by_counterparty.setdefault((base, txn.currency_code), []).append(txn)
    groups: dict[tuple[str, str], list[Transaction]] = {}
    for (_, currency), txns in by_counterparty.items():
        keys = entry_keys([t.counterparty or t.normalized_description for t in txns])
        for key, txn in zip(keys, txns, strict=True):
            groups.setdefault((key, currency), []).append(txn)
    return groups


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
        (row.entry_key, row.currency_code): Decision(row.decision)
        for row in session.execute(select(RecurringChargeDecision)).scalars()
    }


def detect_recurring_charges(session: Session) -> list[RecurringCharge]:
    """Return every detected recurring charge, newest last charge first.

    Charges are ordered by the date of their latest occurrence (most recent
    first), then by name and amount, so the order is stable.
    """
    groups = _groups(session)
    decisions = _decisions(session)
    settings = load_detection_settings(session)
    found: list[RecurringCharge] = []
    for key, txns in groups.items():
        by_occurrence = {(t.operation_date, -t.amount_minor): t for t in txns}
        occurrences = [Occurrence(t.operation_date, -t.amount_minor) for t in txns]
        for recurrence in detect_recurrences(occurrences, settings):
            increase = recurrence.last_increase
            # The name comes from this recurrence's own latest charge, never
            # from the group: one group can hold several loans or plans.
            latest = by_occurrence[(recurrence.last.day, recurrence.last.amount_minor)]
            name = (latest.counterparty or latest.normalized_description).strip()
            decision = decisions.get(key)
            charge = RecurringCharge(
                entry_key=key[0],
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
                decision=decision,
            )
            if decision is Decision.CONFIRMED and increase is not None:
                charge = replace(
                    charge,
                    increase_notice=get_setting(session, _ack_key(charge)) is None,
                )
            found.append(charge)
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
    entry_key: str,
    currency_code: str,
    decision: Decision,
) -> None:
    """Store (or replace) the decision for an entry and currency.

    Recording the same decision again changes nothing.
    """
    row = session.execute(
        select(RecurringChargeDecision).where(
            RecurringChargeDecision.entry_key == entry_key,
            RecurringChargeDecision.currency_code == currency_code,
        )
    ).scalar_one_or_none()
    if row is None:
        session.add(
            RecurringChargeDecision(
                entry_key=entry_key,
                currency_code=currency_code,
                decision=decision.value,
            )
        )
    elif row.decision != decision.value:
        row.decision = decision.value
        row.decided_at = datetime.now(UTC)
    session.commit()
    if decision is Decision.CONFIRMED:
        for charge in detect_recurring_charges(session):
            if (charge.entry_key, charge.currency_code) == (
                entry_key,
                currency_code,
            ):
                acknowledge_increase(session, charge)


def clear_decision(session: Session, *, entry_key: str, currency_code: str) -> None:
    """Forget the decision, so the charge is proposed again if still detected."""
    row = session.execute(
        select(RecurringChargeDecision).where(
            RecurringChargeDecision.entry_key == entry_key,
            RecurringChargeDecision.currency_code == currency_code,
        )
    ).scalar_one_or_none()
    if row is not None:
        session.delete(row)
        session.commit()
