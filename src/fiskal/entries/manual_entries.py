"""Manual entry service: create, edit and delete hand-typed transactions.

Manual entries are transactions the owner types by hand for movements that do
not appear in a bank statement. They are fully editable and can be deleted.
Template-generated transactions behave like manual entries too, so the same
edit and delete paths serve both; imported bank data stays immutable (ADR 0007).
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass
from datetime import date
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from fiskal.db.models import Account, Category, CostCenter, Transaction
from fiskal.domain.enums import (
    CategoryKind,
    ClassificationOrigin,
    TransactionStatus,
    TransactionType,
)
from fiskal.entries.duplicates import DuplicateMatch, find_possible_duplicates
from fiskal.entries.errors import (
    ClosedMonthsError,
    EntriesError,
    PossibleDuplicatesError,
)
from fiskal.month_close import (
    closed_months_among,
    record_manual_change,
    unacknowledged,
)

MAX_DESCRIPTION_LENGTH = 500
MAX_NOTE_LENGTH = 1000

# Manual and template entries never pair two own accounts, so the neutral
# transfer type is not offered on their forms.
ENTRY_TYPES = (
    TransactionType.EXPENSE,
    TransactionType.INCOME,
    TransactionType.SAVINGS_INVESTMENT,
    TransactionType.REFUND,
)


@dataclass(frozen=True)
class ManualEntrySpec:
    """The editable fields of a manual entry, shared by create and update."""

    account_id: UUID
    operation_date: date
    description: str
    amount_minor: int
    transaction_type: TransactionType | str
    category_id: UUID
    cost_center_id: UUID | None
    note: str | None = None


def is_fully_editable(txn: Transaction) -> bool:
    """Return whether ``txn`` is a manual or template-generated entry.

    Imported transactions are not fully editable; only their classification
    and note may be changed through the validation queue (ADR 0007).
    """
    return txn.is_manual


def list_editable_entries(session: Session, *, limit: int = 500) -> list[Transaction]:
    """Return manual and template-generated entries, newest first."""
    statement = (
        select(Transaction)
        .where(Transaction.is_manual.is_(True))
        .order_by(Transaction.operation_date.desc(), Transaction.id.desc())
        .limit(limit)
    )
    return list(session.execute(statement).scalars())


def _coerce_type(transaction_type: TransactionType | str) -> TransactionType:
    if isinstance(transaction_type, TransactionType):
        result = transaction_type
    else:
        try:
            result = TransactionType(transaction_type)
        except ValueError as exc:
            raise EntriesError("entries.error.invalid_type") from exc
    if result not in ENTRY_TYPES:
        raise EntriesError("entries.error.invalid_type")
    return result


def clean_description(description: str, max_length: int) -> str:
    """Collapse whitespace and check the description is present and short enough."""
    cleaned = " ".join(description.split())
    if not cleaned:
        raise EntriesError("entries.error.description_required")
    if len(cleaned) > max_length:
        raise EntriesError("entries.error.description_too_long", max=max_length)
    return cleaned


def _check_amount_sign(type_enum: TransactionType, amount_minor: int) -> None:
    """Refuse an amount whose sign contradicts its type.

    Expenses are negative; income and refunds are positive, like imported
    movements. Savings and investments may go either way.
    """
    if type_enum is TransactionType.EXPENSE and amount_minor >= 0:
        raise EntriesError("entries.error.amount_must_be_negative")
    if type_enum in (TransactionType.INCOME, TransactionType.REFUND) and (
        amount_minor <= 0
    ):
        raise EntriesError("entries.error.amount_must_be_positive")


def _clean_note(note: str | None) -> str | None:
    cleaned = (note or "").strip()
    if not cleaned:
        return None
    if len(cleaned) > MAX_NOTE_LENGTH:
        raise EntriesError("entries.error.note_too_long", max=MAX_NOTE_LENGTH)
    return cleaned


def _active_account(session: Session, account_id: UUID) -> Account:
    account = session.get(Account, account_id)
    if account is None:
        raise EntriesError("entries.error.account_missing")
    if not account.is_active:
        raise EntriesError("entries.error.account_inactive")
    return account


def _check_classification(
    session: Session,
    transaction_type: TransactionType | str,
    amount_minor: int,
    category_id: UUID,
    cost_center_id: UUID | None,
) -> TransactionType:
    """Validate the type, amount sign and classification; return the type."""
    type_enum = _coerce_type(transaction_type)
    _check_amount_sign(type_enum, amount_minor)
    required_kind = (
        CategoryKind.INCOME
        if type_enum is TransactionType.INCOME
        else CategoryKind.EXPENSE
    )

    category = session.get(Category, category_id)
    if category is None:
        raise EntriesError("entries.error.category_missing")
    if not category.is_active:
        raise EntriesError("entries.error.category_inactive")
    if category.kind != required_kind.value:
        raise EntriesError("entries.error.category_kind_mismatch")

    if cost_center_id is not None:
        cost_center = session.get(CostCenter, cost_center_id)
        if cost_center is None:
            raise EntriesError("entries.error.cost_center_missing")
        if not cost_center.is_active:
            raise EntriesError("entries.error.cost_center_inactive")
    return type_enum


def acknowledge_closed_months(
    session: Session, days: Collection[date], acknowledged: Collection[date]
) -> tuple[date, ...]:
    """Return the closed months that ``days`` fall in, once all are acknowledged.

    Raise :class:`ClosedMonthsError` listing them when any is missing from
    ``acknowledged``, before anything is written.
    """
    affected = closed_months_among(session, days)
    if unacknowledged(affected, acknowledged):
        raise ClosedMonthsError(affected)
    return affected


def require_acknowledgement(
    affected: tuple[date, ...],
    duplicates: Collection[DuplicateMatch],
    *,
    acknowledged_closed_months: Collection[date],
    acknowledged_duplicates: bool,
) -> None:
    """Refuse a change whose notices are not acknowledged, before it writes.

    One error covers both notices: a :class:`PossibleDuplicatesError` when
    ``duplicates`` is not acknowledged (it also lists the closed months
    ``affected``), else a :class:`ClosedMonthsError` for closed months missing
    from ``acknowledged_closed_months``.
    """
    if duplicates and not acknowledged_duplicates:
        raise PossibleDuplicatesError(affected, tuple(duplicates))
    if unacknowledged(affected, acknowledged_closed_months):
        raise ClosedMonthsError(affected)


def create_manual_entry(
    session: Session,
    spec: ManualEntrySpec,
    *,
    acknowledged_closed_months: Collection[date] = (),
    acknowledged_duplicates: bool = False,
) -> Transaction:
    """Create a validated, fully editable manual entry.

    The entry is created validated because the owner chose the classification
    while typing it; it never enters the validation queue. An entry in a closed
    month needs that month in ``acknowledged_closed_months`` and is logged.
    Possible duplicates (same account and amount, close date) refuse the entry
    with :class:`PossibleDuplicatesError` until ``acknowledged_duplicates`` is
    set; they never block saving for good.
    """
    account = _active_account(session, spec.account_id)
    description = clean_description(spec.description, MAX_DESCRIPTION_LENGTH)
    type_enum = _check_classification(
        session,
        spec.transaction_type,
        spec.amount_minor,
        spec.category_id,
        spec.cost_center_id,
    )
    affected = closed_months_among(session, (spec.operation_date,))
    require_acknowledgement(
        affected,
        find_possible_duplicates(
            session,
            account_id=account.id,
            operation_date=spec.operation_date,
            amount_minor=spec.amount_minor,
        ),
        acknowledged_closed_months=acknowledged_closed_months,
        acknowledged_duplicates=acknowledged_duplicates,
    )
    txn = Transaction(
        account_id=account.id,
        operation_date=spec.operation_date,
        value_date=spec.operation_date,
        original_description=description,
        normalized_description=description.casefold(),
        counterparty=None,
        amount_minor=spec.amount_minor,
        balance_minor=None,
        currency_code=account.currency_code,
        transaction_type=type_enum.value,
        cost_center_id=spec.cost_center_id,
        category_id=spec.category_id,
        origin=ClassificationOrigin.MANUAL.value,
        status=TransactionStatus.VALIDATED.value,
        note=_clean_note(spec.note),
        is_manual=True,
        identity_key=f"manual:{uuid4()}",
    )
    session.add(txn)
    record_manual_change(session, affected)
    session.commit()
    return txn


def update_manual_entry(
    session: Session,
    transaction_id: UUID,
    spec: ManualEntrySpec,
    *,
    acknowledged_closed_months: Collection[date] = (),
) -> Transaction:
    """Replace the editable fields of a manual or generated entry.

    Imported transactions are refused. A generated entry keeps its template
    link and ``origin``, so it stays part of the template's history; only its
    editable fields change. When the old or the new date is in a closed month,
    every such month must be in ``acknowledged_closed_months``; the change is
    then logged.
    """
    txn = session.get(Transaction, transaction_id)
    if txn is None:
        raise EntriesError("entries.error.not_found")
    if not is_fully_editable(txn):
        raise EntriesError("entries.error.not_editable")
    affected = acknowledge_closed_months(
        session, (txn.operation_date, spec.operation_date), acknowledged_closed_months
    )
    account = _active_account(session, spec.account_id)
    description = clean_description(spec.description, MAX_DESCRIPTION_LENGTH)
    type_enum = _check_classification(
        session,
        spec.transaction_type,
        spec.amount_minor,
        spec.category_id,
        spec.cost_center_id,
    )

    txn.account_id = account.id
    txn.operation_date = spec.operation_date
    txn.value_date = spec.operation_date
    txn.original_description = description
    txn.normalized_description = description.casefold()
    txn.amount_minor = spec.amount_minor
    txn.currency_code = account.currency_code
    txn.transaction_type = type_enum.value
    txn.cost_center_id = spec.cost_center_id
    txn.category_id = spec.category_id
    txn.note = _clean_note(spec.note)
    record_manual_change(session, affected)
    session.commit()
    return txn


def delete_manual_entry(
    session: Session,
    transaction_id: UUID,
    *,
    acknowledged_closed_months: Collection[date] = (),
) -> Transaction:
    """Delete a manual or template-generated entry.

    Imported transactions are refused: they are reverted with their import,
    not deleted one by one here. An entry in a closed month needs that month
    in ``acknowledged_closed_months`` and the deletion is logged.
    """
    txn = session.get(Transaction, transaction_id)
    if txn is None:
        raise EntriesError("entries.error.not_found")
    if not is_fully_editable(txn):
        raise EntriesError("entries.error.not_editable")
    affected = acknowledge_closed_months(
        session, (txn.operation_date,), acknowledged_closed_months
    )
    session.delete(txn)
    record_manual_change(session, affected)
    session.commit()
    return txn
