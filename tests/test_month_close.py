"""Tests for month close and its enforcement across the services."""

from __future__ import annotations

from datetime import date

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from fiskal.classification import (
    GroupClassification,
    GroupKey,
    RuleSpec,
    classify_pending,
    confirm_group,
    confirm_pair,
    create_rule,
    find_proposals_for_transaction_ids,
    reclassify_pending,
    reject_pair,
    return_to_queue,
    undo_guided_action,
    unpair,
    validate_transaction,
)
from fiskal.classification.engine import (
    apply_reapply_validated,
    preview_reapply_validated,
)
from fiskal.classification.validation_service import (
    ValidationError,
    validate_pending_in_bulk,
)
from fiskal.db.models import ClosedMonth, MonthCloseEvent, Transaction
from fiskal.domain.enums import (
    CategoryKind,
    ClassificationOrigin,
    GroupDirection,
    TransactionStatus,
    TransactionType,
)
from fiskal.domain.transfer_pairing import PairingError
from fiskal.entries import (
    EntriesError,
    ManualEntrySpec,
    create_manual_entry,
    delete_manual_entry,
    update_manual_entry,
)
from fiskal.importers.base import (
    ImportedTransaction,
    Importer,
    ImporterError,
    ImportRevertError,
    ParsedStatement,
)
from fiskal.importers.service import import_statement, revert_import
from fiskal.month_close import (
    MonthCloseError,
    close_month,
    closed_months,
    list_events,
    list_month_statuses,
    reopen_month,
)
from tests.support.factories import _account, _category, _cost_center, _transaction

GROUP_SIZE = 2
JAN = date(2024, 1, 1)
FEB = date(2024, 2, 1)
_RULE_DEFAULTS = {
    "person_id": None,
    "amount_min_minor": None,
    "amount_max_minor": None,
    "day_of_month_min": None,
    "day_of_month_max": None,
    "is_active": True,
}


def _validated(session: Session, account, **kwargs) -> Transaction:
    category = _category(session, key=f"category.c{len(kwargs)}{id(kwargs)}")
    return _transaction(
        session,
        account=account,
        status=TransactionStatus.VALIDATED,
        category=category,
        **kwargs,
    )


def test_close_requires_review_done(session: Session) -> None:
    """A month with a pending movement cannot be closed."""
    account = _account(session)
    _transaction(session, account=account, day=10)
    with pytest.raises(MonthCloseError, match="pending"):
        close_month(session, JAN)
    assert closed_months(session) == set()


def test_close_refuses_empty_and_non_first_day(session: Session) -> None:
    """Only months with movements, identified by their first day, close."""
    with pytest.raises(MonthCloseError, match="no movements"):
        close_month(session, JAN)
    with pytest.raises(MonthCloseError, match="first day"):
        close_month(session, date(2024, 1, 15))


def test_close_and_reopen_are_recorded(session: Session) -> None:
    """Closing then reopening leaves both events and clears the closed state."""
    account = _account(session)
    _validated(session, account, day=10)
    close_month(session, JAN)
    assert closed_months(session) == {JAN}
    with pytest.raises(MonthCloseError, match="already closed"):
        close_month(session, JAN)

    reopen_month(session, JAN)
    assert closed_months(session) == set()
    assert session.execute(select(ClosedMonth)).first() is None
    actions = {event.action for event in list_events(session)}
    assert actions == {"closed", "reopened"}
    assert session.execute(select(MonthCloseEvent)).scalars().all()
    with pytest.raises(MonthCloseError, match="not closed"):
        reopen_month(session, JAN)


def test_month_statuses(session: Session) -> None:
    """The overview lists months with counts and closed state, newest first."""
    account = _account(session)
    _validated(session, account, day=10)
    _transaction(session, account=account, operation_date=date(2024, 2, 3))
    close_month(session, JAN)
    statuses = list_month_statuses(session)
    assert [
        (s.month, s.transaction_count, s.pending_count, s.is_closed) for s in statuses
    ] == [
        (FEB, 1, 1, False),
        (JAN, 1, 0, True),
    ]


def test_validation_refuses_closed_month(session: Session) -> None:
    """A row in a closed month cannot be validated, corrected or sent back."""
    account = _account(session)
    category = _category(session)
    rule_row = _transaction(
        session,
        account=account,
        status=TransactionStatus.VALIDATED,
        category=category,
        origin=ClassificationOrigin.RULE,
    )
    rule_row.validated_by_rule = True
    session.commit()
    close_month(session, JAN)
    with pytest.raises(ValidationError, match="closed"):
        return_to_queue(session, rule_row.id)
    with pytest.raises(ValidationError, match="closed"):
        validate_transaction(
            session,
            rule_row.id,
            transaction_type=TransactionType.EXPENSE,
            category_id=category.id,
            cost_center_id=None,
            person_id=None,
        )
    reopen_month(session, JAN)
    return_to_queue(session, rule_row.id)


def test_bulk_validation_skips_closed_month(session: Session) -> None:
    """Bulk validation never touches rows in a closed month."""
    account = _account(session)
    category = _category(session)
    pending = _transaction(session, account=account, day=5)
    pending.status = TransactionStatus.PENDING.value
    # Close by writing the row directly: the review gate is tested elsewhere.
    session.add(ClosedMonth(month=JAN))
    session.commit()
    validated = validate_pending_in_bulk(
        session,
        [pending.id],
        transaction_type=TransactionType.EXPENSE,
        category_id=category.id,
        cost_center_id=None,
        person_id=None,
    )
    assert validated == 0
    session.refresh(pending)
    assert pending.status == TransactionStatus.PENDING.value


def test_reclassification_skips_closed_month(session: Session) -> None:
    """Rule changes do not reset or classify rows in a closed month."""
    account = _account(session)
    category = _category(session)
    cost_center = _cost_center(session)
    jan_row = _transaction(session, account=account, description="grocery", day=5)
    feb_row = _transaction(
        session,
        account=account,
        description="grocery",
        operation_date=date(2024, 2, 5),
    )
    session.add(ClosedMonth(month=JAN))
    session.commit()
    create_rule(
        session,
        RuleSpec(
            priority=1,
            mode="contains",
            pattern="grocery",
            transaction_type=TransactionType.EXPENSE,
            category_id=category.id,
            cost_center_id=cost_center.id,
            **_RULE_DEFAULTS,
        ),
    )
    classify_pending(session)
    reclassify_pending(session)
    session.refresh(jan_row)
    session.refresh(feb_row)
    assert jan_row.category_id is None
    assert jan_row.status == TransactionStatus.PENDING.value
    assert feb_row.status == TransactionStatus.VALIDATED.value


def test_reapply_skips_closed_month(session: Session) -> None:
    """The explicit reapply over validated history ignores closed months."""
    account = _account(session)
    old = _category(session, key="category.old")
    new = _category(session, key="category.new")
    row = _transaction(
        session,
        account=account,
        description="grocery",
        status=TransactionStatus.VALIDATED,
        category=old,
    )
    session.add(ClosedMonth(month=JAN))
    session.commit()
    create_rule(
        session,
        RuleSpec(
            priority=1,
            mode="contains",
            pattern="grocery",
            transaction_type=TransactionType.EXPENSE,
            category_id=new.id,
            cost_center_id=None,
            **_RULE_DEFAULTS,
        ),
    )
    assert preview_reapply_validated(session) == []
    reopen_month(session, JAN)
    changes = preview_reapply_validated(session)
    assert len(changes) == 1
    session.add(ClosedMonth(month=JAN))
    session.commit()
    apply_reapply_validated(session, changes)
    session.refresh(row)
    assert row.category_id == old.id


class _FakeImporter(Importer):
    """Importer returning fixed movements, for service tests."""

    identity_fields = ("operation_date",)
    match_fields = ("operation_date", "amount_minor", "balance_minor")

    def __init__(self, days: list[date]) -> None:
        self._days = days

    def parse(self, content: bytes) -> ParsedStatement:
        return ParsedStatement(
            account_hint=None,
            transactions=tuple(
                ImportedTransaction(
                    operation_date=day,
                    value_date=day,
                    original_description=f"shop {index}",
                    normalized_description=f"shop {index}",
                    counterparty=None,
                    amount_minor=-100,
                    balance_minor=1000 - 100 * index,
                    identity_key=f"{day}-{index}",
                    truncated=False,
                )
                for index, day in enumerate(self._days)
            ),
        )


def test_import_into_closed_month_is_rejected_until_reopened(session: Session) -> None:
    """An import with a new movement in a closed month writes nothing."""
    account = _account(session)
    _validated(session, account, day=10)
    close_month(session, JAN)
    importer = _FakeImporter([date(2024, 1, 20)])
    with pytest.raises(ImporterError, match="closed month 2024-01"):
        import_statement(session, importer, account, "a.xls", b"x")
    assert session.execute(select(Transaction)).scalars().all().__len__() == 1

    reopen_month(session, JAN)
    result = import_statement(session, importer, account, "a.xls", b"x")
    assert result.summary.new_count == 1


def test_revert_import_in_closed_month_is_rejected(session: Session) -> None:
    """An import with a movement in a closed month cannot be reverted."""
    account = _account(session)
    result = import_statement(
        session, _FakeImporter([date(2024, 1, 20)]), account, "a.xls", b"x"
    )
    session.add(ClosedMonth(month=JAN))
    session.commit()
    with pytest.raises(ImportRevertError, match="closed month"):
        revert_import(session, result.import_id)


def test_manual_entries_refuse_closed_month(session: Session) -> None:
    """Create, update and delete refuse a closed month, old or new date."""
    account = _account(session)
    category = _category(session, kind=CategoryKind.EXPENSE)
    spec = ManualEntrySpec(
        account_id=account.id,
        operation_date=date(2024, 1, 4),
        description="Cash",
        amount_minor=-500,
        transaction_type=TransactionType.EXPENSE,
        category_id=category.id,
        cost_center_id=None,
    )
    entry = create_manual_entry(session, spec)
    close_month(session, JAN)
    with pytest.raises(EntriesError) as created:
        create_manual_entry(session, spec)
    assert created.value.key == "entries.error.month_closed"
    assert "2024-01" in created.value.message("en")
    with pytest.raises(EntriesError):
        update_manual_entry(session, entry.id, spec)
    with pytest.raises(EntriesError):
        delete_manual_entry(session, entry.id)

    reopen_month(session, JAN)
    moved = ManualEntrySpec(**{**spec.__dict__, "operation_date": date(2024, 2, 4)})
    update_manual_entry(session, entry.id, moved)
    close_month(session, FEB)
    with pytest.raises(EntriesError):
        update_manual_entry(session, entry.id, spec)


def _pair_rows(session: Session, day_a: date, day_b: date):
    account_a = _account(session, name="A")
    account_b = _account(session, name="B")
    left = _transaction(
        session, account=account_a, amount_minor=-5000, operation_date=day_a
    )
    right = _transaction(
        session, account=account_b, amount_minor=5000, operation_date=day_b
    )
    return left, right


def test_pairing_does_not_propose_closed_month(session: Session) -> None:
    """Closed-month rows are neither sources nor candidates of a proposal."""
    left, right = _pair_rows(session, date(2024, 1, 31), date(2024, 2, 1))
    assert find_proposals_for_transaction_ids(session, [left.id])
    session.add(ClosedMonth(month=JAN))
    session.commit()
    assert find_proposals_for_transaction_ids(session, [left.id]) == []
    assert find_proposals_for_transaction_ids(session, [right.id]) == []


def test_pairs_touching_closed_month_cannot_be_confirmed_or_undone(
    session: Session,
) -> None:
    """A pair with one side in a closed month is frozen in both directions."""
    left, right = _pair_rows(session, date(2024, 1, 31), date(2024, 2, 1))
    session.add(ClosedMonth(month=FEB))
    session.commit()
    with pytest.raises(PairingError, match="closed"):
        confirm_pair(session, left.id, right.id)
    with pytest.raises(PairingError, match="closed"):
        reject_pair(session, left.id, right.id)

    session.execute(select(ClosedMonth)).scalars().all()
    for closed in session.execute(select(ClosedMonth)).scalars().all():
        session.delete(closed)
    session.commit()
    confirm_pair(session, left.id, right.id)

    session.add(ClosedMonth(month=JAN))
    session.commit()
    with pytest.raises(PairingError, match="closed"):
        unpair(session, left.id, right.id)
    session.refresh(left)
    assert left.paired_transaction_id == right.id


def test_guided_undo_skips_closed_month(session: Session) -> None:
    """Undoing a guided action does not return rows of a closed month."""
    account = _account(session)
    category = _category(session)
    _transaction(session, account=account, description="gym", day=5)
    _transaction(session, account=account, description="gym", day=6)
    outcome = confirm_group(
        session,
        GroupKey("gym", GroupDirection.EXPENSE),
        GroupClassification(
            transaction_type=TransactionType.EXPENSE,
            category_id=category.id,
            cost_center_id=None,
            person_id=None,
        ),
    )
    session.add(ClosedMonth(month=JAN))
    session.commit()
    undone = undo_guided_action(session, outcome.action.id)
    assert undone.returned_count == 0
    assert undone.skipped_count == GROUP_SIZE
