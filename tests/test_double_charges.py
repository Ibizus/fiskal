"""Tests for the possible double-charge alert. All data is synthetic."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session
from streamlit.testing.v1 import AppTest

from fiskal.db.models import DoubleChargeDismissal, RecurringTemplate
from fiskal.db.session import build_session_factory
from fiskal.domain.enums import TransactionType
from fiskal.reports.double_charges import (
    clear_double_charge_dismissal,
    detect_double_charges,
    dismiss_double_charge,
)
from tests.support.factories import _account, _category, _transaction

PRICE = 4_500
PAGE = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "fiskal"
    / "ui"
    / "pages"
    / "7_Recurring_charges.py"
)


def _charge(session: Session, account, day: date, amount: int = PRICE, **kw):
    return _transaction(
        session,
        account=account,
        description=kw.pop("description", "card purchase fuel stop 12"),
        amount_minor=-amount,
        operation_date=day,
        **kw,
    )


def test_planted_double_charge_is_detected(session: Session) -> None:
    """Two identical charges on the same day raise one alert listing both."""
    account = _account(session)
    _charge(session, account, date(2024, 3, 2), counterparty="Fuel Stop")
    _charge(session, account, date(2024, 3, 2), counterparty=None)
    [alert] = detect_double_charges(session)
    assert alert.description_key == "card purchase fuel stop 12"
    assert alert.first_date == date(2024, 3, 2)
    assert alert.amount_minor == PRICE
    assert [
        (m.operation_date, m.description, m.amount_minor) for m in alert.movements
    ] == [(date(2024, 3, 2), "card purchase fuel stop 12", PRICE)] * 2
    assert not alert.dismissed


def test_different_stations_do_not_alert(session: Session) -> None:
    """Descriptions differing only by a digit-bearing token are not grouped."""
    account = _account(session)
    _charge(session, account, date(2024, 3, 2), description="compra repsol est 1234")
    _charge(session, account, date(2024, 3, 3), description="compra repsol est 5678")
    assert detect_double_charges(session) == []


def test_different_amounts_do_not_alert(session: Session) -> None:
    """No tolerance: one cent apart is not a double charge."""
    account = _account(session)
    _charge(session, account, date(2024, 3, 2))
    _charge(session, account, date(2024, 3, 3), PRICE + 1)
    assert detect_double_charges(session) == []


def test_monthly_settlements_do_not_alert(session: Session) -> None:
    """A monthly payment drifting around the month boundary is not a double."""
    account = _account(session)
    for amount in (48_007, 10_578):
        _charge(session, account, date(2025, 9, 1), amount, description="loan")
        _charge(session, account, date(2025, 9, 30), amount, description="loan")
    assert detect_double_charges(session) == []


def test_three_days_apart_alerts_four_do_not(session: Session) -> None:
    """The limit is three days inclusive."""
    account = _account(session)
    _charge(session, account, date(2024, 3, 1))
    _charge(session, account, date(2024, 3, 4))
    [alert] = detect_double_charges(session)
    assert [m.operation_date.day for m in alert.movements] == [1, 4]
    other = _account(session, name="Other")
    _charge(session, other, date(2024, 3, 1))
    _charge(session, other, date(2024, 3, 5))
    assert [a.account_id for a in detect_double_charges(session)] == [account.id]


def test_different_accounts_do_not_alert(session: Session) -> None:
    """The same description in different accounts is not flagged."""
    _charge(session, _account(session, name="One"), date(2024, 3, 2))
    _charge(session, _account(session, name="Two"), date(2024, 3, 2))
    assert detect_double_charges(session) == []


def test_transfers_templates_and_income_are_left_out(session: Session) -> None:
    """Only expense movements not generated from templates are considered."""
    account = _account(session)
    day = date(2024, 3, 2)
    for _ in range(2):
        _charge(
            session,
            account,
            day,
            description="transfer co",
            transaction_type=TransactionType.INTERNAL_TRANSFER,
        )
        _transaction(
            session,
            account=account,
            description="employer",
            amount_minor=PRICE,
            operation_date=day,
        )
    template = RecurringTemplate(
        account_id=account.id,
        description="Template Co",
        amount_minor=-PRICE,
        transaction_type=TransactionType.EXPENSE.value,
        category_id=_category(session, key="category.demo").id,
        day_of_month=2,
        start_month=date(2024, 1, 1),
    )
    session.add(template)
    session.commit()
    for _ in range(2):
        txn = _charge(session, account, day, description="template co")
        txn.recurring_template_id = template.id
    session.commit()
    assert detect_double_charges(session) == []


def test_dismissal_is_remembered_and_idempotent(session: Session) -> None:
    """A dismissal is stored once, survives new movements and can be cleared."""
    account = _account(session)
    _charge(session, account, date(2024, 3, 2))
    _charge(session, account, date(2024, 3, 3))
    [alert] = detect_double_charges(session)
    dismiss_double_charge(session, alert)
    dismiss_double_charge(session, alert)
    assert session.scalar(select(func.count(DoubleChargeDismissal.id))) == 1
    assert session.scalar(select(DoubleChargeDismissal.month)) == date(2024, 3, 1)
    _charge(session, account, date(2024, 3, 3))
    [again] = detect_double_charges(session)
    assert again.dismissed
    clear_double_charge_dismissal(session, again)
    clear_double_charge_dismissal(session, again)
    assert not detect_double_charges(session)[0].dismissed


def test_stored_month_dismissal_matches_alert_in_that_month(
    session: Session,
) -> None:
    """A dismissal keyed by the first day of the month hides that month's alert."""
    account = _account(session)
    _charge(session, account, date(2024, 3, 30))
    _charge(session, account, date(2024, 4, 2))
    session.add(
        DoubleChargeDismissal(
            account_id=account.id,
            description_key="card purchase fuel stop 12",
            month=date(2024, 3, 1),
            amount_minor=PRICE,
        )
    )
    session.commit()
    [alert] = detect_double_charges(session)
    assert alert.first_date == date(2024, 3, 30)
    assert alert.dismissed
    clear_double_charge_dismissal(session, alert)
    assert session.scalar(select(func.count(DoubleChargeDismissal.id))) == 0
    assert not detect_double_charges(session)[0].dismissed


def test_page_dismisses_an_alert(isolated_profile: Path) -> None:
    """Dismissing on the page stores the dismissal."""
    factory = build_session_factory(f"sqlite:///{isolated_profile / 'profile.db'}")
    with factory() as session:
        account = _account(session)
        _charge(session, account, date(2024, 3, 2))
        _charge(session, account, date(2024, 3, 3))
    app = AppTest.from_file(str(PAGE)).run()
    assert not app.exception
    [button] = [b for b in app.button if b.key.startswith("double_True_")]
    button.click().run()
    assert not app.exception
    with factory() as session:
        assert detect_double_charges(session)[0].dismissed
