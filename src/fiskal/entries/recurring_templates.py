"""Recurring template service: define and generate monthly movements.

A recurring template creates one transaction per month for movements that never
pass through the bank. Generation is idempotent: it catches up every missing
month from the template's start month to the current month (or its optional end
month), never creating the same month twice. Editing a template only changes
future months; generated transactions are never rewritten. Deactivating stops
generation but keeps the generated history.

Closed months: automatic generation (when the app opens) skips them and fills
them in after they are reopened. A user-initiated creation, edit or
reactivation whose generation reaches a closed month is one operation that
needs every such month acknowledged; it is then generated and logged once.
"""

from __future__ import annotations

from calendar import monthrange
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from fiskal.db.models import (
    Account,
    RecurringTemplate,
    RecurringTemplateMonth,
    Transaction,
)
from fiskal.domain.enums import ClassificationOrigin, TransactionStatus
from fiskal.entries.duplicates import DuplicateMatch, find_possible_duplicates
from fiskal.entries.errors import EntriesError
from fiskal.entries.manual_entries import (
    _active_account,
    _check_classification,
    clean_description,
    require_acknowledgement,
)
from fiskal.month_close import closed_months, record_manual_change

MAX_DESCRIPTION_LENGTH = 255
MIN_DAY_OF_MONTH = 1
MAX_DAY_OF_MONTH = 31
JANUARY = 1
DECEMBER = 12


@dataclass(frozen=True)
class RecurringTemplateSpec:
    """The editable fields of a recurring template, shared by create and update."""

    account_id: UUID
    description: str
    amount_minor: int
    transaction_type: str
    category_id: UUID
    cost_center_id: UUID | None
    day_of_month: int
    start_month: date
    end_month: date | None


def list_templates(session: Session) -> list[RecurringTemplate]:
    """Return every template, ordered by description then id."""
    return list(
        session.execute(
            select(RecurringTemplate).order_by(
                RecurringTemplate.description, RecurringTemplate.id
            )
        ).scalars()
    )


def _list_active_templates(session: Session) -> list[RecurringTemplate]:
    return list(
        session.execute(
            select(RecurringTemplate).where(RecurringTemplate.is_active.is_(True))
        ).scalars()
    )


def _first_of_month(value: date) -> date:
    return date(value.year, value.month, 1)


def _spec_range(spec: RecurringTemplateSpec) -> tuple[date, date | None]:
    """Return the spec's start and optional end month, as first days."""
    end_month = _first_of_month(spec.end_month) if spec.end_month is not None else None
    return _first_of_month(spec.start_month), end_month


def _validate_spec(session: Session, spec: RecurringTemplateSpec) -> dict[str, object]:
    """Validate a template spec and return the normalized field values."""
    account = _active_account(session, spec.account_id)
    description = clean_description(spec.description, MAX_DESCRIPTION_LENGTH)
    type_enum = _check_classification(
        session,
        spec.transaction_type,
        spec.amount_minor,
        spec.category_id,
        spec.cost_center_id,
    )
    if spec.day_of_month < MIN_DAY_OF_MONTH or spec.day_of_month > MAX_DAY_OF_MONTH:
        raise EntriesError("entries.error.day_invalid")
    start_month, end_month = _spec_range(spec)
    if end_month is not None and end_month < start_month:
        raise EntriesError("entries.error.end_month_before_start")
    return {
        "account_id": account.id,
        "description": description,
        "amount_minor": spec.amount_minor,
        "transaction_type": type_enum.value,
        "category_id": spec.category_id,
        "cost_center_id": spec.cost_center_id,
        "day_of_month": spec.day_of_month,
        "start_month": start_month,
        "end_month": end_month,
    }


@dataclass(frozen=True)
class _Plan:
    """The fields of a template that decide which entries it would generate."""

    account_id: UUID
    amount_minor: int
    day_of_month: int
    start_month: date
    end_month: date | None


def _plan_of(template: RecurringTemplate) -> _Plan:
    return _Plan(
        template.account_id,
        template.amount_minor,
        template.day_of_month,
        template.start_month,
        template.end_month,
    )


def _planned_duplicates(
    session: Session, plan: _Plan, generated: set[tuple[int, int]], today: date
) -> list[DuplicateMatch]:
    """Return the movements that the months still to generate may duplicate."""
    end = _month_end(plan.start_month, plan.end_month, today)
    if end is None:
        return []
    found: dict[UUID, DuplicateMatch] = {}
    for year, month in _iter_months(plan.start_month, end):
        if (year, month) in generated:
            continue
        day = _day_in_month(year, month, plan.day_of_month)
        for match in find_possible_duplicates(
            session,
            account_id=plan.account_id,
            operation_date=date(year, month, day),
            amount_minor=plan.amount_minor,
        ):
            found[match.transaction_id] = match
    return sorted(found.values(), key=lambda m: (m.operation_date, m.transaction_id))


def _require_acknowledged(
    session: Session,
    plan: _Plan,
    *,
    template_id: UUID | None,
    acknowledged: Collection[date],
    acknowledged_duplicates: bool,
    today: date | None,
) -> None:
    """Refuse a template change whose generation needs an unacknowledged notice."""
    generated = (
        _generated_months(session, template_id) if template_id is not None else set()
    )
    now = today or date.today()
    require_acknowledgement(
        _closed_months_to_generate(
            session, plan.start_month, plan.end_month, generated, now
        ),
        _planned_duplicates(session, plan, generated, now),
        acknowledged_closed_months=acknowledged,
        acknowledged_duplicates=acknowledged_duplicates,
    )


def create_template(
    session: Session,
    spec: RecurringTemplateSpec,
    *,
    acknowledged_closed_months: Collection[date] = (),
    acknowledged_duplicates: bool = False,
    as_of: date | None = None,
) -> RecurringTemplate:
    """Create an active template; the caller then generates its months.

    Refused, writing nothing, when its months up to ``as_of`` (today by
    default) reach a closed month missing from ``acknowledged_closed_months``
    or may duplicate existing movements (see :mod:`fiskal.entries.duplicates`)
    without ``acknowledged_duplicates``; pass the same acknowledgement to
    :func:`generate_missing_months`.
    """
    fields = _validate_spec(session, spec)
    start_month, end_month = _spec_range(spec)
    _require_acknowledged(
        session,
        _Plan(
            spec.account_id,
            spec.amount_minor,
            spec.day_of_month,
            start_month,
            end_month,
        ),
        template_id=None,
        acknowledged=acknowledged_closed_months,
        acknowledged_duplicates=acknowledged_duplicates,
        today=as_of,
    )
    template = RecurringTemplate(**fields, is_active=True)
    session.add(template)
    session.commit()
    return template


def update_template(
    session: Session,
    template_id: UUID,
    spec: RecurringTemplateSpec,
    *,
    acknowledged_closed_months: Collection[date] = (),
    acknowledged_duplicates: bool = False,
    as_of: date | None = None,
) -> RecurringTemplate:
    """Replace a template's fields.

    Generated transactions are never touched: past months keep their rows as
    created, and only months generated later use the new values. An active
    template whose missing months reach a closed month needs it acknowledged,
    as in :func:`create_template`.
    """
    template = session.get(RecurringTemplate, template_id)
    if template is None:
        raise EntriesError("entries.error.template_not_found")
    fields = _validate_spec(session, spec)
    if template.is_active:
        start_month, end_month = _spec_range(spec)
        _require_acknowledged(
            session,
            _Plan(
                spec.account_id,
                spec.amount_minor,
                spec.day_of_month,
                start_month,
                end_month,
            ),
            template_id=template.id,
            acknowledged=acknowledged_closed_months,
            acknowledged_duplicates=acknowledged_duplicates,
            today=as_of,
        )
    for field, value in fields.items():
        setattr(template, field, value)
    session.commit()
    return template


def set_template_active(
    session: Session,
    template_id: UUID,
    *,
    active: bool,
    acknowledged_closed_months: Collection[date] = (),
    acknowledged_duplicates: bool = False,
    as_of: date | None = None,
) -> RecurringTemplate:
    """Deactivate or reactivate a template; it is never deleted.

    Reactivating needs the closed months its generation reaches acknowledged,
    as in :func:`create_template`.
    """
    template = session.get(RecurringTemplate, template_id)
    if template is None:
        raise EntriesError("entries.error.template_not_found")
    if active:
        _require_acknowledged(
            session,
            _plan_of(template),
            template_id=template.id,
            acknowledged=acknowledged_closed_months,
            acknowledged_duplicates=acknowledged_duplicates,
            today=as_of,
        )
    template.is_active = active
    session.commit()
    return template


def _iter_months(start: date, end: date) -> Iterator[tuple[int, int]]:
    """Yield ``(year, month)`` pairs from ``start`` through ``end`` inclusive."""
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        yield year, month
        if month == DECEMBER:
            year += 1
            month = JANUARY
        else:
            month += 1


def _day_in_month(year: int, month: int, day_of_month: int) -> int:
    """Clamp ``day_of_month`` to the last day of the given month."""
    return min(day_of_month, monthrange(year, month)[1])


def _generated_months(session: Session, template_id: UUID) -> set[tuple[int, int]]:
    """Return the ``(year, month)`` pairs already generated for a template.

    Read from the durable month record, not from the transactions, so editing
    a generated entry's date or deleting it never makes its month look missing.
    """
    months = session.execute(
        select(RecurringTemplateMonth.month).where(
            RecurringTemplateMonth.template_id == template_id
        )
    ).scalars()
    return {(value.year, value.month) for value in months}


def _month_end(start_month: date, end_month: date | None, today: date) -> date | None:
    """Return the last month to generate for a template range, or ``None``."""
    current = date(today.year, today.month, 1)
    if start_month > current:
        return None
    end = current
    if end_month is not None and end_month < end:
        end = end_month
    if end < start_month:
        return None
    return end


def _closed_months_to_generate(
    session: Session,
    start_month: date,
    end_month: date | None,
    generated: set[tuple[int, int]],
    today: date,
) -> tuple[date, ...]:
    """Return the closed months a generation over the range would fill."""
    end = _month_end(start_month, end_month, today)
    if end is None:
        return ()
    closed = closed_months(session)
    return tuple(
        date(year, month, 1)
        for year, month in _iter_months(start_month, end)
        if (year, month) not in generated and date(year, month, 1) in closed
    )


def _to_transaction(
    template: RecurringTemplate,
    account: Account,
    operation_date: date,
    year: int,
    month: int,
) -> Transaction:
    """Build one generated transaction for a month of a template."""
    description = template.description
    return Transaction(
        account_id=account.id,
        operation_date=operation_date,
        value_date=operation_date,
        original_description=description,
        normalized_description=description.casefold(),
        counterparty=None,
        amount_minor=template.amount_minor,
        balance_minor=None,
        currency_code=account.currency_code,
        transaction_type=template.transaction_type,
        cost_center_id=template.cost_center_id,
        category_id=template.category_id,
        origin=ClassificationOrigin.TEMPLATE.value,
        status=TransactionStatus.VALIDATED.value,
        is_manual=True,
        identity_key=f"template:{template.id}:{year:04d}-{month:02d}",
        recurring_template_id=template.id,
    )


def _generate_for_template(
    session: Session,
    template: RecurringTemplate,
    today: date,
    skipped: set[date],
) -> int:
    """Generate every missing month of one template outside ``skipped``."""
    end = _month_end(template.start_month, template.end_month, today)
    if end is None:
        return 0
    account = session.get(Account, template.account_id)
    if account is None:
        raise EntriesError("entries.error.account_missing")
    generated = _generated_months(session, template.id)
    created = 0
    for year, month in _iter_months(template.start_month, end):
        if (year, month) in generated or date(year, month, 1) in skipped:
            continue
        day = _day_in_month(year, month, template.day_of_month)
        session.add(
            _to_transaction(template, account, date(year, month, day), year, month)
        )
        session.add(
            RecurringTemplateMonth(template_id=template.id, month=date(year, month, 1))
        )
        generated.add((year, month))
        created += 1
    return created


def generate_missing_months(
    session: Session,
    *,
    templates: Sequence[RecurringTemplate] | None = None,
    as_of: date | None = None,
    acknowledged_closed_months: Collection[date] | None = None,
    acknowledged_duplicates: bool = False,
) -> int:
    """Generate missing months for active templates and return the count.

    Called once per browser session when the app opens, and after a template
    is created, edited or reactivated. It is idempotent: a month generated
    once is never created again, even if its entry was later edited or
    deleted. ``as_of`` pins "now" for tests; the default is today.

    With ``acknowledged_closed_months`` left ``None`` (the automatic run) closed
    months are skipped and generated after reopening. A user-initiated run
    passes the acknowledged months: the run is refused, writing nothing, when
    it would reach a closed month missing from them, or generate an entry that
    may duplicate an existing movement without ``acknowledged_duplicates``, and
    otherwise fills them and logs one manual change. The automatic run never
    checks for duplicates.
    """
    today = as_of or date.today()
    chosen = [
        template
        for template in (
            list(templates)
            if templates is not None
            else _list_active_templates(session)
        )
        if template.is_active
    ]
    closed = closed_months(session)
    affected: set[date] = set()
    if acknowledged_closed_months is not None:
        duplicates: dict[UUID, DuplicateMatch] = {}
        for template in chosen:
            generated = _generated_months(session, template.id)
            affected.update(
                _closed_months_to_generate(
                    session,
                    template.start_month,
                    template.end_month,
                    generated,
                    today,
                )
            )
            for match in _planned_duplicates(
                session, _plan_of(template), generated, today
            ):
                duplicates[match.transaction_id] = match
        require_acknowledgement(
            tuple(sorted(affected)),
            list(duplicates.values()),
            acknowledged_closed_months=acknowledged_closed_months,
            acknowledged_duplicates=acknowledged_duplicates,
        )
    skipped = closed - affected
    created = 0
    for template in chosen:
        created += _generate_for_template(session, template, today, skipped)
    record_manual_change(session, sorted(affected))
    session.commit()
    return created
