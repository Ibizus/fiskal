"""Possible double-charge alerts.

Two expense movements with the same normalized counterparty and exactly the
same amount, in the same account and the same calendar month, are flagged so
the user can check whether a shop or a petrol station charged twice. There is
no tolerance and no fuzzy matching: some false alerts are accepted. Internal
transfers and movements generated from recurring templates are left out.

The grouping key reuses the recurring-charge counterparty normalization. The
alert only proposes: a dismissal is stored in ``double_charge_dismissals`` by
account, counterparty, month and amount (not by movement), so it survives
re-imports. It is user data: it never changes a movement and is allowed on
closed months (ADR 0007).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from fiskal.db.models import Account, DoubleChargeDismissal, Transaction
from fiskal.domain.enums import TransactionType
from fiskal.domain.recurring_charges import normalize_counterparty


@dataclass(frozen=True)
class DoubleChargeAlert:
    """One group of identical charges. ``amount_minor`` is positive."""

    account_id: UUID
    account_name: str
    counterparty_key: str
    name: str
    currency_code: str
    month: date
    amount_minor: int
    dates: tuple[date, ...]
    dismissed: bool


_AlertKey = tuple[UUID, str, date, int]


def detect_double_charges(session: Session) -> list[DoubleChargeAlert]:
    """Return every possible double charge, newest month first."""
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
    groups: dict[_AlertKey, list[Transaction]] = {}
    names: dict[UUID, str] = {}
    for txn, account_name in rows:
        key = normalize_counterparty(txn.counterparty or txn.normalized_description)
        if not key:
            continue
        month = txn.operation_date.replace(day=1)
        names[txn.account_id] = account_name
        groups.setdefault((txn.account_id, key, month, -txn.amount_minor), []).append(
            txn
        )
    dismissed = {
        (d.account_id, d.counterparty_key, d.month, d.amount_minor)
        for d in session.execute(select(DoubleChargeDismissal)).scalars()
    }
    alerts = [
        DoubleChargeAlert(
            account_id=key[0],
            account_name=names[key[0]],
            counterparty_key=key[1],
            name=(txns[-1].counterparty or txns[-1].normalized_description).strip(),
            currency_code=txns[-1].currency_code,
            month=key[2],
            amount_minor=key[3],
            dates=tuple(t.operation_date for t in txns),
            dismissed=key in dismissed,
        )
        for key, txns in groups.items()
        if len(txns) > 1
    ]
    alerts.sort(key=lambda a: (-a.month.toordinal(), a.name, a.amount_minor))
    return alerts


def _find(session: Session, alert: DoubleChargeAlert) -> DoubleChargeDismissal | None:
    return session.execute(
        select(DoubleChargeDismissal).where(
            DoubleChargeDismissal.account_id == alert.account_id,
            DoubleChargeDismissal.counterparty_key == alert.counterparty_key,
            DoubleChargeDismissal.month == alert.month,
            DoubleChargeDismissal.amount_minor == alert.amount_minor,
        )
    ).scalar_one_or_none()


def dismiss_double_charge(session: Session, alert: DoubleChargeAlert) -> None:
    """Remember the dismissal of ``alert``; dismissing twice changes nothing."""
    if _find(session, alert) is None:
        session.add(
            DoubleChargeDismissal(
                account_id=alert.account_id,
                counterparty_key=alert.counterparty_key,
                month=alert.month,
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
