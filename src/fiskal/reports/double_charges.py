"""Possible double-charge alerts.

Two expense movements with the same normalized description and exactly the
same amount, in the same account and at most ``MAX_DAYS_APART`` days apart,
are flagged so the user can check whether a shop or a petrol station charged
twice. Movements chain: a third charge within the limit of the second joins
the same alert. There is no tolerance and no fuzzy matching: some false alerts
are accepted. Charges a month apart, such as a monthly payment that drifts
around the month boundary, never match. Internal transfers and movements
generated from recurring templates are left out.

The grouping key is ``Transaction.normalized_description`` as stored. The
alert only proposes: a dismissal is stored in ``double_charge_dismissals`` by
account, description, amount and the calendar month of the alert's first
movement (stored as the first day of the month; not by movement), so it
survives re-imports. Two alerts with the same description and amount in the
same month share one dismissal. It is user data: it never changes a movement
and is allowed on closed months (ADR 0007).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from fiskal.db.models import Account, DoubleChargeDismissal, Transaction
from fiskal.domain.enums import TransactionType

MAX_DAYS_APART = 3


@dataclass(frozen=True)
class DoubleChargeMovement:
    """One suspected movement of an alert. ``amount_minor`` is positive."""

    operation_date: date
    description: str
    amount_minor: int


@dataclass(frozen=True)
class DoubleChargeAlert:
    """One group of identical charges. ``amount_minor`` is positive."""

    account_id: UUID
    account_name: str
    description_key: str
    currency_code: str
    first_date: date
    amount_minor: int
    movements: tuple[DoubleChargeMovement, ...]
    dismissed: bool


_GroupKey = tuple[UUID, str, int]


def _clusters(txns: list[Transaction]) -> list[list[Transaction]]:
    """Split date-ordered movements where the gap exceeds the limit."""
    limit = timedelta(days=MAX_DAYS_APART)
    clusters: list[list[Transaction]] = []
    for txn in txns:
        if clusters and txn.operation_date - clusters[-1][-1].operation_date <= limit:
            clusters[-1].append(txn)
        else:
            clusters.append([txn])
    return clusters


def _month(day: date) -> date:
    return day.replace(day=1)


def detect_double_charges(session: Session) -> list[DoubleChargeAlert]:
    """Return every possible double charge, newest first."""
    rows = session.execute(
        select(Transaction, Account.name)
        .join(Account, Account.id == Transaction.account_id)
        .where(
            Transaction.transaction_type == TransactionType.EXPENSE.value,
            Transaction.amount_minor < 0,
            Transaction.recurring_template_id.is_(None),
        )
        .order_by(Transaction.operation_date, Transaction.id)
    ).all()
    groups: dict[_GroupKey, list[Transaction]] = {}
    names: dict[UUID, str] = {}
    for txn, account_name in rows:
        key = txn.normalized_description
        if not key:
            continue
        names[txn.account_id] = account_name
        groups.setdefault((txn.account_id, key, -txn.amount_minor), []).append(txn)
    dismissed = {
        (d.account_id, d.description_key, d.month, d.amount_minor)
        for d in session.execute(select(DoubleChargeDismissal)).scalars()
    }
    alerts = [
        DoubleChargeAlert(
            account_id=key[0],
            account_name=names[key[0]],
            description_key=key[1],
            currency_code=cluster[-1].currency_code,
            first_date=cluster[0].operation_date,
            amount_minor=key[2],
            movements=tuple(
                DoubleChargeMovement(t.operation_date, t.original_description, key[2])
                for t in cluster
            ),
            dismissed=(key[0], key[1], _month(cluster[0].operation_date), key[2])
            in dismissed,
        )
        for key, txns in groups.items()
        for cluster in _clusters(txns)
        if len(cluster) > 1
    ]
    alerts.sort(
        key=lambda a: (-a.first_date.toordinal(), a.description_key, a.amount_minor)
    )
    return alerts


def _find(session: Session, alert: DoubleChargeAlert) -> DoubleChargeDismissal | None:
    return session.execute(
        select(DoubleChargeDismissal).where(
            DoubleChargeDismissal.account_id == alert.account_id,
            DoubleChargeDismissal.description_key == alert.description_key,
            DoubleChargeDismissal.month == _month(alert.first_date),
            DoubleChargeDismissal.amount_minor == alert.amount_minor,
        )
    ).scalar_one_or_none()


def dismiss_double_charge(session: Session, alert: DoubleChargeAlert) -> None:
    """Remember the dismissal of ``alert``; dismissing twice changes nothing."""
    if _find(session, alert) is None:
        session.add(
            DoubleChargeDismissal(
                account_id=alert.account_id,
                description_key=alert.description_key,
                month=_month(alert.first_date),
                amount_minor=alert.amount_minor,
            )
        )
        session.commit()


def clear_double_charge_dismissal(session: Session, alert: DoubleChargeAlert) -> None:
    """Forget the dismissal, so the alert is shown again if still detected."""
    row = _find(session, alert)
    if row is not None:
        session.delete(row)
        session.commit()
