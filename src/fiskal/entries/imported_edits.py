"""Note editing for imported bank movements.

ADR 0007: imported dates, amount, description and balance never change; only
classification and the note are editable. Classification of imported rows goes
through the validation service; this module owns the note, which stays editable
whatever the row's status.
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy.orm import Session

from fiskal.db.models import Transaction
from fiskal.entries.errors import EntriesError
from fiskal.entries.manual_entries import _clean_note


def update_imported_note(
    session: Session, transaction_id: UUID, note: str | None
) -> Transaction:
    """Set or clear the note of an imported movement.

    Nothing but ``note`` is touched, so the row's status, classification and
    bank data stay as they were. Manual entries are refused: they are edited as
    a whole through ``update_manual_entry``.
    """
    txn = session.get(Transaction, transaction_id)
    if txn is None:
        raise EntriesError("entries.error.not_found")
    if txn.is_manual:
        raise EntriesError("entries.error.not_imported")
    txn.note = _clean_note(note)
    session.commit()
    return txn
