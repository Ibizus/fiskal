"""Tests for the validated-history layer and its suggestions."""

from __future__ import annotations

from uuid import uuid4

import pytest
from sqlalchemy.orm import Session

from fiskal.classification import (
    RuleSpec,
    classify_pending,
    create_rule,
    suggest_from_history,
)
from fiskal.domain.enums import (
    CategoryKind,
    ClassificationOrigin,
    TransactionStatus,
    TransactionType,
)
from tests.support.factories import _account, _category, _cost_center, _transaction

FOOD_VISITS = 3


def test_history_single_outcome_classifies(session: Session) -> None:
    """A counterparty validated only one way is proposed with origin history."""
    account = _account(session)
    category = _category(session)
    cost_center = _cost_center(session)
    _transaction(
        session,
        account=account,
        counterparty="Fresh Market",
        status=TransactionStatus.VALIDATED,
        origin=ClassificationOrigin.HISTORY,
        category=category,
        cost_center=cost_center,
        transaction_type=TransactionType.EXPENSE,
    )
    pending = _transaction(session, account=account, counterparty="Fresh Market")

    result = classify_pending(session)

    session.refresh(pending)
    assert result.classified_by_history == 1
    assert pending.category_id == category.id
    assert pending.cost_center_id == cost_center.id
    assert pending.origin == ClassificationOrigin.HISTORY.value


@pytest.mark.parametrize("direction", [1, -1])
def test_history_only_learns_from_the_same_direction(
    session: Session, direction: int
) -> None:
    """Validated movements on the other side of the books propose nothing."""
    account = _account(session)
    category = _category(session)
    _transaction(
        session,
        account=account,
        status=TransactionStatus.VALIDATED,
        category=category,
        amount_minor=-1000 * direction,
        transaction_type=(
            TransactionType.EXPENSE if direction > 0 else TransactionType.REFUND
        ),
    )
    pending = _transaction(session, account=account, amount_minor=700 * direction)
    kind = pending.transaction_type

    result = classify_pending(session)

    session.refresh(pending)
    assert result.classified_by_history == 0
    assert pending.category_id is None
    assert pending.transaction_type == kind
    assert suggest_from_history(session, pending.id) is None


def test_history_classifies_each_direction_on_its_own(session: Session) -> None:
    """A validated refund does not make the purchase history ambiguous."""
    account = _account(session)
    category = _category(session)
    cost_center = _cost_center(session)
    for amount, kind in (
        (-1000, TransactionType.EXPENSE),
        (1000, TransactionType.REFUND),
        (1100, TransactionType.REFUND),
    ):
        _transaction(
            session,
            account=account,
            status=TransactionStatus.VALIDATED,
            category=category,
            cost_center=cost_center,
            amount_minor=amount,
            transaction_type=kind,
        )
    purchase = _transaction(session, account=account, amount_minor=-2000)
    refund = _transaction(
        session,
        account=account,
        amount_minor=700,
        transaction_type=TransactionType.REFUND,
        imported_type=TransactionType.REFUND,
    )

    result = classify_pending(session)

    assert result.classified_by_history == len([purchase, refund])
    for txn, kind in (
        (purchase, TransactionType.EXPENSE),
        (refund, TransactionType.REFUND),
    ):
        session.refresh(txn)
        assert txn.transaction_type == kind.value
        assert txn.category_id == category.id
        assert txn.cost_center_id == cost_center.id
        assert txn.origin == ClassificationOrigin.HISTORY.value


def test_history_skips_income_outcome_for_imported_refund(session: Session) -> None:
    """An income category is never applied to, or suggested for, a refund."""
    account = _account(session)
    category = _category(session, key="category.other", kind=CategoryKind.INCOME)
    _transaction(
        session,
        account=account,
        status=TransactionStatus.VALIDATED,
        category=category,
        amount_minor=1000,
    )
    refund = _transaction(
        session,
        account=account,
        amount_minor=1000,
        transaction_type=TransactionType.REFUND,
        imported_type=TransactionType.REFUND,
    )

    result = classify_pending(session)

    session.refresh(refund)
    assert result.classified_by_history == 0
    assert refund.category_id is None
    assert refund.transaction_type == TransactionType.REFUND.value
    assert suggest_from_history(session, refund.id) is None


def test_history_suggestion_keeps_imported_type(session: Session) -> None:
    """Only outcomes of the bank kind are suggested, even if others lead."""
    account = _account(session)
    food = _category(session, key="category.food")
    misc = _category(session, key="category.misc")
    other = _category(session, key="category.other", kind=CategoryKind.INCOME)
    cost_center = _cost_center(session)
    for category, kind, center in (
        (food, TransactionType.REFUND, cost_center),
        (food, TransactionType.REFUND, cost_center),
        (misc, TransactionType.REFUND, None),
        (other, TransactionType.INCOME, None),
        (other, TransactionType.INCOME, None),
        (other, TransactionType.INCOME, None),
    ):
        _transaction(
            session,
            account=account,
            status=TransactionStatus.VALIDATED,
            category=category,
            cost_center=center,
            amount_minor=1000,
            transaction_type=kind,
        )
    refund = _transaction(
        session,
        account=account,
        amount_minor=1000,
        transaction_type=TransactionType.REFUND,
        imported_type=TransactionType.REFUND,
    )

    classify_pending(session)
    suggestion = suggest_from_history(session, refund.id)

    assert suggestion is not None
    assert [
        (item.transaction_type, item.category_id, item.cost_center_id, item.count)
        for item in (suggestion.preselected, *suggestion.alternatives)
    ] == [
        (TransactionType.REFUND, food.id, cost_center.id, 2),
        (TransactionType.REFUND, misc.id, None, 1),
    ]


def test_history_several_outcomes_stays_unclassified(session: Session) -> None:
    """Several validated outcomes leave the transaction in the queue."""
    account = _account(session)
    food = _category(session, key="category.food")
    misc = _category(session, key="category.misc")
    _transaction(
        session,
        account=account,
        counterparty="Fresh Market",
        status=TransactionStatus.VALIDATED,
        category=food,
        transaction_type=TransactionType.EXPENSE,
    )
    _transaction(
        session,
        account=account,
        counterparty="Fresh Market",
        status=TransactionStatus.VALIDATED,
        category=misc,
        transaction_type=TransactionType.EXPENSE,
    )
    pending = _transaction(session, account=account, counterparty="Fresh Market")

    result = classify_pending(session)

    session.refresh(pending)
    assert pending.category_id is None
    assert result.classified_by_history == 0
    assert result.unclassified == 1
    suggestion = suggest_from_history(session, pending.id)
    assert suggestion is not None
    assert suggestion.transaction_id == pending.id
    assert {suggestion.preselected.category_id} | {
        alt.category_id for alt in suggestion.alternatives
    } == {food.id, misc.id}


def test_history_most_frequent_outcome_is_suggested(session: Session) -> None:
    """The most frequent validated outcome is preselected, with alternatives."""
    account = _account(session)
    food = _category(session, key="category.food")
    misc = _category(session, key="category.misc")
    for _ in range(FOOD_VISITS):
        _transaction(
            session,
            account=account,
            counterparty="Fresh Market",
            status=TransactionStatus.VALIDATED,
            category=food,
            transaction_type=TransactionType.EXPENSE,
        )
    _transaction(
        session,
        account=account,
        counterparty="Fresh Market",
        status=TransactionStatus.VALIDATED,
        category=misc,
        transaction_type=TransactionType.EXPENSE,
    )
    pending = _transaction(session, account=account, counterparty="Fresh Market")

    classify_pending(session)
    suggestion = suggest_from_history(session, pending.id)

    assert suggestion is not None
    assert suggestion.counterparty == "Fresh Market"
    assert suggestion.preselected.category_id == food.id
    assert suggestion.preselected.count == FOOD_VISITS
    assert suggestion.preselected.transaction_type == TransactionType.EXPENSE
    assert [(alt.category_id, alt.count) for alt in suggestion.alternatives] == [
        (misc.id, 1)
    ]


def test_history_suggestion_survives_rule_changes(session: Session) -> None:
    """The suggestion is recomputed after a rule change reclassifies the queue."""
    account = _account(session)
    food = _category(session, key="category.food")
    misc = _category(session, key="category.misc")
    for category in (food, food, misc):
        _transaction(
            session,
            account=account,
            counterparty="Fresh Market",
            status=TransactionStatus.VALIDATED,
            category=category,
            transaction_type=TransactionType.EXPENSE,
        )
    pending = _transaction(session, account=account, counterparty="Fresh Market")
    classify_pending(session)

    create_rule(
        session,
        RuleSpec(
            priority=1,
            mode="contains",
            pattern="unrelated",
            transaction_type="expense",
            category_id=misc.id,
            cost_center_id=None,
            person_id=None,
            amount_min_minor=None,
            amount_max_minor=None,
            day_of_month_min=None,
            day_of_month_max=None,
            is_active=True,
        ),
    )

    suggestion = suggest_from_history(session, pending.id)
    assert suggestion is not None
    assert suggestion.preselected.category_id == food.id


def test_history_suggestion_is_none_without_history(session: Session) -> None:
    """No suggestion for unknown, validated, or history-less transactions."""
    account = _account(session)
    food = _category(session)
    pending = _transaction(session, account=account, counterparty="Nobody")
    validated = _transaction(
        session,
        account=account,
        counterparty="Nobody",
        status=TransactionStatus.VALIDATED,
        category=food,
    )

    assert suggest_from_history(session, pending.id) is not None
    assert suggest_from_history(session, validated.id) is None
    assert suggest_from_history(session, uuid4()) is None
    other = _transaction(session, account=account, counterparty="Someone Else")
    assert suggest_from_history(session, other.id) is None
