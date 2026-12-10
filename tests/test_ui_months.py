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


def test_months_page_selects_the_oldest_open_month(isolated_profile: Path) -> None:
    """The page opens on the oldest month that is still open."""
    _seed(isolated_profile, status=TransactionStatus.PENDING)
    factory = build_session_factory(f"sqlite:///{isolated_profile / 'profile.db'}")
    with factory() as session:
        account = session.execute(select(Account)).scalars().one()
        _transaction(
            session,
            account=account,
            status=TransactionStatus.PENDING,
            operation_date=date(2024, 3, 10),
        )
    app = AppTest.from_file(str(PAGE)).run()
    assert not app.exception
    assert app.selectbox(key="months_selected").value.month == date(2024, 1, 1)


TRANSACTIONS_PAGE = PAGE.parent / "3_Transactions.py"


def test_transactions_page_asks_before_deleting_in_closed_month(
    isolated_profile: Path,
) -> None:
    """Deleting a manual entry in a closed month needs the warning confirmed."""
    factory = build_session_factory(f"sqlite:///{isolated_profile / 'profile.db'}")
    with factory() as session:
        seed_neutral_data(session)
        account = Account(name="Demo", currency_code="EUR")
        session.add(account)
        session.commit()
        entry = _transaction(
            session,
            account=account,
            status=TransactionStatus.VALIDATED,
            category=list_categories(session)[0],
            operation_date=date(2024, 1, 10),
        )
        entry.is_manual = True
        session.add(ClosedMonth(month=date(2024, 1, 1)))
        session.commit()
        prefix = f"edit_entry_{entry.id}"

    app = AppTest.from_file(str(TRANSACTIONS_PAGE)).run()
    app.checkbox(key=f"{prefix}_delete_confirm").check().run()
    app.button(key=f"{prefix}_delete_button").click().run()
    assert not app.exception
    assert any("2024-01" in warning.value for warning in app.warning)
    apply_key = "closed_months_ack_transactions_entry_apply"
    assert app.button(key=apply_key).disabled
    assert _state(isolated_profile) == ([date(2024, 1, 1)], [])

    confirm_key = "closed_months_ack_transactions_entry_confirm_2024-01"
    app.checkbox(key=confirm_key).check().run()
    app.button(key=apply_key).click().run()
    assert not app.exception
    with factory() as session:
        assert session.get(Transaction, entry.id) is None
    assert _state(isolated_profile) == ([date(2024, 1, 1)], ["manual"])
