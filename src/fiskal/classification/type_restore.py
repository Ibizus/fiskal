"""Shared helper that restores a movement's type after a reset.

Three paths undo a classification and put a transaction back into the pending
queue: ``reclassify_pending``, internal-transfer ``unpair`` and the partner
release of an import revert. Each used to recompute the type from the amount
sign. That loses a kind the bank importer already knew, so they now share this
helper: the pristine ``imported_type`` wins when it is set, and the amount sign
is only the fallback for rows the importer did not type.
"""

from __future__ import annotations

from fiskal.db.models import Transaction
from fiskal.domain.enums import TransactionType


def restored_type(txn: Transaction) -> str:
    """Return the ``type`` value a reset should give ``txn``.

    The bank-provided kind is restored when present; otherwise the default
    amount-sign type is used, exactly as before the kind existed.
    """
    if txn.imported_type is not None:
        return txn.imported_type
    return (
        TransactionType.INCOME.value
        if txn.amount_minor >= 0
        else TransactionType.EXPENSE.value
    )
