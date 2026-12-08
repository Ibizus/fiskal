"""Headless UI tests for the Month close page."""

from __future__ import annotations

from datetime import date
from pathlib import Path

from sqlalchemy import select
from streamlit.testing.v1 import AppTest

from fiskal.classification import seed_neutral_data
from fiskal.db.models import Account, ClosedMonth, MonthCloseEvent, Transaction
from fiskal.db.session import build_session_factory
from fiskal.domain.enums import TransactionStatus
from fiskal.services import list_categories
from tests.support.factories import _transaction

PAGE = (
    Path(__file__).resolve().parents[1]
    / "src"
    / "fiskal"
    / "ui"
    / "pages"
    / "6_Months.py"
)


def _seed(profile: Path, *, status: TransactionStatus) -> None:
    factory = build_session_factory(f"sqlite:///{profile / 'profile.db'}")
    with factory() as session:
        seed_neutral_data(session)
        account = Account(name="Demo", currency_code="EUR")
        session.add(account)
        session.commit()
        category = list_categories(session)[0]
        _transaction(
            session,
            account=account,
            status=status,
            category=category if status is TransactionStatus.VALIDATED else None,
            operation_date=date(2024, 1, 10),
        )


def _state(profile: Path) -> tuple[list[date], list[str]]:
    factory = build_session_factory(f"sqlite:///{profile / 'profile.db'}")
    with factory() as session:
        months = list(session.execute(select(ClosedMonth.month)).scalars())
        actions = list(session.execute(select(MonthCloseEvent.action)).scalars())
        session.execute(select(Transaction)).all()
    return months, actions


def test_months_page_blocks_close_while_pending(isolated_profile: Path) -> None:
    """A month with a pending movement shows a warning and a disabled button."""
    _seed(isolated_profile, status=TransactionStatus.PENDING)
    app = AppTest.from_file(str(PAGE)).run()
    assert not app.exception
    assert app.warning
    assert app.button(key="months_close").disabled


def test_months_page_closes_and_reopens(isolated_profile: Path) -> None:
    """Closing then reopening a reviewed month is recorded in the history."""
    _seed(isolated_profile, status=TransactionStatus.VALIDATED)
    app = AppTest.from_file(str(PAGE)).run()
    app.button(key="months_close").click().run()
    assert not app.exception
    assert _state(isolated_profile) == ([date(2024, 1, 1)], ["closed"])

    app.button(key="months_reopen").click().run()
    assert not app.exception
    months, actions = _state(isolated_profile)
    assert months == []
    assert sorted(actions) == ["closed", "reopened"]
