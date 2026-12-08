"""Income report helpers.

Income is not everything that enters an account. Earned income is work plus
benefits plus rental; gifts and one-off inflows are ``other`` and count in the
cash balance but not in earned income. Refunds, savings and internal transfers
are never income.

Only validated, categorized income movements count, exactly as in the yearly
summary. Every helper takes an optional year (by operation date) and the
shared report filters. The plain helpers add every currency together; use
:func:`income_summaries` to keep currencies apart.

All amounts are computed from integer minor units.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from fiskal.db.models import Category, Person
from fiskal.domain.enums import IncomeSource, TransactionType
from fiskal.reports.helpers import TransactionFilter, matching_transactions
from fiskal.reports.yearly_summary import exclusion_reason


@dataclass(frozen=True)
class IncomeBreakdown:
    """Income split into labor, rental and other inflows, in minor units."""

    labor_minor: int = 0
    rental_minor: int = 0
    other_minor: int = 0

    @property
    def earned_minor(self) -> int:
        """Earned income: work plus benefits plus rental."""
        return self.labor_minor + self.rental_minor


@dataclass(frozen=True)
class HolderIncome:
    """One holder's attributed income."""

    person_id: UUID
    person_name: str
    breakdown: IncomeBreakdown


_LABOR_SOURCES = frozenset({IncomeSource.WORK.value, IncomeSource.BENEFIT.value})


def _bucket(income_source: str | None) -> str:
    """Map a category income source to one of the three report buckets."""
    if income_source in _LABOR_SOURCES:
        return "labor"
    if income_source == IncomeSource.RENTAL.value:
        return "rental"
    return "other"


def _add(
    breakdown: IncomeBreakdown, income_source: str | None, amount: int
) -> IncomeBreakdown:
    """Return ``breakdown`` with ``amount`` added to the matching bucket."""
    bucket = _bucket(income_source)
    if bucket == "labor":
        return replace(breakdown, labor_minor=breakdown.labor_minor + amount)
    if bucket == "rental":
        return replace(breakdown, rental_minor=breakdown.rental_minor + amount)
    return replace(breakdown, other_minor=breakdown.other_minor + amount)


_IncomeRow = tuple[UUID | None, str | None, str, int]


def _income_rows(
    session: Session, year: int | None, filters: TransactionFilter | None
) -> list[_IncomeRow]:
    """Return (person, income source, currency, amount) for counted income.

    Only income movements matching ``filters`` and, when ``year`` is given,
    whose operation date falls in that year are kept. Movements the yearly
    summary leaves out (pending or without a category) are left out here too.
    """
    sources = {
        category.id: category.income_source
        for category in session.execute(select(Category)).scalars()
    }
    return [
        (
            txn.person_id,
            sources.get(txn.category_id),
            txn.currency_code,
            txn.amount_minor,
        )
        for txn in matching_transactions(session, filters)
        if txn.transaction_type == TransactionType.INCOME.value
        and exclusion_reason(txn) is None
        and (year is None or txn.operation_date.year == year)
    ]


def _holders(session: Session, rows: list[_IncomeRow]) -> list[HolderIncome]:
    persons = {
        person.id: person.name for person in session.execute(select(Person)).scalars()
    }
    holders: dict[UUID, IncomeBreakdown] = {}
    for person_id, source, _, amount in rows:
        if person_id is None:
            continue
        holders[person_id] = _add(
            holders.get(person_id, IncomeBreakdown()), source, amount
        )
    result = [
        HolderIncome(
            person_id=person_id,
            person_name=persons.get(person_id, ""),
            breakdown=breakdown,
        )
        for person_id, breakdown in holders.items()
    ]
    result.sort(key=lambda item: (item.person_name, str(item.person_id)))
    return result


def _unattributed(rows: list[_IncomeRow]) -> IncomeBreakdown:
    breakdown = IncomeBreakdown()
    for person_id, source, _, amount in rows:
        if person_id is None:
            breakdown = _add(breakdown, source, amount)
    return breakdown


def _total(rows: list[_IncomeRow]) -> IncomeBreakdown:
    breakdown = IncomeBreakdown()
    for _, source, _, amount in rows:
        breakdown = _add(breakdown, source, amount)
    return breakdown


def income_by_holder(
    session: Session,
    year: int | None = None,
    *,
    filters: TransactionFilter | None = None,
) -> list[HolderIncome]:
    """Return attributed income grouped by holder, sorted by name.

    Only income attributed to a person is returned here; unattributed income is
    reported separately by :func:`unattributed_income`.
    """
    return _holders(session, _income_rows(session, year, filters))


def unattributed_income(
    session: Session,
    year: int | None = None,
    *,
    filters: TransactionFilter | None = None,
) -> IncomeBreakdown:
    """Return income not attributed to any holder, in minor units.

    Unattributed income is not personal (for example shared rental income).
    """
    return _unattributed(_income_rows(session, year, filters))


def total_income(
    session: Session,
    year: int | None = None,
    *,
    filters: TransactionFilter | None = None,
) -> IncomeBreakdown:
    """Return income across the whole profile, in minor units."""
    return _total(_income_rows(session, year, filters))


@dataclass(frozen=True)
class IncomeSummary:
    """Income for one currency: per holder, unattributed and total."""

    currency_code: str
    holders: tuple[HolderIncome, ...]
    unattributed: IncomeBreakdown
    total: IncomeBreakdown


def income_summaries(
    session: Session,
    year: int | None = None,
    *,
    filters: TransactionFilter | None = None,
) -> tuple[IncomeSummary, ...]:
    """Return one income summary per currency, sorted by currency code.

    Amounts in different currencies are never added together.
    """
    by_currency: dict[str, list[_IncomeRow]] = {}
    for row in _income_rows(session, year, filters):
        by_currency.setdefault(row[2], []).append(row)
    return tuple(
        IncomeSummary(
            currency_code=currency,
            holders=tuple(_holders(session, rows)),
            unattributed=_unattributed(rows),
            total=_total(rows),
        )
        for currency, rows in sorted(by_currency.items())
    )


def labor_income_minor(session: Session) -> int:
    """Return labor income (work plus benefits) in minor units."""
    return total_income(session).labor_minor


def rental_income_minor(session: Session) -> int:
    """Return rental income in minor units."""
    return total_income(session).rental_minor


def earned_income_minor(session: Session) -> int:
    """Return total earned income (labor plus rental) in minor units."""
    return total_income(session).earned_minor


def other_inflows_minor(session: Session) -> int:
    """Return other inflows (gifts and one-offs) in minor units."""
    return total_income(session).other_minor
