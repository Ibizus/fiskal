"""Guided history mode, read side: group pending movements by concept.

Importing years of history leaves thousands of pending movements. Instead of
reviewing them one by one, the owner reviews *concepts*: pending, unpaired
movements sharing the same normalized description. Income and expenses form
separate groups even when the description matches, and a description that
appears once stays in the normal queue. Everything here is computed by the
database; no transaction is loaded into memory to build or page the groups.

The group key is the stored ``normalized_description`` column, the same text
that rules match against, so a rule whose pattern is the key matches every row
of the group.

Movements that are part of a pending internal-transfer proposal are left out:
the owner must decide on the pairing first, and a block action must never
validate them as plain income or expense.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import date
from typing import Any, Final
from uuid import UUID

from sqlalchemy import ColumnElement, Select, case, func, select
from sqlalchemy.orm import Session

from fiskal.classification.pairing_service import find_proposals_for_transaction_ids
from fiskal.db.models import Transaction
from fiskal.domain.enums import GroupDirection, TransactionStatus
from fiskal.domain.transfer_pairing import PairProposal

# A group's amounts spread widely when its largest absolute amount is at least
# this many times its smallest. A subscription that changes by a few percent
# stays below it; a shop where one visit costs 8 and another 120 does not.
WIDE_SPREAD_FACTOR: Final = 3

_MIN_GROUP_ROWS: Final = 2

# Groups with at most this many distinct amounts list each one with its count;
# larger groups show only the range.
MAX_LISTED_AMOUNTS: Final = 5


@dataclass(frozen=True)
class GroupKey:
    """Identifies one group: a normalized description on one side of the books."""

    normalized_description: str
    direction: GroupDirection


@dataclass(frozen=True)
class CurrencyAmounts:
    """The distinct amounts of a mixed-currency group in one of its currencies.

    ``amounts`` holds (amount_minor, movement count), most frequent first, and
    is only filled when there are at most ``MAX_LISTED_AMOUNTS`` of them.
    """

    currency_code: str
    distinct_amounts: int
    low_minor: int
    high_minor: int
    amounts: tuple[tuple[int, int], ...]


@dataclass(frozen=True)
class TransactionGroup:
    """Aggregates of the pending movements that share one group key.

    ``currency_code`` is ``None`` when the rows mix currencies, in which case
    the amount aggregates are not comparable and callers should not show them;
    ``by_currency`` then describes the amounts of each currency separately.
    ``imported_type`` is the movement kind the bank provided for the group's
    rows, ``None`` when it provided none or the rows disagree. Rows without a
    kind do not count as a disagreement.
    """

    key: GroupKey
    row_count: int
    total_minor: int
    min_abs_minor: int
    max_abs_minor: int
    first_date: date
    last_date: date
    currency_code: str | None
    distinct_amounts: int = 1
    # (amount_minor, movement count), most frequent first; only filled when the
    # group has at most ``MAX_LISTED_AMOUNTS`` distinct amounts.
    amounts: tuple[tuple[int, int], ...] = ()
    by_currency: tuple[CurrencyAmounts, ...] = ()
    imported_type: str | None = None

    @property
    def low_minor(self) -> int:
        """Return the smallest signed amount of the group."""
        if self.key.direction is GroupDirection.EXPENSE:
            return -self.max_abs_minor
        return self.min_abs_minor

    @property
    def high_minor(self) -> int:
        """Return the largest signed amount of the group."""
        if self.key.direction is GroupDirection.EXPENSE:
            return -self.min_abs_minor
        return self.max_abs_minor

    @property
    def has_wide_spread(self) -> bool:
        """Return True when the group's amounts differ widely."""
        return is_wide_spread(self.min_abs_minor, self.max_abs_minor)


@dataclass(frozen=True)
class GroupSummary:
    """How many multi-row groups exist and how many movements they hold."""

    group_count: int
    row_count: int


@dataclass(frozen=True)
class ClassificationProgress:
    """Where the review stands: pending movements and the share classified.

    Paired internal transfers are not counted: they carry no category by
    design. ``classified_percent`` rounds down, so it only reads 100 once
    nothing is pending.
    """

    pending: int
    validated: int

    @property
    def classified_percent(self) -> int:
        """Return the whole percentage of movements already validated."""
        total = self.pending + self.validated
        if total == 0:
            return 0
        return self.validated * 100 // total


def is_wide_spread(min_abs_minor: int, max_abs_minor: int) -> bool:
    """Return True when the largest amount is far from the smallest.

    Amounts are compared by absolute value in integer minor units, so the
    check is exact. A zero smallest amount next to a non-zero one is wide.
    """
    return max_abs_minor >= WIDE_SPREAD_FACTOR * min_abs_minor and max_abs_minor > 0


def pending_proposals(session: Session) -> list[PairProposal]:
    """Return the open internal-transfer proposals among pending movements."""
    pending_ids = list(
        session.execute(
            select(Transaction.id).where(
                Transaction.status == TransactionStatus.PENDING.value,
                Transaction.paired_transaction_id.is_(None),
            )
        ).scalars()
    )
    return find_proposals_for_transaction_ids(session, pending_ids)


def proposal_leg_ids(proposals: list[PairProposal]) -> set[UUID]:
    """Return both legs of every proposal."""
    return {proposal.source_id for proposal in proposals} | {
        proposal.candidate_id for proposal in proposals
    }


def held_transaction_ids(session: Session) -> set[UUID]:
    """Return pending movements that are part of an internal-transfer proposal.

    Both legs of every open proposal are returned. They cannot be validated as
    income or expense until the owner confirms or rejects the pairing.
    """
    return proposal_leg_ids(pending_proposals(session))


def _direction_column() -> ColumnElement[str]:
    return case(
        (Transaction.amount_minor >= 0, GroupDirection.INCOME.value),
        else_=GroupDirection.EXPENSE.value,
    )


def _eligible(held_ids: set[UUID]) -> list[ColumnElement[bool]]:
    conditions = [
        Transaction.status == TransactionStatus.PENDING.value,
        Transaction.paired_transaction_id.is_(None),
        Transaction.normalized_description != "",
    ]
    if held_ids:
        conditions.append(Transaction.id.not_in(held_ids))
    return conditions


def _grouped(held_ids: set[UUID]) -> Select[*tuple[Any, ...]]:
    direction = _direction_column()
    return (
        select(
            Transaction.normalized_description.label("description"),
            direction.label("direction"),
            func.count().label("row_count"),
            func.sum(Transaction.amount_minor).label("total_minor"),
            func.min(func.abs(Transaction.amount_minor)).label("min_abs_minor"),
            func.max(func.abs(Transaction.amount_minor)).label("max_abs_minor"),
            func.min(Transaction.operation_date).label("first_date"),
            func.max(Transaction.operation_date).label("last_date"),
            func.count(func.distinct(Transaction.amount_minor)).label(
                "distinct_amounts"
            ),
            func.min(Transaction.currency_code).label("currency_min"),
            func.max(Transaction.currency_code).label("currency_max"),
            func.min(Transaction.imported_type).label("imported_type_min"),
            func.max(Transaction.imported_type).label("imported_type_max"),
        )
        .where(*_eligible(held_ids))
        .group_by(Transaction.normalized_description, direction)
        .having(func.count() >= _MIN_GROUP_ROWS)
    )


def list_pending_groups(
    session: Session,
    *,
    held_ids: set[UUID],
    limit: int,
    offset: int = 0,
) -> list[TransactionGroup]:
    """Return one page of groups, the largest first.

    Groups are ordered from most rows to fewest (ties by description and
    direction, so paging is stable), which puts the biggest queue reduction on
    the first page. ``held_ids`` are excluded, see ``held_transaction_ids``.
    """
    statement = (
        _grouped(held_ids)
        .order_by(func.count().desc(), "description", "direction")
        .limit(limit)
        .offset(offset)
    )
    groups = [
        TransactionGroup(
            key=GroupKey(row.description, GroupDirection(row.direction)),
            row_count=row.row_count,
            total_minor=row.total_minor,
            min_abs_minor=row.min_abs_minor,
            max_abs_minor=row.max_abs_minor,
            first_date=_as_date(row.first_date),
            last_date=_as_date(row.last_date),
            currency_code=(
                row.currency_min if row.currency_min == row.currency_max else None
            ),
            distinct_amounts=row.distinct_amounts,
            imported_type=(
                row.imported_type_min
                if row.imported_type_min == row.imported_type_max
                else None
            ),
        )
        for row in session.execute(statement)
    ]
    return _with_amounts(session, groups, held_ids)


def _with_amounts(
    session: Session, groups: list[TransactionGroup], held_ids: set[UUID]
) -> list[TransactionGroup]:
    """Attach the distinct amounts, with counts, of groups with few of them.

    Mixed-currency groups get their amounts per currency instead. One query
    serves the whole page, so the cost does not grow with the groups.
    """
    wanted = {
        group.key
        for group in groups
        if group.currency_code is None or group.distinct_amounts <= MAX_LISTED_AMOUNTS
    }
    if not wanted:
        return groups
    direction = _direction_column()
    rows = session.execute(
        select(
            Transaction.normalized_description,
            direction,
            Transaction.currency_code,
            Transaction.amount_minor,
            func.count(),
        )
        .where(
            *_eligible(held_ids),
            Transaction.normalized_description.in_(
                {key.normalized_description for key in wanted}
            ),
        )
        .group_by(
            Transaction.normalized_description,
            direction,
            Transaction.currency_code,
            Transaction.amount_minor,
        )
        .order_by(func.count().desc(), Transaction.amount_minor)
    ).all()
    amounts: dict[GroupKey, dict[str, list[tuple[int, int]]]] = {}
    for description, side, currency, amount, count in rows:
        key = GroupKey(description, GroupDirection(side))
        if key in wanted:
            per_currency = amounts.setdefault(key, {})
            per_currency.setdefault(currency, []).append((amount, count))
    return [
        _attach_amounts(group, amounts.get(group.key, {}))
        if group.key in wanted
        else group
        for group in groups
    ]


def _attach_amounts(
    group: TransactionGroup, per_currency: dict[str, list[tuple[int, int]]]
) -> TransactionGroup:
    if group.currency_code is not None:
        return replace(group, amounts=tuple(per_currency.get(group.currency_code, ())))
    return replace(
        group,
        by_currency=tuple(
            CurrencyAmounts(
                currency_code=currency,
                distinct_amounts=len(listed),
                low_minor=min(amount for amount, _ in listed),
                high_minor=max(amount for amount, _ in listed),
                amounts=tuple(listed) if len(listed) <= MAX_LISTED_AMOUNTS else (),
            )
            for currency, listed in sorted(per_currency.items())
        ),
    )


def _as_date(value: object) -> date:
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def summarize_groups(session: Session, held_ids: set[UUID]) -> GroupSummary:
    """Return the number of multi-row groups and the movements they hold."""
    grouped = _grouped(held_ids).subquery()
    group_count, row_count = session.execute(
        select(func.count(), func.coalesce(func.sum(grouped.c.row_count), 0))
    ).one()
    return GroupSummary(group_count=group_count, row_count=row_count)


def group_transaction_ids(
    session: Session, key: GroupKey, held_ids: set[UUID]
) -> list[UUID]:
    """Return the ids of the pending movements that belong to ``key``."""
    amount_side = (
        Transaction.amount_minor >= 0
        if key.direction is GroupDirection.INCOME
        else Transaction.amount_minor < 0
    )
    return list(
        session.execute(
            select(Transaction.id)
            .where(
                *_eligible(held_ids),
                Transaction.normalized_description == key.normalized_description,
                amount_side,
            )
            .order_by(Transaction.operation_date, Transaction.id)
        ).scalars()
    )


def classification_progress(session: Session) -> ClassificationProgress:
    """Return how many movements are pending and how many are validated."""
    pending, validated = session.execute(
        select(
            func.coalesce(
                func.sum(
                    case((Transaction.status == TransactionStatus.PENDING.value, 1))
                ),
                0,
            ),
            func.coalesce(
                func.sum(
                    case((Transaction.status == TransactionStatus.VALIDATED.value, 1))
                ),
                0,
            ),
        ).where(Transaction.paired_transaction_id.is_(None))
    ).one()
    return ClassificationProgress(pending=pending, validated=validated)
