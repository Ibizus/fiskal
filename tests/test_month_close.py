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
    undo_guided_rows,
    unpair,
    validate_transaction,
)
from fiskal.classification.engine import (
    apply_reapply_validated,
    preview_reapply_validated,
)
from fiskal.classification.guided_actions import GuidedError
from fiskal.classification.validation_service import (
    ValidationError,
    validate_pending_in_bulk,
)
from fiskal.db.models import (
    ClosedMonth,
    GuidedAction,
    MonthCloseEvent,
    RecurringTemplate,
    RecurringTemplateMonth,
    Rule,
    Transaction,
)
from fiskal.domain.enums import (
    CategoryKind,
    ClassificationOrigin,
    GroupDirection,
    TransactionStatus,
    TransactionType,
)
from fiskal.domain.transfer_pairing import PairingError
from fiskal.entries import (
    ClosedMonthsError,
    ManualEntrySpec,
    RecurringTemplateSpec,
    create_manual_entry,
    create_template,
    delete_manual_entry,
    generate_missing_months,
    set_template_active,
    update_manual_entry,
    update_template,
)
from fiskal.i18n import translate
from fiskal.importers.base import (
    ClosedMonthImportError,
    ClosedMonthRevertError,
    ImportedTransaction,
    Importer,
    ImporterError,
    ImportRevertError,
    ParsedStatement,
)
from fiskal.importers.service import import_statement, revert_import
from fiskal.month_close import (
    ACTION_MANUAL,
    MonthCloseError,
    close_month,
    closed_months,
    format_months,
    list_events,
    list_month_statuses,
    reopen_month,
)
from tests.support.factories import _account, _category, _cost_center, _transaction

GROUP_SIZE = 2
JAN = date(2024, 1, 1)
FEB = date(2024, 2, 1)
MAR = date(2024, 3, 1)
ENTRY_AMOUNT = -500
EDITED_AMOUNT = -700
TEMPLATE_AMOUNT = -3000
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
            acknowledged_validated=True,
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
    with pytest.raises(ImporterError, match="closed months 2024-01") as raised:
        import_statement(session, importer, account, "a.xls", b"x")
    assert isinstance(raised.value, ClosedMonthImportError)
    assert raised.value.months == (JAN,)
    assert session.execute(select(Transaction)).scalars().all().__len__() == 1

    reopen_month(session, JAN)
    result = import_statement(session, importer, account, "a.xls", b"x")
    assert result.summary.new_count == 1


def test_import_refusal_names_every_closed_month(session: Session) -> None:
    """A statement touching several closed months is refused naming all of them."""
    account = _account(session)
    session.add_all([ClosedMonth(month=JAN), ClosedMonth(month=FEB)])
    session.commit()
    importer = _FakeImporter([date(2024, 1, 20), date(2024, 2, 5)])
    with pytest.raises(ClosedMonthImportError) as raised:
        import_statement(session, importer, account, "a.xls", b"x")
    assert raised.value.months == (JAN, FEB)
    assert "2024-01, 2024-02" in str(raised.value)


def test_revert_import_in_closed_month_is_rejected(session: Session) -> None:
    """An import with a movement in a closed month cannot be reverted."""
    account = _account(session)
    result = import_statement(
        session, _FakeImporter([date(2024, 1, 20)]), account, "a.xls", b"x"
    )
    session.add(ClosedMonth(month=JAN))
    session.commit()
    with pytest.raises(ImportRevertError, match="closed month") as raised:
        revert_import(session, result.import_id)
    assert isinstance(raised.value, ClosedMonthRevertError)
    assert raised.value.month == JAN


def _entry_spec(session: Session, day: date) -> ManualEntrySpec:
    account = _account(session)
    category = _category(session, kind=CategoryKind.EXPENSE)
    return ManualEntrySpec(
        account_id=account.id,
        operation_date=day,
        description="Cash",
        amount_minor=ENTRY_AMOUNT,
        transaction_type=TransactionType.EXPENSE,
        category_id=category.id,
        cost_center_id=None,
    )


def _manual_events(session: Session) -> list[MonthCloseEvent]:
    return list(
        session.execute(
            select(MonthCloseEvent).where(MonthCloseEvent.action == ACTION_MANUAL)
        ).scalars()
    )


def test_manual_entry_in_closed_month_needs_acknowledgement(session: Session) -> None:
    """Create, update and delete in a closed month are refused unless acknowledged."""
    spec = _entry_spec(session, date(2024, 1, 4))
    entry = create_manual_entry(session, spec)
    close_month(session, JAN)

    with pytest.raises(ClosedMonthsError) as created:
        create_manual_entry(session, spec, acknowledged_duplicates=True)
    assert created.value.months == (JAN,)
    assert "2024-01" in created.value.message("en")
    with pytest.raises(ClosedMonthsError):
        create_manual_entry(
            session,
            spec,
            acknowledged_closed_months=(FEB,),
            acknowledged_duplicates=True,
        )
    edited = ManualEntrySpec(**{**spec.__dict__, "amount_minor": EDITED_AMOUNT})
    with pytest.raises(ClosedMonthsError):
        update_manual_entry(session, entry.id, edited)
    with pytest.raises(ClosedMonthsError):
        delete_manual_entry(session, entry.id)
    session.refresh(entry)
    assert entry.amount_minor == ENTRY_AMOUNT
    assert session.execute(select(Transaction)).scalars().all() == [entry]
    assert _manual_events(session) == []

    second = create_manual_entry(
        session, spec, acknowledged_closed_months=(JAN,), acknowledged_duplicates=True
    )
    update_manual_entry(session, entry.id, edited, acknowledged_closed_months=(JAN,))
    delete_manual_entry(session, second.id, acknowledged_closed_months=(JAN,))
    session.refresh(entry)
    assert entry.amount_minor == EDITED_AMOUNT
    events = _manual_events(session)
    assert [(event.month, event.months) for event in events] == [
        (JAN, "2024-01"),
        (JAN, "2024-01"),
        (JAN, "2024-01"),
    ]


def test_moving_an_entry_needs_every_closed_month_acknowledged(
    session: Session,
) -> None:
    """Moving an entry between two closed months needs both, logged once."""
    spec = _entry_spec(session, date(2024, 1, 4))
    entry = create_manual_entry(session, spec)
    session.add_all([ClosedMonth(month=JAN), ClosedMonth(month=FEB)])
    session.commit()
    moved = ManualEntrySpec(**{**spec.__dict__, "operation_date": date(2024, 2, 4)})

    with pytest.raises(ClosedMonthsError) as refused:
        update_manual_entry(session, entry.id, moved, acknowledged_closed_months=(JAN,))
    assert refused.value.months == (JAN, FEB)
    session.refresh(entry)
    assert entry.operation_date == date(2024, 1, 4)

    update_manual_entry(session, entry.id, moved, acknowledged_closed_months=(JAN, FEB))
    session.refresh(entry)
    assert entry.operation_date == date(2024, 2, 4)
    assert [(e.month, e.months) for e in _manual_events(session)] == [
        (JAN, "2024-01, 2024-02")
    ]


def test_manual_entry_in_open_month_is_not_logged(session: Session) -> None:
    """An ordinary manual entry needs no acknowledgement and leaves no event."""
    spec = _entry_spec(session, date(2024, 1, 4))
    entry = create_manual_entry(session, spec)
    update_manual_entry(session, entry.id, spec)
    delete_manual_entry(session, entry.id)
    assert list_events(session) == []


def _template_spec(session: Session, start: date) -> RecurringTemplateSpec:
    account = _account(session)
    category = _category(session, kind=CategoryKind.EXPENSE)
    return RecurringTemplateSpec(
        account_id=account.id,
        description="Lessons",
        amount_minor=TEMPLATE_AMOUNT,
        transaction_type=TransactionType.EXPENSE.value,
        category_id=category.id,
        cost_center_id=None,
        day_of_month=5,
        start_month=start,
        end_month=None,
    )


def _template_months(session: Session) -> list[date]:
    return sorted(session.execute(select(RecurringTemplateMonth.month)).scalars().all())


def test_automatic_generation_skips_closed_month_and_backfills(
    session: Session,
) -> None:
    """The start-up run leaves a closed month empty and fills it after reopening."""
    template = create_template(session, _template_spec(session, JAN), as_of=MAR)
    session.add(ClosedMonth(month=FEB))
    session.commit()

    assert generate_missing_months(session, as_of=MAR) == GROUP_SIZE
    assert _template_months(session) == [JAN, MAR]
    assert list_events(session) == []

    session.delete(session.get(ClosedMonth, FEB))
    session.commit()
    assert generate_missing_months(session, templates=[template], as_of=MAR) == 1
    assert _template_months(session) == [JAN, FEB, MAR]


def test_template_creation_over_closed_months_is_one_acknowledged_operation(
    session: Session,
) -> None:
    """Creating a template over closed months needs them all; it logs once."""
    spec = _template_spec(session, JAN)
    session.add_all([ClosedMonth(month=JAN), ClosedMonth(month=FEB)])
    session.commit()

    with pytest.raises(ClosedMonthsError) as refused:
        create_template(session, spec, acknowledged_closed_months=(JAN,), as_of=MAR)
    assert refused.value.months == (JAN, FEB)
    assert session.execute(select(RecurringTemplate)).first() is None

    acknowledged = (JAN, FEB)
    template = create_template(
        session, spec, acknowledged_closed_months=acknowledged, as_of=MAR
    )
    created = generate_missing_months(
        session,
        templates=[template],
        as_of=MAR,
        acknowledged_closed_months=acknowledged,
    )
    assert created == GROUP_SIZE + 1
    assert _template_months(session) == [JAN, FEB, MAR]
    assert [(e.month, e.months) for e in _manual_events(session)] == [
        (JAN, "2024-01, 2024-02")
    ]


def test_user_generation_without_acknowledgement_writes_nothing(
    session: Session,
) -> None:
    """A user-initiated run reaching an unacknowledged closed month is refused."""
    template = create_template(session, _template_spec(session, JAN), as_of=JAN)
    session.add(ClosedMonth(month=FEB))
    session.commit()
    with pytest.raises(ClosedMonthsError):
        generate_missing_months(
            session, templates=[template], as_of=MAR, acknowledged_closed_months=()
        )
    session.rollback()
    assert _template_months(session) == []


def test_template_edit_and_reactivation_need_acknowledgement(
    session: Session,
) -> None:
    """Editing or reactivating a template that would fill a closed month asks first."""
    spec = _template_spec(session, JAN)
    template = create_template(session, spec, as_of=JAN)
    generate_missing_months(session, as_of=JAN)
    session.add(ClosedMonth(month=FEB))
    session.commit()
    edited = RecurringTemplateSpec(**{**spec.__dict__, "amount_minor": -4000})

    with pytest.raises(ClosedMonthsError):
        update_template(session, template.id, edited, as_of=MAR)
    session.refresh(template)
    assert template.amount_minor == TEMPLATE_AMOUNT
    update_template(
        session, template.id, edited, acknowledged_closed_months=(FEB,), as_of=MAR
    )

    set_template_active(session, template.id, active=False)
    with pytest.raises(ClosedMonthsError):
        set_template_active(session, template.id, active=True, as_of=MAR)
    session.refresh(template)
    assert template.is_active is False
    set_template_active(
        session,
        template.id,
        active=True,
        acknowledged_closed_months=(FEB,),
        as_of=MAR,
    )
    assert template.is_active is True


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


def _confirm_gym_group(session: Session):
    account = _account(session)
    category = _category(session)
    jan_row = _transaction(session, account=account, description="gym", day=5)
    feb_row = _transaction(
        session,
        account=account,
        description="gym",
        operation_date=date(2024, 2, 6),
    )
    outcome = confirm_group(
        session,
        GroupKey("gym", GroupDirection.EXPENSE),
        GroupClassification(
            transaction_type=TransactionType.EXPENSE,
            category_id=category.id,
            cost_center_id=None,
            person_id=None,
        ),
        create_rule=True,
    )
    return outcome, jan_row, feb_row


def test_guided_undo_touching_closed_month_is_refused_whole(session: Session) -> None:
    """Undoing an action with a row in a closed month changes nothing at all."""
    outcome, jan_row, feb_row = _confirm_gym_group(session)
    assert outcome.rule is not None
    session.add(ClosedMonth(month=JAN))
    session.commit()

    with pytest.raises(GuidedError, match=r"closed months 2024-01.*reopen"):
        undo_guided_action(session, outcome.action.id)
    session.expire_all()
    assert session.get(GuidedAction, outcome.action.id).undone_at is None
    assert session.get(Rule, outcome.rule.id).is_active is True
    for row in (jan_row, feb_row):
        assert session.get(Transaction, row.id).status == (
            TransactionStatus.VALIDATED.value
        )

    session.delete(session.get(ClosedMonth, JAN))
    session.commit()
    undone = undo_guided_action(session, outcome.action.id)
    assert undone.returned_count == GROUP_SIZE


def test_guided_row_undo_touching_closed_month_is_refused_whole(
    session: Session,
) -> None:
    """Returning single rows is refused when any of them is in a closed month."""
    outcome, jan_row, feb_row = _confirm_gym_group(session)
    session.add(ClosedMonth(month=JAN))
    session.commit()

    with pytest.raises(GuidedError, match="2024-01"):
        undo_guided_rows(session, [feb_row.id, jan_row.id])
    session.expire_all()
    assert session.get(Transaction, feb_row.id).status == (
        TransactionStatus.VALIDATED.value
    )
    assert undo_guided_rows(session, [feb_row.id]).returned_count == 1


def test_guided_undo_refused_when_rule_cascade_reaches_closed_month(
    session: Session,
) -> None:
    """A movement the action's rule validated in a closed month blocks the undo."""
    account = _account(session)
    category = _category(session)
    jan_row = _transaction(session, account=account, description="gym", day=5)
    outcome = confirm_group(
        session,
        GroupKey("gym", GroupDirection.EXPENSE),
        GroupClassification(
            transaction_type=TransactionType.EXPENSE,
            category_id=category.id,
            cost_center_id=None,
            person_id=None,
        ),
        create_rule=True,
    )
    assert outcome.rule is not None
    feb_row = _transaction(
        session,
        account=account,
        description="gym",
        operation_date=date(2024, 2, 6),
    )
    classify_pending(session)
    session.refresh(feb_row)
    assert feb_row.validated_by_rule is True
    assert feb_row.rule_id == outcome.rule.id
    assert feb_row.guided_action_id is None
    close_month(session, FEB)

    with pytest.raises(GuidedError, match=r"closed months 2024-02.*reopen"):
        undo_guided_action(session, outcome.action.id)
    session.expire_all()
    assert session.get(GuidedAction, outcome.action.id).undone_at is None
    assert session.get(Rule, outcome.rule.id).is_active is True
    for row in (jan_row, feb_row):
        current = session.get(Transaction, row.id)
        assert current.status == TransactionStatus.VALIDATED.value
    assert session.get(Transaction, jan_row.id).guided_action_id == (outcome.action.id)
    assert session.get(Transaction, feb_row.id).validated_by_rule is True

    reopen_month(session, FEB)
    undone = undo_guided_action(session, outcome.action.id)
    assert undone.returned_count == 1
    assert undone.skipped_count == 0
    assert session.get(Transaction, feb_row.id).status == (
        TransactionStatus.PENDING.value
    )


def test_closed_month_import_refusal_is_translated() -> None:
    """The refusal has a catalog text in every language naming the month."""
    for locale in ("en", "es"):
        text = translate("import.error.month_closed", locale)
        assert "2024-01" in text.format(months=format_months([JAN]))
    assert translate("import.error.month_closed", "es") != translate(
        "import.error.month_closed", "en"
    )


def test_closed_month_revert_refusal_is_translated() -> None:
    """The revert refusal has a catalog text in every language naming the month."""
    for locale in ("en", "es"):
        text = translate("import.error.revert_month_closed", locale)
        assert "2024-01" in text.format(month=format_months([JAN]))
    assert translate("import.error.revert_month_closed", "es") != translate(
        "import.error.revert_month_closed", "en"
    )
