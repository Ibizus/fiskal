"""Rule CRUD with automatic reclassification of pending transactions.

Creating, updating or deleting a rule reclassifies pending transactions and
the transactions a user rule validated automatically; history validated by
hand never changes on its own. Rules the owner creates validate
the pending transactions they match, so creating one clears them from the
queue. The bulk reapply over validated history is a separate, explicit
function with a preview.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.orm import Session

from fiskal.classification.engine import (
    reclassify_pending,
    rule_to_condition,
    sort_rules,
    sorted_active_rules,
)
from fiskal.classification.validation_service import validate_transaction
from fiskal.db.models import (
    Category,
    CostCenter,
    GuidedAction,
    Person,
    Rule,
    Transaction,
)
from fiskal.domain.enums import (
    CategoryKind,
    ClassificationOrigin,
    RuleMatchMode,
    RuleOrigin,
    TransactionStatus,
    TransactionType,
)
from fiskal.domain.errors import KeyedError
from fiskal.domain.rule_matching import (
    RuleCollision,
    RuleCondition,
    RuleValidationError,
    direction_for_type,
    find_collisions,
    type_matches_amount,
    validate_condition,
)


class RuleNotFoundError(KeyedError):
    """Raised when a rule or transaction does not exist."""


@dataclass(frozen=True)
class RuleProposal:
    """A proposed rule, ready for the editor to adjust before saving."""

    mode: RuleMatchMode
    pattern: str
    transaction_type: TransactionType
    category_id: UUID
    cost_center_id: UUID | None
    priority: int


@dataclass(frozen=True)
class RuleSpec:
    """The editable specification of a rule, shared by create and update.

    This is the full set of fields the rule editor collects. Every field must
    be stated, so an update replaces the whole rule and never silently resets
    an omitted field to a default.
    """

    priority: int
    mode: RuleMatchMode | str
    pattern: str
    transaction_type: TransactionType | str
    category_id: UUID
    cost_center_id: UUID | None
    person_id: UUID | None
    amount_min_minor: int | None
    amount_max_minor: int | None
    day_of_month_min: int | None
    day_of_month_max: int | None
    is_active: bool


def _coerce_mode(mode: RuleMatchMode | str) -> RuleMatchMode:
    if isinstance(mode, RuleMatchMode):
        return mode
    try:
        return RuleMatchMode(mode)
    except ValueError as exc:
        raise RuleValidationError(
            f"unknown rule mode: {mode}", "errors.rule.unknown_mode", mode=str(mode)
        ) from exc


def _coerce_type(transaction_type: TransactionType | str) -> TransactionType:
    if isinstance(transaction_type, TransactionType):
        return transaction_type
    try:
        return TransactionType(transaction_type)
    except ValueError as exc:
        raise RuleValidationError(
            f"unknown transaction type: {transaction_type}",
            "errors.validation.unknown_type",
            type=str(transaction_type),
        ) from exc


def _required_category_kind(transaction_type: TransactionType) -> CategoryKind:
    if transaction_type is TransactionType.INTERNAL_TRANSFER:
        raise RuleValidationError(
            "rules cannot assign the internal_transfer type; pairing owns it",
            "errors.rule.transfer_type",
        )
    if transaction_type is TransactionType.INCOME:
        return CategoryKind.INCOME
    return CategoryKind.EXPENSE


def _validate_rule_input(
    session: Session,
    spec: RuleSpec,
) -> tuple[RuleMatchMode, TransactionType, str]:
    mode_enum = _coerce_mode(spec.mode)
    type_enum = _coerce_type(spec.transaction_type)
    required_kind = _required_category_kind(type_enum)
    stripped_pattern = spec.pattern.strip()
    validate_condition(
        RuleCondition(
            mode=mode_enum,
            pattern=stripped_pattern,
            amount_min_minor=spec.amount_min_minor,
            amount_max_minor=spec.amount_max_minor,
            day_of_month_min=spec.day_of_month_min,
            day_of_month_max=spec.day_of_month_max,
            direction=direction_for_type(type_enum),
        )
    )

    category = session.get(Category, spec.category_id)
    if category is None:
        raise RuleValidationError(
            "the rule category does not exist", "errors.category.missing"
        )
    if not category.is_active:
        raise RuleValidationError(
            "the rule category is inactive", "errors.category.inactive"
        )
    if category.kind != required_kind.value:
        raise RuleValidationError(
            f"category kind {category.kind} is incompatible "
            f"with type {type_enum.value}",
            f"errors.category.is_{category.kind}",
        )

    if spec.cost_center_id is not None:
        cost_center = session.get(CostCenter, spec.cost_center_id)
        if cost_center is None:
            raise RuleValidationError(
                "the rule cost center does not exist", "errors.cost_center.missing"
            )
        if not cost_center.is_active:
            raise RuleValidationError(
                "the rule cost center is inactive", "errors.cost_center.inactive"
            )

    if spec.person_id is not None:
        person = session.get(Person, spec.person_id)
        if person is None:
            raise RuleValidationError(
                "the rule person does not exist", "errors.person.missing"
            )

    return mode_enum, type_enum, stripped_pattern


def create_rule(session: Session, spec: RuleSpec) -> Rule:
    """Create a user rule from ``spec`` and reclassify pending transactions.

    The rule is always a user rule; seed rules are installed by the seeding
    function. Validation runs before anything is written.
    """
    rule = add_rule(session, spec)
    session.commit()
    reclassify_pending(session)
    return rule


def add_rule(session: Session, spec: RuleSpec) -> Rule:
    """Validate ``spec`` and stage a new user rule without committing.

    For callers that must commit the rule together with other changes: they
    commit, then reclassify pending transactions (``reclassify_pending``
    commits). ``create_rule`` is the variant that does both.
    """
    mode_enum, type_enum, stripped_pattern = _validate_rule_input(session, spec)
    rule = Rule(
        priority=spec.priority,
        mode=mode_enum.value,
        pattern=stripped_pattern,
        amount_min_minor=spec.amount_min_minor,
        amount_max_minor=spec.amount_max_minor,
        day_of_month_min=spec.day_of_month_min,
        day_of_month_max=spec.day_of_month_max,
        transaction_type=type_enum.value,
        category_id=spec.category_id,
        cost_center_id=spec.cost_center_id,
        person_id=spec.person_id,
        is_active=spec.is_active,
        origin=RuleOrigin.USER.value,
    )
    session.add(rule)
    session.flush()
    return rule


def update_rule(session: Session, rule_id: UUID, spec: RuleSpec) -> Rule:
    """Update a rule from ``spec`` and reclassify only pending transactions.

    Validated transactions never change as a side effect of a rule change.
    """
    rule = session.get(Rule, rule_id)
    if rule is None:
        raise RuleNotFoundError("rule not found", "errors.rule.not_found")

    mode_enum, type_enum, stripped_pattern = _validate_rule_input(session, spec)
    rule.priority = spec.priority
    rule.mode = mode_enum.value
    rule.pattern = stripped_pattern
    rule.amount_min_minor = spec.amount_min_minor
    rule.amount_max_minor = spec.amount_max_minor
    rule.day_of_month_min = spec.day_of_month_min
    rule.day_of_month_max = spec.day_of_month_max
    rule.transaction_type = type_enum.value
    rule.category_id = spec.category_id
    rule.cost_center_id = spec.cost_center_id
    rule.person_id = spec.person_id
    rule.is_active = spec.is_active
    session.commit()
    reclassify_pending(session)
    return rule


def delete_rule(session: Session, rule_id: UUID) -> None:
    """Delete a rule and reclassify only pending transactions.

    Validated transactions keep their classification; their rule reference is
    cleared because the rule no longer exists.
    """
    rule = session.get(Rule, rule_id)
    if rule is None:
        raise RuleNotFoundError("rule not found", "errors.rule.not_found")

    session.execute(
        update(Transaction).where(Transaction.rule_id == rule_id).values(rule_id=None)
    )
    session.execute(
        update(GuidedAction).where(GuidedAction.rule_id == rule_id).values(rule_id=None)
    )
    session.flush()
    session.delete(rule)
    session.commit()
    reclassify_pending(session)


def list_active_rules(session: Session) -> list[Rule]:
    """Return active rules in precedence order."""
    return sorted_active_rules(session)


def list_rules(session: Session) -> list[Rule]:
    """Return every rule, active or not, in precedence order.

    The order is the one the classification cascade uses.
    """
    return sort_rules(list(session.execute(select(Rule)).scalars()))


def spec_from_rule(rule: Rule) -> RuleSpec:
    """Return the editable specification that describes ``rule`` today."""
    return RuleSpec(
        priority=rule.priority,
        mode=rule.mode,
        pattern=rule.pattern,
        transaction_type=rule.transaction_type,
        category_id=rule.category_id,
        cost_center_id=rule.cost_center_id,
        person_id=rule.person_id,
        amount_min_minor=rule.amount_min_minor,
        amount_max_minor=rule.amount_max_minor,
        day_of_month_min=rule.day_of_month_min,
        day_of_month_max=rule.day_of_month_max,
        is_active=rule.is_active,
    )


def set_rule_active(session: Session, rule_id: UUID, *, active: bool) -> Rule:
    """Deactivate or reactivate a rule and reclassify only pending transactions.

    Reactivating validates the rule again, so a rule whose category or cost
    center has since been deactivated is refused instead of silently reviving.
    """
    rule = session.get(Rule, rule_id)
    if rule is None:
        raise RuleNotFoundError("rule not found", "errors.rule.not_found")
    if active and not rule.is_active:
        _validate_rule_input(session, replace(spec_from_rule(rule), is_active=True))
    rule.is_active = active
    session.commit()
    reclassify_pending(session)
    return rule


def find_rule_collisions(
    session: Session,
    candidate: RuleCondition,
    *,
    exclude_rule_id: UUID | None = None,
) -> list[RuleCollision]:
    """Report active rules whose condition overlaps ``candidate``."""
    rules = list(
        session.execute(select(Rule).where(Rule.is_active.is_(True))).scalars()
    )
    existing = [
        (rule.id, rule_to_condition(rule))
        for rule in rules
        if rule.id != exclude_rule_id
    ]
    return find_collisions(candidate, existing)


def propose_rule_from_correction(
    session: Session,
    transaction_id: UUID,
    *,
    transaction_type: TransactionType | str,
    category_id: UUID,
    cost_center_id: UUID | None,
) -> RuleProposal:
    """Propose a ``contains`` rule from a manual correction.

    The proposed pattern is the transaction's counterparty (or normalized
    description when it has none) and is meant to be edited by the rule editor.
    The proposal is placed one priority step above the rule that classified the
    transaction, without modifying that rule; when the transaction was not
    classified by a rule, it is placed above every existing rule.
    """
    txn = session.get(Transaction, transaction_id)
    if txn is None:
        raise RuleNotFoundError("transaction not found", "errors.validation.not_found")

    type_enum = _coerce_type(transaction_type)
    pattern = (txn.counterparty or txn.normalized_description).strip()

    if txn.rule_id is not None and txn.origin == ClassificationOrigin.RULE.value:
        classifying_rule = session.get(Rule, txn.rule_id)
        if classifying_rule is not None:
            priority = classifying_rule.priority - 1
        else:
            priority = top_priority(session)
    else:
        priority = top_priority(session)

    return RuleProposal(
        mode=RuleMatchMode.CONTAINS,
        pattern=pattern,
        transaction_type=type_enum,
        category_id=category_id,
        cost_center_id=cost_center_id,
        priority=priority,
    )


def top_priority(session: Session) -> int:
    """Return a priority that places a new rule above every existing rule."""
    minimum = session.execute(select(func.min(Rule.priority))).scalar()
    if minimum is None:
        return 0
    return minimum - 1


def _correction_spec(
    session: Session,
    transaction_id: UUID,
    *,
    transaction_type: TransactionType | str,
    category_id: UUID,
    cost_center_id: UUID | None,
    person_id: UUID | None,
    pattern: str | None,
) -> RuleSpec:
    proposal = propose_rule_from_correction(
        session,
        transaction_id,
        transaction_type=transaction_type,
        category_id=category_id,
        cost_center_id=cost_center_id,
    )
    stripped_pattern = (pattern or "").strip()
    return RuleSpec(
        priority=proposal.priority,
        mode=proposal.mode,
        pattern=stripped_pattern or proposal.pattern,
        transaction_type=proposal.transaction_type,
        category_id=proposal.category_id,
        cost_center_id=proposal.cost_center_id,
        person_id=person_id,
        amount_min_minor=None,
        amount_max_minor=None,
        day_of_month_min=None,
        day_of_month_max=None,
        is_active=True,
    )


def create_rule_from_correction(
    session: Session,
    transaction_id: UUID,
    *,
    transaction_type: TransactionType | str,
    category_id: UUID,
    cost_center_id: UUID | None,
    person_id: UUID | None,
    pattern: str | None = None,
) -> Rule:
    """Create a user rule from a corrected transaction.

    The proposed pattern is the transaction's counterparty (or its normalized
    description when it has none) and can be overridden with ``pattern``. Call
    this before validating the correction so the proposal can be placed one
    step above the rule that originally classified the transaction; after
    validation the transaction has no rule link, so the rule is placed above
    every existing rule instead. The corrected transaction itself is validated
    by the new rule only when ``transaction_type`` matches its direction;
    otherwise the rule does not match it. ``validate_and_create_rule`` is the
    variant that keeps the correction manual and creates no rule in that case.
    """
    spec = _correction_spec(
        session,
        transaction_id,
        transaction_type=transaction_type,
        category_id=category_id,
        cost_center_id=cost_center_id,
        person_id=person_id,
        pattern=pattern,
    )
    return create_rule(session, spec)


@dataclass(frozen=True)
class CorrectionRuleResult:
    """Outcome of validating a correction and creating a rule from it.

    ``rule`` is None when the type does not match the movement's direction.
    """

    rule: Rule | None
    validated_count: int


def validate_and_create_rule(
    session: Session,
    transaction_id: UUID,
    *,
    transaction_type: TransactionType | str,
    category_id: UUID,
    cost_center_id: UUID | None,
    person_id: UUID | None,
    pattern: str | None = None,
) -> CorrectionRuleResult:
    """Validate a correction by hand, then create a rule from it.

    The corrected transaction becomes a manual validated classification; the
    new user rule then validates every other pending transaction it matches.
    ``validated_count`` is the number of those other transactions that were
    pending before the rule was created. The rule
    input is checked first, so nothing is written when it is invalid. When the
    type does not match the movement's direction, the correction is validated
    and no rule is created.
    """
    spec = _correction_spec(
        session,
        transaction_id,
        transaction_type=transaction_type,
        category_id=category_id,
        cost_center_id=cost_center_id,
        person_id=person_id,
        pattern=pattern,
    )
    txn = session.get_one(Transaction, transaction_id)
    creates_rule = type_matches_amount(spec.transaction_type, txn.amount_minor)
    if creates_rule:
        _validate_rule_input(session, spec)
    validate_transaction(
        session,
        transaction_id,
        transaction_type=transaction_type,
        category_id=category_id,
        cost_center_id=cost_center_id,
        person_id=person_id,
    )
    if not creates_rule:
        return CorrectionRuleResult(rule=None, validated_count=0)
    pending_ids = set(
        session.execute(
            select(Transaction.id).where(
                Transaction.status == TransactionStatus.PENDING.value
            )
        ).scalars()
    )
    rule = create_rule(session, spec)
    validated_ids = session.execute(
        select(Transaction.id).where(
            Transaction.rule_id == rule.id,
            Transaction.status == TransactionStatus.VALIDATED.value,
            Transaction.validated_by_rule.is_(True),
        )
    ).scalars()
    return CorrectionRuleResult(
        rule=rule,
        validated_count=sum(1 for txn_id in validated_ids if txn_id in pending_ids),
    )
