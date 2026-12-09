"""Tests for the recurring-charge detector, decisions and page.

All data is synthetic.
"""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from streamlit.testing.v1 import AppTest

from fiskal.db.models import RecurringChargeDecision, RecurringTemplate, Transaction
from fiskal.db.session import build_session_factory
from fiskal.domain.enums import TransactionType
from fiskal.domain.recurring_charges import (
    Interval,
    Occurrence,
    detect_recurrence,
    normalize_counterparty,
)
from fiskal.reports.recurring_charges import (
    Decision,
    clear_decision,
    detect_recurring_charges,
    record_decision,
)
from tests.support.factories import _account, _category, _transaction

PRICE = 1_000
RAISED = 1_050
THREE = 3
FOUR = 4
PAGE = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "fiskal"
    / "ui"
    / "pages"
    / "7_Recurring_charges.py"
)


def _monthly(amounts: list[int], start: date = date(2024, 1, 5)) -> list[Occurrence]:
    return [
        Occurrence(date(start.year, start.month + i, start.day), amount)
        for i, amount in enumerate(amounts)
    ]


def test_normalize_counterparty_groups_variants() -> None:
    """Case, punctuation, spacing and reference numbers do not split a group."""
    assert normalize_counterparty("ACME Cloud #123") == "acme cloud"
    assert normalize_counterparty("  Acme   cloud ") == "acme cloud"
    assert normalize_counterparty("1234 5678") == ""


def test_monthly_recurrence_needs_three_occurrences() -> None:
    """Two monthly charges are not enough; three are."""
    assert detect_recurrence(_monthly([PRICE, PRICE])) is None
    found = detect_recurrence(_monthly([PRICE] * 3))
    assert found is not None
    assert found.interval is Interval.MONTHLY
    assert found.last_increase is None


def test_quarterly_recurrence() -> None:
    """Charges about three months apart are quarterly."""
    days = [date(2024, 1, 10), date(2024, 4, 10), date(2024, 7, 10)]
    found = detect_recurrence([Occurrence(d, PRICE) for d in days])
    assert found is not None
    assert found.interval is Interval.QUARTERLY


def test_annual_recurrence_needs_only_two_occurrences() -> None:
    """Two charges a year apart are an annual recurrence."""
    pair = [Occurrence(date(2023, 3, 1), PRICE), Occurrence(date(2024, 3, 1), PRICE)]
    found = detect_recurrence(pair)
    assert found is not None
    assert found.interval is Interval.ANNUAL


def test_irregular_gaps_are_not_recurring() -> None:
    """Charges at uneven intervals are not proposed."""
    days = [date(2024, 1, 5), date(2024, 1, 20), date(2024, 3, 25)]
    assert detect_recurrence([Occurrence(d, PRICE) for d in days]) is None


def test_amount_tolerance() -> None:
    """A spread within 10% keeps the series; a larger one breaks it."""
    assert detect_recurrence(_monthly([1_000, 1_050, 1_100])) is not None
    assert detect_recurrence(_monthly([1_000, 1_000, 1_200])) is None


def test_increase_is_reported() -> None:
    """The last increase is the latest occurrence that cost more than before."""
    found = detect_recurrence(_monthly([PRICE, PRICE, RAISED, RAISED]))
    assert found is not None
    assert found.last_increase == Occurrence(date(2024, 3, 5), 1_050)
    assert found.previous_amount_minor == PRICE


def test_old_irregular_history_does_not_hide_current_run() -> None:
    """Only the newest regular run counts."""
    old = [Occurrence(date(2023, 1, 3), PRICE), Occurrence(date(2023, 6, 17), PRICE)]
    found = detect_recurrence(old + _monthly([PRICE] * 3))
    assert found is not None
    assert len(found.occurrences) == THREE


def test_rise_beyond_tolerance_is_reported_as_last_increase() -> None:
    """A jump bigger than the tolerance keeps the series and is the increase."""
    jumped = 1_200
    for amounts in ([PRICE] * 3 + [jumped], [PRICE] * 3 + [jumped] * 3):
        found = detect_recurrence(_monthly(amounts))
        assert found is not None
        assert found.interval is Interval.MONTHLY
        assert found.last_increase == Occurrence(date(2024, 4, 5), jumped)
        assert found.previous_amount_minor == PRICE


def test_duplicate_newest_charge_does_not_hide_recurrence() -> None:
    """A double charge a few days after the last one keeps the recurrence."""
    duplicate = Occurrence(date(2024, 3, 8), PRICE)
    found = detect_recurrence([*_monthly([PRICE] * 3), duplicate])
    assert found is not None
    assert found.interval is Interval.MONTHLY
    assert found.last_increase is None


def test_off_cycle_charge_is_skipped() -> None:
    """A one-off purchase between monthly charges is left out of the run."""
    one_off = Occurrence(date(2024, 2, 20), 5_000)
    found = detect_recurrence([*_monthly([PRICE] * 4), one_off])
    assert found is not None
    assert found.interval is Interval.MONTHLY
    assert one_off not in found.occurrences
    assert len(found.occurrences) == FOUR
    assert found.last_increase is None


def test_stray_purchase_after_a_charge_is_not_an_increase() -> None:
    """A one-off purchase just after a charge does not replace the charge."""
    stray = Occurrence(date(2024, 4, 8), 5_000)
    found = detect_recurrence([*_monthly([PRICE] * 4), stray])
    assert found is not None
    assert found.last == Occurrence(date(2024, 4, 5), PRICE)
    assert found.last_increase is None
    assert stray not in found.occurrences


def test_switch_from_monthly_to_annual_billing() -> None:
    """Long monthly history does not hide a current annual charge."""
    monthly = [
        Occurrence(date(2022 + i // 12, 1 + i % 12, 5), PRICE) for i in range(24)
    ]
    annual = [
        Occurrence(date(2024, 1, 5), 10_000),
        Occurrence(date(2025, 1, 5), 10_000),
    ]
    found = detect_recurrence(monthly + annual)
    assert found is not None
    assert found.interval is Interval.ANNUAL
    assert found.last == annual[-1]


def _charge(session: Session, account, day: date, amount: int = PRICE, **kw):
    return _transaction(
        session,
        account=account,
        counterparty=kw.pop("counterparty", "Stream Co"),
        amount_minor=-amount,
        operation_date=day,
        **kw,
    )


def _plant(session: Session, account, amounts: list[int], **kw) -> None:
    for i, amount in enumerate(amounts):
        _charge(session, account, date(2024, 1 + i, 5), amount, **kw)


def test_service_detects_and_reports_last_increase(session: Session) -> None:
    """A planted monthly charge with a price rise is proposed with the rise."""
    account = _account(session)
    _plant(session, account, [PRICE, PRICE, RAISED])
    [charge] = detect_recurring_charges(session)
    assert charge.counterparty_key == "stream co"
    assert charge.interval is Interval.MONTHLY
    assert charge.decision is None
    assert charge.last_increase_date == date(2024, 3, 5)
    assert charge.last_increase_amount_minor == RAISED
    assert charge.previous_amount_minor == PRICE


def test_service_leaves_out_transfers_templates_and_income(session: Session) -> None:
    """Only expense charges not generated from templates are considered."""
    account = _account(session)
    category = _category(session, key="category.demo")
    template = RecurringTemplate(
        account_id=account.id,
        description="Template Co",
        amount_minor=-PRICE,
        transaction_type=TransactionType.EXPENSE.value,
        category_id=category.id,
        day_of_month=5,
        start_month=date(2024, 1, 1),
    )
    session.add(template)
    session.commit()
    _plant(
        session,
        account,
        [PRICE] * 3,
        counterparty="Transfer Co",
        transaction_type=TransactionType.INTERNAL_TRANSFER,
    )
    _plant(session, account, [PRICE] * 3, counterparty="Template Co")
    for txn in session.scalars(
        select(Transaction).where(Transaction.counterparty == "Template Co")
    ):
        txn.recurring_template_id = template.id
    for i in range(3):
        _transaction(
            session,
            account=account,
            counterparty="Employer",
            amount_minor=PRICE,
            operation_date=date(2024, 1 + i, 5),
        )
    _plant(session, account, [PRICE] * 3, counterparty="Real Co")
    session.commit()

    assert [c.name for c in detect_recurring_charges(session)] == ["Real Co"]


def test_currencies_are_not_mixed(session: Session) -> None:
    """The same counterparty in two currencies is grouped separately."""
    account = _account(session)
    _plant(session, account, [PRICE] * 3)
    _charge(session, account, date(2024, 4, 5), currency_code="USD")
    [charge] = detect_recurring_charges(session)
    assert charge.currency_code == "EUR"


def test_confirm_dismiss_and_idempotency(session: Session) -> None:
    """Decisions are stored once per counterparty and replaced, never duplicated."""
    account = _account(session)
    _plant(session, account, [PRICE] * 3)
    key = {"counterparty_key": "stream co", "currency_code": "EUR"}

    record_decision(session, decision=Decision.CONFIRMED, **key)
    record_decision(session, decision=Decision.CONFIRMED, **key)
    assert session.scalar(select(func.count(RecurringChargeDecision.id))) == 1
    assert detect_recurring_charges(session)[0].decision is Decision.CONFIRMED

    record_decision(session, decision=Decision.DISMISSED, **key)
    assert session.scalar(select(func.count(RecurringChargeDecision.id))) == 1
    assert detect_recurring_charges(session)[0].decision is Decision.DISMISSED

    clear_decision(session, **key)
    clear_decision(session, **key)
    assert detect_recurring_charges(session)[0].decision is None


def test_decision_survives_new_movements(session: Session) -> None:
    """The decision is keyed by counterparty, so later charges keep it."""
    account = _account(session)
    _plant(session, account, [PRICE] * 3)
    record_decision(
        session,
        counterparty_key="stream co",
        currency_code="EUR",
        decision=Decision.CONFIRMED,
    )
    _charge(session, account, date(2024, 4, 5) + timedelta(days=1))
    [charge] = detect_recurring_charges(session)
    assert charge.occurrence_count == FOUR
    assert charge.decision is Decision.CONFIRMED


def test_confirmed_charge_stays_listed_after_big_rise(session: Session) -> None:
    """A confirmed charge whose price jumps beyond the tolerance stays listed."""
    jumped = 1_200
    account = _account(session)
    _plant(session, account, [PRICE] * 3)
    record_decision(
        session,
        counterparty_key="stream co",
        currency_code="EUR",
        decision=Decision.CONFIRMED,
    )
    _charge(session, account, date(2024, 4, 5), jumped)
    [charge] = detect_recurring_charges(session)
    assert charge.decision is Decision.CONFIRMED
    assert charge.last_increase_date == date(2024, 4, 5)
    assert charge.last_increase_amount_minor == jumped
    assert charge.previous_amount_minor == PRICE


def test_page_confirms_a_proposal(isolated_profile: Path) -> None:
    """Confirming on the page stores the decision."""
    factory = build_session_factory(f"sqlite:///{isolated_profile / 'profile.db'}")
    with factory() as session:
        _plant(session, _account(session), [PRICE] * 3)
    app = AppTest.from_file(str(PAGE)).run()
    assert not app.exception
    app.button(key="recurring_recurring.confirm_EUR_stream co").click().run()
    assert not app.exception
    with factory() as session:
        assert detect_recurring_charges(session)[0].decision is Decision.CONFIRMED


def test_page_runs_empty(isolated_profile: Path) -> None:
    """The page renders with no data."""
    app = AppTest.from_file(str(PAGE)).run()
    assert not app.exception
