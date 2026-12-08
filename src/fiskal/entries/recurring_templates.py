"""Recurring template service: define and generate monthly movements.

A recurring template creates one transaction per month for movements that never
pass through the bank. Generation is idempotent: it catches up every missing
month from the template's start month to the current month (or its optional end
month), never creating the same month twice. Editing a template only changes
future months; generated transactions are never rewritten. Deactivating stops
generation but keeps the generated history.
"""

from __future__ import annotations

from calendar import monthrange
from collections.abc import Iterator, Sequence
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
from fiskal.entries.errors import EntriesError
from fiskal.entries.manual_entries import (
    _active_account,
    _check_classification,
    clean_description,
)
from fiskal.month_close import closed_months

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
    start_month = _first_of_month(spec.start_month)
    end_month = _first_of_month(spec.end_month) if spec.end_month is not None else None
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


def create_template(session: Session, spec: RecurringTemplateSpec) -> RecurringTemplate:
    """Create an active template; the caller then generates its months."""
    template = RecurringTemplate(**_validate_spec(session, spec), is_active=True)
    session.add(template)
    session.commit()
    return template


def update_template(
    session: Session, template_id: UUID, spec: RecurringTemplateSpec
) -> RecurringTemplate:
    """Replace a template's fields.

    Generated transactions are never touched: past months keep their rows as
    created, and only months generated later use the new values.
    """
    template = session.get(RecurringTemplate, template_id)
    if template is None:
        raise EntriesError("entries.error.template_not_found")
    for field, value in _validate_spec(session, spec).items():
        setattr(template, field, value)
    session.commit()
    return template


def set_template_active(
    session: Session, template_id: UUID, *, active: bool
) -> RecurringTemplate:
    """Deactivate or reactivate a template; it is never deleted."""
    template = session.get(RecurringTemplate, template_id)
    if template is None:
        raise EntriesError("entries.error.template_not_found")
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


def _month_end(template: RecurringTemplate, today: date) -> date | None:
    """Return the last month to generate for ``template``, or ``None``."""
    current = date(today.year, today.month, 1)
    if template.start_month > current:
        return None
    end = current
    if template.end_month is not None and template.end_month < end:
        end = template.end_month
    if end < template.start_month:
        return None
    return end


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
    session: Session, template: RecurringTemplate, today: date
) -> int:
    """Generate every missing month for one template and return the count."""
    end = _month_end(template, today)
    if end is None:
        return 0
    account = session.get(Account, template.account_id)
    if account is None:
        raise EntriesError("entries.error.account_missing")
    generated = _generated_months(session, template.id)
    closed = closed_months(session)
    created = 0
    for year, month in _iter_months(template.start_month, end):
        if (year, month) in generated:
            continue
        if date(year, month, 1) in closed:
            # A closed month receives nothing; it is generated after reopening.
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
) -> int:
    """Generate missing months for active templates and return the count.

    Called once per browser session when the app opens, and after a template
    is created, edited or reactivated. It is idempotent: a month generated
    once is never created again, even if its entry was later edited or
    deleted. ``as_of`` pins "now" for
    tests; the default is today.
    """
    today = as_of or date.today()
    chosen = (
        list(templates) if templates is not None else _list_active_templates(session)
    )
    created = 0
    for template in chosen:
        if not template.is_active:
            continue
        created += _generate_for_template(session, template, today)
    session.commit()
    return created
