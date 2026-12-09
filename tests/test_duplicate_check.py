"""Tests for the possible duplicate lookup and its confirmation flow."""

from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from streamlit.testing.v1 import AppTest

from fiskal.classification import seed_neutral_data
from fiskal.db.models import Account, ClosedMonth, RecurringTemplate, Transaction
from fiskal.db.session import build_session_factory
from fiskal.domain.enums import CategoryKind, TransactionStatus
from fiskal.entries import (
    DUPLICATE_WINDOW_DAYS,
    ClosedMonthsError,
    ManualEntrySpec,
    PossibleDuplicatesError,
    RecurringTemplateSpec,
    create_manual_entry,
    create_template,
    find_possible_duplicates,
    generate_missing_months,
    set_template_active,
)
from fiskal.services import list_categories
from tests.support.factories import _account, _category, _transaction

AMOUNT = -1250
TOTAL_AFTER_SAVE = 2
PAGES = Path(__file__).resolve().parents[1] / "src" / "fiskal" / "ui" / "pages"
BASE = date(2024, 3, 10)


def _find(session: Session, account: Account, day: date, amount: int = AMOUNT) -> list:
    return find_possible_duplicates(
        session, account_id=account.id, operation_date=day, amount_minor=amount
    )


def test_window_edges_are_included(session: Session) -> None:
    """Movements exactly the window away match; one day further does not."""
    account = _account(session)
    for offset in (-DUPLICATE_WINDOW_DAYS, DUPLICATE_WINDOW_DAYS):
        _transaction(
            session,
            account=account,
            amount_minor=AMOUNT,
            operation_date=BASE + timedelta(days=offset),
        )
    for offset in (-DUPLICATE_WINDOW_DAYS - 1, DUPLICATE_WINDOW_DAYS + 1):
        _transaction(
            session,
            account=account,
            amount_minor=AMOUNT,
            operation_date=BASE + timedelta(days=offset),
        )

    found = _find(session, account, BASE)

    assert [match.operation_date for match in found] == [
        BASE - timedelta(days=DUPLICATE_WINDOW_DAYS),
        BASE + timedelta(days=DUPLICATE_WINDOW_DAYS),
    ]


def test_other_account_and_other_amount_do_not_match(session: Session) -> None:
    """Both the account and the exact amount must be the same."""
    account = _account(session)
    other = _account(session, name="Other")
    _transaction(session, account=other, amount_minor=AMOUNT, operation_date=BASE)
    _transaction(session, account=account, amount_minor=AMOUNT - 1, operation_date=BASE)

    assert _find(session, account, BASE) == []


def test_description_is_ignored(session: Session) -> None:
    """A movement with a different description still matches."""
    account = _account(session)
    _transaction(
        session,
        account=account,
        description="completely different text",
        amount_minor=AMOUNT,
        operation_date=BASE,
    )

    found = _find(session, account, BASE)

    assert [match.description for match in found] == ["completely different text"]


def test_imported_movements_are_matched_but_never_changed(session: Session) -> None:
    """Imported movements are found; the lookup does not touch them."""
    account = _account(session)
    imported = _transaction(
        session, account=account, amount_minor=AMOUNT, operation_date=BASE
    )

    assert [m.transaction_id for m in _find(session, account, BASE)] == [imported.id]
    assert imported.status == TransactionStatus.PENDING.value


def _spec(account: Account, category, day: date = BASE) -> ManualEntrySpec:
    return ManualEntrySpec(
        account_id=account.id,
        operation_date=day,
        description="Typed by hand",
        amount_minor=AMOUNT,
        transaction_type="expense",
        category_id=category.id,
        cost_center_id=None,
    )


def test_manual_entry_asks_then_saves_when_acknowledged(session: Session) -> None:
    """A possible duplicate refuses once, writes nothing, then never blocks."""
    account = _account(session)
    category = _category(session, kind=CategoryKind.EXPENSE)
    _transaction(session, account=account, amount_minor=AMOUNT, operation_date=BASE)

    with pytest.raises(PossibleDuplicatesError) as refused:
        create_manual_entry(session, _spec(account, category))
    assert len(refused.value.duplicates) == 1
    assert refused.value.months == ()
    assert len(session.execute(select(Transaction)).scalars().all()) == 1

    create_manual_entry(session, _spec(account, category), acknowledged_duplicates=True)
    assert len(session.execute(select(Transaction)).scalars().all()) == TOTAL_AFTER_SAVE


def test_manual_entry_without_duplicate_needs_no_acknowledgement(
    session: Session,
) -> None:
    """No match, no confirmation."""
    account = _account(session)
    category = _category(session, kind=CategoryKind.EXPENSE)

    create_manual_entry(session, _spec(account, category))


def test_one_error_covers_closed_month_and_duplicate(session: Session) -> None:
    """When both apply, a single refusal lists the closed month and the match."""
    account = _account(session)
    category = _category(session, kind=CategoryKind.EXPENSE)
    _transaction(session, account=account, amount_minor=AMOUNT, operation_date=BASE)
    session.add(ClosedMonth(month=date(2024, 3, 1)))
    session.commit()

    with pytest.raises(PossibleDuplicatesError) as refused:
        create_manual_entry(session, _spec(account, category))
    assert refused.value.months == (date(2024, 3, 1),)
    assert len(refused.value.duplicates) == 1

    with pytest.raises(ClosedMonthsError):
        create_manual_entry(
            session, _spec(account, category), acknowledged_duplicates=True
        )


def _template(account: Account, category) -> RecurringTemplateSpec:
    return RecurringTemplateSpec(
        account_id=account.id,
        description="Sports classes",
        amount_minor=AMOUNT,
        transaction_type="expense",
        category_id=category.id,
        cost_center_id=None,
        day_of_month=10,
        start_month=date(2024, 3, 1),
        end_month=date(2024, 3, 1),
    )


def test_template_range_asks_before_creating_anything(session: Session) -> None:
    """A template whose month matches an existing movement asks first."""
    account = _account(session)
    category = _category(session, kind=CategoryKind.EXPENSE)
    _transaction(session, account=account, amount_minor=AMOUNT, operation_date=BASE)
    as_of = date(2024, 3, 31)

    with pytest.raises(PossibleDuplicatesError):
        create_template(session, _template(account, category), as_of=as_of)
    assert generate_missing_months(session, as_of=as_of) == 0

    template = create_template(
        session, _template(account, category), acknowledged_duplicates=True, as_of=as_of
    )
    created = generate_missing_months(
        session,
        templates=[template],
        as_of=as_of,
        acknowledged_closed_months=(),
        acknowledged_duplicates=True,
    )
    assert created == 1


def test_automatic_generation_and_reactivation(session: Session) -> None:
    """Start-up generation never asks; an explicit reactivation does."""
    account = _account(session)
    category = _category(session, kind=CategoryKind.EXPENSE)
    template = create_template(
        session, _template(account, category), as_of=date(2024, 3, 31)
    )
    set_template_active(session, template.id, active=False)
    _transaction(session, account=account, amount_minor=AMOUNT, operation_date=BASE)

    with pytest.raises(PossibleDuplicatesError):
        set_template_active(session, template.id, active=True, as_of=date(2024, 3, 31))
    assert generate_missing_months(session, as_of=date(2024, 3, 31)) == 0

    template.is_active = True
    session.commit()
    assert generate_missing_months(session, as_of=date(2024, 3, 31)) == 1


def _seed_ui(profile: Path) -> None:
    factory = build_session_factory(f"sqlite:///{profile / 'profile.db'}")
    with factory() as session:
        seed_neutral_data(session)
        account = Account(name="Cash", currency_code="EUR", is_cash=True)
        session.add(account)
        session.commit()
        _transaction(
            session,
            account=account,
            description="Bank text",
            amount_minor=AMOUNT,
            operation_date=BASE,
        )


def _count(profile: Path) -> int:
    factory = build_session_factory(f"sqlite:///{profile / 'profile.db'}")
    with factory() as session:
        return len(session.execute(select(Transaction)).scalars().all())


def _fill_entry(profile: Path) -> AppTest:
    factory = build_session_factory(f"sqlite:///{profile / 'profile.db'}")
    with factory() as session:
        categories = list_categories(session)
    position = next(
        i for i, c in enumerate(categories) if c.kind == CategoryKind.EXPENSE.value
    )
    app = AppTest.from_file(str(PAGES / "3_Transactions.py")).run()
    app.text_input(key="new_entry_description").input("Typed by hand")
    app.text_input(key="new_entry_amount").input("-12.50")
    app.selectbox(key="new_entry_category").select_index(position + 1)
    app.date_input(key="new_entry_date").set_value(BASE + timedelta(days=1))
    return app


def test_ui_warns_lists_match_and_saves_after_confirmation(
    isolated_profile: Path,
) -> None:
    """The page lists the matching movement and saves only once confirmed."""
    _seed_ui(isolated_profile)
    app = _fill_entry(isolated_profile)
    app.button(key="new_entry_submit").click().run()

    assert not app.exception
    assert any("Possible duplicates" in w.value for w in app.warning)
    assert any("Bank text" in m.value for m in app.markdown)
    assert _count(isolated_profile) == 1
    apply_key = "closed_months_ack_transactions_entry_apply"
    assert app.button(key=apply_key).disabled

    confirm = "closed_months_ack_transactions_entry_confirm_duplicates"
    app.checkbox(key=confirm).check().run()
    app.button(key=apply_key).click().run()
    assert not app.exception
    assert _count(isolated_profile) == TOTAL_AFTER_SAVE


def test_ui_cancel_keeps_nothing(isolated_profile: Path) -> None:
    """Cancelling the duplicate warning saves nothing."""
    _seed_ui(isolated_profile)
    app = _fill_entry(isolated_profile)
    app.button(key="new_entry_submit").click().run()
    app.button(key="closed_months_ack_transactions_entry_cancel").click().run()

    assert not app.exception
    assert _count(isolated_profile) == 1
    assert not app.warning


def test_ui_shows_closed_month_and_duplicate_in_one_confirmation(
    isolated_profile: Path,
) -> None:
    """One warning block and one checkbox cover both notices."""
    _seed_ui(isolated_profile)
    factory = build_session_factory(f"sqlite:///{isolated_profile / 'profile.db'}")
    with factory() as session:
        session.add(ClosedMonth(month=date(2024, 3, 1)))
        session.commit()
    app = _fill_entry(isolated_profile)
    app.button(key="new_entry_submit").click().run()

    texts = [w.value for w in app.warning]
    assert any("2024-03" in text for text in texts)
    assert any("Possible duplicates" in text for text in texts)

    confirm = "closed_months_ack_transactions_entry_confirm_2024-03"
    app.checkbox(key=confirm).check().run()
    app.button(key="closed_months_ack_transactions_entry_apply").click().run()
    assert not app.exception
    assert _count(isolated_profile) == TOTAL_AFTER_SAVE


def test_ui_template_range_warns_before_creating(isolated_profile: Path) -> None:
    """Creating a template over a matching movement asks first."""
    _seed_ui(isolated_profile)
    factory = build_session_factory(f"sqlite:///{isolated_profile / 'profile.db'}")
    with factory() as session:
        categories = list_categories(session)
    position = next(
        i for i, c in enumerate(categories) if c.kind == CategoryKind.EXPENSE.value
    )
    app = AppTest.from_file(str(PAGES / "4_Settings.py")).run()
    app.radio(key="settings_section").set_value("templates").run()
    app.button(key="settings_template_create_toggle").click().run()
    app.text_input(key="settings_template_create_description").input("Classes")
    app.text_input(key="settings_template_create_amount").input("-12.50")
    app.text_input(key="settings_template_create_day").input("10")
    app.selectbox(key="settings_template_create_category").select_index(position)
    app.date_input(key="settings_template_create_start_month").set_value(
        date(2024, 3, 1)
    )
    app.button(key="settings_template_create_submit").click().run()

    assert not app.exception
    assert any("Possible duplicates" in w.value for w in app.warning)
    with factory() as session:
        assert session.execute(select(RecurringTemplate)).first() is None
