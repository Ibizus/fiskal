"""Tests for the manual entry service."""

from __future__ import annotations

from datetime import date
from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from fiskal.db.models import Transaction
from fiskal.domain.enums import (
    CategoryKind,
    ClassificationOrigin,
    TransactionStatus,
    TransactionType,
)
from fiskal.entries import (
    EntriesError,
    ManualEntrySpec,
    create_manual_entry,
    delete_manual_entry,
    is_fully_editable,
    list_editable_entries,
    update_imported_note,
    update_manual_entry,
)
from tests.support.factories import _account, _category, _cost_center, _transaction

EDITED_AMOUNT_MINOR = -9999


def _spec(
    account,
    category,
    *,
    amount_minor: int = -1234,
    transaction_type: TransactionType | str = TransactionType.EXPENSE,
    description: str = "Cash purchase",
    cost_center=None,
) -> ManualEntrySpec:
    return ManualEntrySpec(
        account_id=account.id,
        operation_date=date(2024, 3, 4),
        description=description,
        amount_minor=amount_minor,
        transaction_type=transaction_type,
        category_id=category.id,
        cost_center_id=cost_center.id if cost_center is not None else None,
    )


def test_create_manual_entry_is_validated(session: Session) -> None:
    """A manual entry is created validated and fully editable, with no import."""
    account = _account(session)
    category = _category(session)

    txn = create_manual_entry(session, _spec(account, category))

    assert txn.is_manual is True
    assert txn.status == TransactionStatus.VALIDATED.value
    assert txn.origin == ClassificationOrigin.MANUAL.value
    assert txn.import_id is None
    assert txn.balance_minor is None
    assert txn.normalized_description == "cash purchase"
    assert txn.identity_key.startswith("manual:")


def test_create_manual_entry_rejects_internal_transfer(session: Session) -> None:
    """Manual entries never carry the neutral transfer type."""
    account = _account(session)
    category = _category(session)

    with pytest.raises(EntriesError) as exc:
        create_manual_entry(
            session,
            _spec(
                account, category, transaction_type=TransactionType.INTERNAL_TRANSFER
            ),
        )

    assert exc.value.key == "entries.error.invalid_type"


def test_create_manual_entry_rejects_kind_mismatch(session: Session) -> None:
    """The category kind must match the chosen type."""
    account = _account(session)
    income = _category(session, key="category.income", kind=CategoryKind.INCOME)

    with pytest.raises(EntriesError) as exc:
        create_manual_entry(session, _spec(account, income))

    assert exc.value.key == "entries.error.category_kind_mismatch"


def test_create_manual_entry_rejects_missing_account(session: Session) -> None:
    """A dangling account id is refused."""
    category = _category(session)
    spec = _spec(_account(session), category)
    spec = ManualEntrySpec(
        account_id=uuid4(),
        operation_date=spec.operation_date,
        description=spec.description,
        amount_minor=spec.amount_minor,
        transaction_type=spec.transaction_type,
        category_id=spec.category_id,
        cost_center_id=spec.cost_center_id,
    )

    with pytest.raises(EntriesError) as exc:
        create_manual_entry(session, spec)

    assert exc.value.key == "entries.error.account_missing"


def test_update_manual_entry_edits_every_field(session: Session) -> None:
    """A manual entry is fully editable."""
    account = _account(session)
    category = _category(session)
    cost_center = _cost_center(session)
    other_account = _account(session, name="Other")
    other_category = _category(session, key="category.misc")
    txn = create_manual_entry(session, _spec(account, category))

    updated = update_manual_entry(
        session,
        txn.id,
        ManualEntrySpec(
            account_id=other_account.id,
            operation_date=date(2024, 5, 6),
            description="Edited purchase",
            amount_minor=EDITED_AMOUNT_MINOR,
            transaction_type=TransactionType.EXPENSE,
            category_id=other_category.id,
            cost_center_id=cost_center.id,
            note="edited",
        ),
    )

    assert updated.id == txn.id
    assert updated.account_id == other_account.id
    assert updated.operation_date == date(2024, 5, 6)
    assert updated.original_description == "Edited purchase"
    assert updated.normalized_description == "edited purchase"
    assert updated.amount_minor == EDITED_AMOUNT_MINOR
    assert updated.category_id == other_category.id
    assert updated.cost_center_id == cost_center.id
    assert updated.note == "edited"


def test_update_manual_entry_refuses_imported(session: Session) -> None:
    """Imported bank rows are immutable here (ADR 0007)."""
    account = _account(session)
    category = _category(session)
    imported = _transaction(session, account=account, category=category)

    with pytest.raises(EntriesError) as exc:
        update_manual_entry(session, imported.id, _spec(account, category))

    assert exc.value.key == "entries.error.not_editable"


def test_delete_manual_entry(session: Session) -> None:
    """A manual entry can be deleted."""
    account = _account(session)
    category = _category(session)
    txn = create_manual_entry(session, _spec(account, category))

    delete_manual_entry(session, txn.id)

    assert session.get(Transaction, txn.id) is None


def test_delete_manual_entry_refuses_imported(session: Session) -> None:
    """Imported rows are not deleted one by one here."""
    account = _account(session)
    category = _category(session)
    imported = _transaction(session, account=account, category=category)

    with pytest.raises(EntriesError) as exc:
        delete_manual_entry(session, imported.id)

    assert exc.value.key == "entries.error.not_editable"


def test_list_editable_entries_returns_manual_only(session: Session) -> None:
    """The editor list contains manual and generated rows, never imported ones."""
    account = _account(session)
    category = _category(session)
    manual = create_manual_entry(session, _spec(account, category))
    _transaction(session, account=account, category=category)

    entries = list_editable_entries(session)

    assert [entry.id for entry in entries] == [manual.id]


def test_is_fully_editable_distinguishes_manual(session: Session) -> None:
    """Only manual and generated entries are fully editable."""
    account = _account(session)
    category = _category(session)
    manual = create_manual_entry(session, _spec(account, category))
    imported = _transaction(session, account=account, category=category)

    assert is_fully_editable(manual) is True
    assert is_fully_editable(imported) is False


@pytest.mark.parametrize(
    ("transaction_type", "amount_minor", "kind", "key"),
    [
        (
            TransactionType.EXPENSE,
            1234,
            CategoryKind.EXPENSE,
            "entries.error.amount_must_be_negative",
        ),
        (
            TransactionType.EXPENSE,
            0,
            CategoryKind.EXPENSE,
            "entries.error.amount_must_be_negative",
        ),
        (
            TransactionType.INCOME,
            -1234,
            CategoryKind.INCOME,
            "entries.error.amount_must_be_positive",
        ),
        (
            TransactionType.REFUND,
            -1234,
            CategoryKind.EXPENSE,
            "entries.error.amount_must_be_positive",
        ),
    ],
)
def test_create_manual_entry_rejects_sign_mismatch(
    session: Session,
    transaction_type: TransactionType,
    amount_minor: int,
    kind: CategoryKind,
    key: str,
) -> None:
    """The amount sign must match the type, like imported movements."""
    account = _account(session)
    category = _category(session, key=f"category.{kind.value}", kind=kind)

    with pytest.raises(EntriesError) as exc:
        create_manual_entry(
            session,
            _spec(
                account,
                category,
                amount_minor=amount_minor,
                transaction_type=transaction_type,
            ),
        )

    assert exc.value.key == key
    assert session.query(Transaction).count() == 0


def test_savings_entry_accepts_either_sign(session: Session) -> None:
    """Savings and investments may move money in either direction."""
    account = _account(session)
    category = _category(session)

    for amount_minor in (-1000, 1000):
        create_manual_entry(
            session,
            _spec(
                account,
                category,
                amount_minor=amount_minor,
                transaction_type=TransactionType.SAVINGS_INVESTMENT,
            ),
        )

    assert session.query(Transaction).count() == 2  # noqa: PLR2004


def test_update_manual_entry_rejects_sign_mismatch(session: Session) -> None:
    """Editing cannot turn an expense positive."""
    account = _account(session)
    category = _category(session)
    txn = create_manual_entry(session, _spec(account, category))

    with pytest.raises(EntriesError) as exc:
        update_manual_entry(
            session, txn.id, _spec(account, category, amount_minor=1234)
        )

    assert exc.value.key == "entries.error.amount_must_be_negative"
    session.refresh(txn)
    assert txn.amount_minor == -1234  # noqa: PLR2004


def test_update_imported_note_sets_and_clears_note_only(session: Session) -> None:
    """Setting and clearing the note leaves bank data and status alone."""
    account = _account(session)
    txn = _transaction(session, account=account, status=TransactionStatus.VALIDATED)
    before = (txn.amount_minor, txn.original_description, txn.status)

    update_imported_note(session, txn.id, "  Shared dinner  ")
    assert txn.note == "Shared dinner"
    assert (txn.amount_minor, txn.original_description, txn.status) == before

    update_imported_note(session, txn.id, "   ")
    assert txn.note is None


def test_update_imported_note_refuses_manual_and_long_notes(session: Session) -> None:
    """Manual rows, overlong notes and unknown ids are refused."""
    account = _account(session)
    category = _category(session, kind=CategoryKind.EXPENSE)
    manual = create_manual_entry(session, _spec(account, category))
    with pytest.raises(EntriesError):
        update_imported_note(session, manual.id, "x")
    imported = _transaction(session, account=account)
    with pytest.raises(EntriesError):
        update_imported_note(session, imported.id, "x" * 1001)
    with pytest.raises(EntriesError):
        update_imported_note(session, uuid4(), "x")
