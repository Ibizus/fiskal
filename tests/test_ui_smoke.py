"""Smoke tests for the Streamlit user interface.

These tests use Streamlit's headless app testing support so they run without a
browser and exercise the real page code against a temporary profile database.
"""

from __future__ import annotations

from datetime import UTC, date, datetime
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from sqlalchemy import select
from streamlit.testing.v1 import AppTest

from fiskal.classification import (
    RuleSpec,
    ValidationError,
    create_cost_center,
    create_rule,
    seed_neutral_data,
    set_cost_center_active,
    set_rule_active,
    validate_transaction,
)
from fiskal.db.models import (
    Account,
    AccountHolder,
    Category,
    CostCenter,
    Import,
    RecurringTemplate,
    Rule,
    Transaction,
)
from fiskal.db.session import build_session_factory
from fiskal.domain.enums import CategoryKind, TransactionStatus, TransactionType
from fiskal.i18n import set_active_locale, translate
from fiskal.importers import ImportSummary, ParserWarning
from fiskal.month_close import close_month
from fiskal.profile_settings import get_language, set_language
from fiskal.reports.recurring_charges import load_detection_settings
from fiskal.services import list_categories, list_cost_centers
from fiskal.ui.labels import category_label
from fiskal.ui.messages import error_text
from tests.support.factories import _account, _category, _person, _transaction

UI_DIR = Path(__file__).resolve().parents[1] / "src" / "fiskal" / "ui"
LAUNCHER = UI_DIR / "launcher.py"
PAGES_DIR = UI_DIR / "pages"
QUEUE_PAGE_SIZE = 25
PRORATION_MONTHS = 12
EXPECTED_ALL_ROWS = 3
EXPECTED_HOME_ROWS = 2


def test_home_page_renders_empty_profile(isolated_profile: Path) -> None:
    """Home shows no pending movements and no import for a fresh profile."""
    app = AppTest.from_file(str(LAUNCHER)).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Home" in [h.value for h in app.header]
    metrics = {m.label: m.value for m in app.metric}
    assert metrics == {
        "Pending movements": "0",
        "Last import": "No statement imported yet",
    }


def test_home_page_shows_pending_count_and_last_import(
    isolated_profile: Path,
) -> None:
    """Home shows the pending queue size and the date of the newest import."""
    _seed_pending(isolated_profile, [-1000, -2000])
    factory = build_session_factory(_profile_url(isolated_profile))
    imported_at = datetime.now(UTC)
    with factory() as session:
        account = session.execute(select(Account)).scalar_one()
        session.add(
            Import(
                account_id=account.id,
                file_name="a.xls",
                file_hash="h",
                imported_at=imported_at,
            )
        )
        session.commit()

    app = AppTest.from_file(str(LAUNCHER)).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["Pending movements"] == "2"
    assert metrics["Last import"] == f"{imported_at:%Y-%m-%d}"


def test_home_page_links_to_working_pages(isolated_profile: Path) -> None:
    """Home links to every working page."""
    app = AppTest.from_file(str(LAUNCHER)).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    labels = [link.label for link in app.get("page_link")]
    assert labels == [
        "Import",
        "Validate",
        "Transactions",
        "Settings",
        "Reports",
        "Month close",
        "Recurring charges",
    ]


def _seed_home_summary(profile: Path) -> None:
    """Seed a validated expense, a refund and an income for the quick summary."""
    factory = build_session_factory(_profile_url(profile))
    with factory() as session:
        seed_neutral_data(session)
        account = Account(name="Demo", currency_code="EUR")
        session.add(account)
        session.commit()
        today = date.today()
        categories = list_categories(session)
        expense = next(c for c in categories if c.kind == CategoryKind.EXPENSE.value)
        income = next(c for c in categories if c.kind == CategoryKind.INCOME.value)
        session.add_all(
            [
                Transaction(
                    account_id=account.id,
                    operation_date=today,
                    value_date=today,
                    original_description="synthetic income",
                    normalized_description="synthetic income",
                    counterparty="Synthetic Employer",
                    amount_minor=5000,
                    balance_minor=0,
                    currency_code="EUR",
                    transaction_type=TransactionType.INCOME.value,
                    origin="manual",
                    status=TransactionStatus.VALIDATED.value,
                    category_id=income.id,
                    identity_key="summary-income",
                ),
                Transaction(
                    account_id=account.id,
                    operation_date=today,
                    value_date=today,
                    original_description="synthetic expense",
                    normalized_description="synthetic expense",
                    counterparty="Synthetic Shop",
                    amount_minor=-1000,
                    balance_minor=0,
                    currency_code="EUR",
                    transaction_type=TransactionType.EXPENSE.value,
                    origin="manual",
                    status=TransactionStatus.VALIDATED.value,
                    category_id=expense.id,
                    identity_key="summary-expense",
                ),
                Transaction(
                    account_id=account.id,
                    operation_date=today,
                    value_date=today,
                    original_description="synthetic refund",
                    normalized_description="synthetic refund",
                    counterparty="Synthetic Shop",
                    amount_minor=200,
                    balance_minor=0,
                    currency_code="EUR",
                    transaction_type=TransactionType.REFUND.value,
                    origin="manual",
                    status=TransactionStatus.VALIDATED.value,
                    category_id=expense.id,
                    identity_key="summary-refund",
                ),
            ]
        )
        session.commit()


def test_home_quick_summary_empty_profile(isolated_profile: Path) -> None:
    """A fresh profile shows the quick summary without any movement data."""
    app = AppTest.from_file(str(LAUNCHER)).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Quick summary" in [s.value for s in app.subheader]
    assert app.radio(key="home_quick_period").value == "year_to_date"
    assert app.radio(key="home_quick_breakdown").value == "category"
    assert "No validated income or expenses in this period yet." in [
        info.value for info in app.info
    ]


def test_home_quick_summary_renders_charts(isolated_profile: Path) -> None:
    """Validated movements render the charts and survive a breakdown switch."""
    _seed_home_summary(isolated_profile)

    app = AppTest.from_file(str(LAUNCHER)).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Quick summary" in [s.value for s in app.subheader]
    assert "No validated income or expenses in this period yet." not in [
        info.value for info in app.info
    ]
    app.radio(key="home_quick_breakdown").set_value("cost_center").run()
    assert not app.exception, f"App raised an exception: {app.exception}"


def test_home_quick_summary_fully_refunded_expense(isolated_profile: Path) -> None:
    """A zero balance is still charted and the pie says there is no net expense."""
    _seed_home_summary(isolated_profile)
    with build_session_factory(_profile_url(isolated_profile))() as session:
        for txn in session.query(Transaction):
            if txn.transaction_type == TransactionType.INCOME.value:
                session.delete(txn)
            elif txn.transaction_type == TransactionType.REFUND.value:
                txn.amount_minor = 1000
        session.commit()

    app = AppTest.from_file(str(LAUNCHER)).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "EUR: No net expenses in this period." in [c.value for c in app.caption]
    assert len(app.get("vega_lite_chart")) == 1
    assert not app.info


@pytest.mark.parametrize(
    ("page", "intro_key"),
    [
        (LAUNCHER, "home.intro"),
        (PAGES_DIR / "1_Import.py", "import.intro"),
        (PAGES_DIR / "2_Validate.py", "validate.intro"),
        (PAGES_DIR / "3_Transactions.py", "transactions.intro"),
        (PAGES_DIR / "4_Settings.py", "settings.intro"),
        (PAGES_DIR / "5_Reports.py", "reports.intro"),
        (PAGES_DIR / "6_Months.py", "months.intro"),
        (PAGES_DIR / "7_Recurring_charges.py", "recurring.intro"),
    ],
)
def test_page_opens_with_explanation(
    isolated_profile: Path, page: Path, intro_key: str
) -> None:
    """Every page explains itself right under its title."""
    app = AppTest.from_file(str(page)).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert app.caption[0].value == translate(intro_key, locale="en")


def test_import_page_renders(isolated_profile: Path) -> None:
    """The import page renders and reports that no account exists yet."""
    app = AppTest.from_file(str(PAGES_DIR / "1_Import.py")).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Import" in [h.value for h in app.header]
    infos = [info.value for info in app.info]
    assert "Create an account above before importing a statement." in infos


def test_validate_page_renders_empty_queue(isolated_profile: Path) -> None:
    """The validate page renders an empty queue message when nothing is pending."""
    app = AppTest.from_file(str(PAGES_DIR / "2_Validate.py")).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Validate" in [h.value for h in app.header]
    infos = [info.value for info in app.info]
    assert "Nothing to validate." in infos


def test_transactions_page_renders_empty(isolated_profile: Path) -> None:
    """The transactions page renders an empty message when there are no rows."""
    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Transactions" in [h.value for h in app.header]
    infos = [info.value for info in app.info]
    assert "No transactions match the filters." in infos


def _seed_demo_profile(db_path: Path) -> None:
    """Create a synthetic account and transaction in a temporary database."""
    factory = build_session_factory(f"sqlite:///{db_path}")

    with factory() as session:
        seed_neutral_data(session)
        account = Account(name="Demo", currency_code="EUR")
        session.add(account)
        session.commit()
        session.add(
            Transaction(
                account_id=account.id,
                operation_date=date(2024, 1, 15),
                value_date=date(2024, 1, 15),
                original_description="Synthetic demo movement",
                normalized_description="synthetic demo movement",
                counterparty="Demo Shop",
                amount_minor=-1234,
                balance_minor=0,
                currency_code="EUR",
                transaction_type=TransactionType.EXPENSE.value,
                origin="manual",
                status=TransactionStatus.PENDING.value,
                identity_key="demo-identity",
            )
        )
        session.commit()


def test_transactions_page_lists_rows(isolated_profile: Path) -> None:
    """The transactions page renders rows when the profile has transactions."""
    _seed_demo_profile(isolated_profile / "profile.db")

    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert len(app.info) == 0, "Expected a populated table, not an empty message"


def _profile_url(profile: Path) -> str:
    return f"sqlite:///{profile / 'profile.db'}"


def _add_pending(
    session,
    account: Account,
    *,
    amount_minor: int,
    identity: str,
    description: str = "synthetic movement",
    day: int = 15,
) -> Transaction:
    txn = Transaction(
        account_id=account.id,
        operation_date=date(2024, 1, day),
        value_date=date(2024, 1, day),
        original_description=description,
        normalized_description=description,
        counterparty="Synthetic Party",
        amount_minor=amount_minor,
        balance_minor=0,
        currency_code="EUR",
        transaction_type=(
            TransactionType.INCOME.value
            if amount_minor >= 0
            else TransactionType.EXPENSE.value
        ),
        origin="manual",
        status=TransactionStatus.PENDING.value,
        identity_key=identity,
    )
    session.add(txn)
    session.commit()
    return txn


def _seed_pending(profile: Path, amounts: list[int]) -> list[UUID]:
    factory = build_session_factory(_profile_url(profile))
    with factory() as session:
        seed_neutral_data(session)
        account = Account(name="Demo", currency_code="EUR")
        session.add(account)
        session.commit()
        return [
            _add_pending(
                session, account, amount_minor=amount, identity=f"pending-{index}"
            ).id
            for index, amount in enumerate(amounts)
        ]


def _category_index(profile: Path, kind: CategoryKind) -> int:
    factory = build_session_factory(_profile_url(profile))
    with factory() as session:
        categories = list_categories(session)
    position = next(i for i, c in enumerate(categories) if c.kind == kind.value)
    return position + 1


def _stored(profile: Path, txn_id: UUID) -> Transaction:
    factory = build_session_factory(_profile_url(profile))
    with factory() as session:
        txn = session.get(Transaction, txn_id)
        assert txn is not None
        session.expunge(txn)
        return txn


def _rules(profile: Path) -> list[Rule]:
    factory = build_session_factory(_profile_url(profile))
    with factory() as session:
        rules = list(session.execute(select(Rule)).scalars())
        session.expunge_all()
        return rules


def test_import_page_creates_account_with_holder(isolated_profile: Path) -> None:
    """A holder and an account can be created from the import page."""
    app = AppTest.from_file(str(PAGES_DIR / "1_Import.py")).run()
    app.text_input(key="new_holder_name").input("Ada")
    app.button(key="new_holder_submit").click().run()
    assert not app.exception, f"App raised an exception: {app.exception}"
    assert 'Holder "Ada" added.' in [s.value for s in app.toast]

    app.text_input(key="new_account_name").input("Checking")
    app.text_input(key="new_account_hint").input("0042")
    app.multiselect(key="new_account_holders").select(SimpleNamespace(name="Ada"))
    app.button(key="new_account_submit").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert app.selectbox(key="import_account").value.name == "Checking"
    assert 'Account "Checking" created.' in [s.value for s in app.toast]
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        account = session.execute(select(Account)).scalar_one()
        assert account.account_hint == "0042"
        assert account.currency_code == "EUR"
        assert session.execute(select(AccountHolder)).scalar_one().account_id == (
            account.id
        )


def test_import_page_reports_invalid_account(isolated_profile: Path) -> None:
    """Invalid account input shows an error instead of crashing."""
    app = AppTest.from_file(str(PAGES_DIR / "1_Import.py")).run()
    app.text_input(key="new_account_name").input("Checking")
    app.text_input(key="new_account_hint").input("12a")
    app.button(key="new_account_submit").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert app.error
    assert "Create an account above before importing a statement." in [
        info.value for info in app.info
    ]


def test_validate_confirm_requires_category(isolated_profile: Path) -> None:
    """Confirming an unclassified row without a category shows an error."""
    (txn_id,) = _seed_pending(isolated_profile, [-1000])

    app = AppTest.from_file(str(PAGES_DIR / "2_Validate.py")).run()
    assert app.selectbox(key=f"validate_{txn_id}_expense_category").value is None
    app.button(key=f"validate_{txn_id}_submit").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert [error.value for error in app.error] == [
        "Choose a category before confirming."
    ]
    assert _stored(isolated_profile, txn_id).status == TransactionStatus.PENDING.value


def test_validate_switching_type_clears_the_category_pick(
    isolated_profile: Path,
) -> None:
    """A category picked for one type is cleared when the type changes."""
    (txn_id,) = _seed_pending(isolated_profile, [-1000])
    expense_index = _category_index(isolated_profile, CategoryKind.EXPENSE)

    app = AppTest.from_file(str(PAGES_DIR / "2_Validate.py")).run()
    app.selectbox(key=f"validate_{txn_id}_expense_category").select_index(expense_index)
    app.selectbox(key=f"validate_{txn_id}_type").select(
        TransactionType.INCOME.value
    ).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    income_box = app.selectbox(key=f"validate_{txn_id}_income_category")
    assert income_box.value is None
    app.button(key=f"validate_{txn_id}_submit").click().run()
    assert [error.value for error in app.error] == [
        "Choose a category before confirming."
    ]
    assert _stored(isolated_profile, txn_id).status == TransactionStatus.PENDING.value


def test_validate_history_preselection_keeps_imported_refund(
    isolated_profile: Path,
) -> None:
    """Ambiguous refund history preselects a category under the refund type."""
    ids = _seed_pending(isolated_profile, [1000, 1100, 1200, 700])
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        first, second = [
            c.id
            for c in list_categories(session)
            if c.kind == CategoryKind.EXPENSE.value
        ][:2]
        for txn_id, category_id in zip(ids[:3], (first, first, second), strict=True):
            past = session.get(Transaction, txn_id)
            assert past is not None
            past.counterparty = "Fresh Market"
            past.category_id = category_id
            past.transaction_type = TransactionType.REFUND.value
            past.status = TransactionStatus.VALIDATED.value
        refund = session.get(Transaction, ids[3])
        assert refund is not None
        refund.counterparty = "Fresh Market"
        refund.transaction_type = TransactionType.REFUND.value
        refund.imported_type = TransactionType.REFUND.value
        session.commit()

    app = AppTest.from_file(str(PAGES_DIR / "2_Validate.py")).run()
    category_box = app.selectbox(key=f"validate_{ids[3]}_refund_category")
    assert category_box.value is not None
    assert category_box.value.id == first
    app.button(key=f"validate_{ids[3]}_submit").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    stored = _stored(isolated_profile, ids[3])
    assert stored.status == TransactionStatus.VALIDATED.value
    assert stored.transaction_type == TransactionType.REFUND.value
    assert stored.category_id == first


def test_validate_offers_only_categories_that_fit_the_type(
    isolated_profile: Path,
) -> None:
    """An income row lists income categories only, sorted by translated name."""
    (txn_id,) = _seed_pending(isolated_profile, [500])

    app = AppTest.from_file(str(PAGES_DIR / "2_Validate.py")).run()
    options = app.selectbox(key=f"validate_{txn_id}_income_category").options[1:]

    assert options
    assert options == sorted(options, key=str.casefold)
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        expense_labels = {
            category_label(c)
            for c in list_categories(session)
            if c.kind == CategoryKind.EXPENSE.value
        }
    assert not expense_labels & set(options)


def test_validate_defaults_to_personal_cost_center_without_banner(
    isolated_profile: Path,
) -> None:
    """Built-in cost centers hide the banner and Personal is preselected."""
    (txn_id,) = _seed_pending(isolated_profile, [-1000])
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        by_key = {c.name_key: c.id for c in list_cost_centers(session)}
        for account in session.execute(select(Account)).scalars():
            account.default_cost_center_id = by_key["costcenter.household"]
        session.commit()

    app = AppTest.from_file(str(PAGES_DIR / "2_Validate.py")).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    selected = app.selectbox(key=f"validate_{txn_id}_cost_center").value
    assert selected is not None
    assert selected.id == by_key["costcenter.personal"]
    assert not any("cost center" in info.value for info in app.info)


def test_validate_banner_when_no_active_cost_center(isolated_profile: Path) -> None:
    """With every cost center deactivated the banner asks to activate one."""
    _seed_pending(isolated_profile, [-1000])
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        for cost_center in list_cost_centers(session):
            cost_center.is_active = False
        session.commit()

    app = AppTest.from_file(str(PAGES_DIR / "2_Validate.py")).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert any(info.value.startswith("No active cost center.") for info in app.info)


def test_incompatible_category_error_is_plain_and_translated() -> None:
    """The kind mismatch error reads in plain words in both languages."""
    err = ValidationError("x", "errors.category.is_income")
    set_active_locale("en")
    assert error_text(err) == "This category is for income, not expenses."
    set_active_locale("es")
    try:
        assert error_text(err) == "Esta categoría es de ingresos, no de gastos."
    finally:
        set_active_locale("en")


def test_validate_rule_uses_edited_pattern(isolated_profile: Path) -> None:
    """The rule pattern can be edited before the correction is submitted."""
    (txn_id,) = _seed_pending(isolated_profile, [-1000])
    seeded_rule_ids = {rule.id for rule in _rules(isolated_profile)}
    expense_index = _category_index(isolated_profile, CategoryKind.EXPENSE)

    app = AppTest.from_file(str(PAGES_DIR / "2_Validate.py")).run()
    app.selectbox(key=f"validate_{txn_id}_expense_category").select_index(expense_index)
    app.checkbox(key=f"validate_{txn_id}_create_rule").check()
    app.text_input(key=f"validate_{txn_id}_pattern").input("custom pattern")
    app.button(key=f"validate_{txn_id}_submit").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    new_rules = [r for r in _rules(isolated_profile) if r.id not in seeded_rule_ids]
    assert [rule.pattern for rule in new_rules] == ["custom pattern"]
    stored = _stored(isolated_profile, txn_id)
    assert stored.status == TransactionStatus.VALIDATED.value
    with build_session_factory(_profile_url(isolated_profile))() as session:
        personal_id = next(
            center.id
            for center in list_cost_centers(session)
            if center.name_key == "costcenter.personal"
        )
    assert stored.cost_center_id == personal_id
    assert new_rules[0].cost_center_id == personal_id
    assert new_rules[0].category_id == stored.category_id


def test_validate_type_against_direction_reports_the_rule_was_not_created(
    isolated_profile: Path,
) -> None:
    """Choosing refund for a purchase validates it and explains the missing rule."""
    (txn_id,) = _seed_pending(isolated_profile, [-1000])
    rule_ids = {rule.id for rule in _rules(isolated_profile)}

    app = AppTest.from_file(str(PAGES_DIR / "2_Validate.py")).run()
    app.selectbox(key=f"validate_{txn_id}_type").set_value("refund").run()
    app.selectbox(key=f"validate_{txn_id}_refund_category").select_index(1)
    app.checkbox(key=f"validate_{txn_id}_create_rule").check()
    app.button(key=f"validate_{txn_id}_submit").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    stored = _stored(isolated_profile, txn_id)
    assert stored.status == TransactionStatus.VALIDATED.value
    assert stored.transaction_type == "refund"
    assert {rule.id for rule in _rules(isolated_profile)} == rule_ids
    assert [w.value for w in app.warning] == [
        "The rule was not created because the type does not match the movement's "
        "direction."
    ]


def test_validate_hides_rows_with_open_pair_proposal(isolated_profile: Path) -> None:
    """Both legs of a proposed transfer leave the queue until the pair is decided."""
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seed_neutral_data(session)
        source_account = Account(name="Source", currency_code="EUR")
        target_account = Account(name="Target", currency_code="EUR")
        session.add_all([source_account, target_account])
        session.commit()
        outgoing = _add_pending(
            session, source_account, amount_minor=-5000, identity="out"
        ).id
        incoming = _add_pending(
            session, target_account, amount_minor=5000, identity="in"
        ).id
        other = _add_pending(
            session, source_account, amount_minor=-123, identity="other"
        ).id

    app = AppTest.from_file(str(PAGES_DIR / "2_Validate.py")).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Internal transfer proposals" in [s.value for s in app.subheader]
    type_keys = {selectbox.key for selectbox in app.selectbox}
    assert f"validate_{other}_type" in type_keys
    assert f"validate_{outgoing}_type" not in type_keys
    assert f"validate_{incoming}_type" not in type_keys


def test_validate_queue_is_limited_to_one_page(isolated_profile: Path) -> None:
    """A long queue renders one page of rows and says so."""
    _seed_pending(isolated_profile, [-(100 + index) for index in range(30)])

    app = AppTest.from_file(str(PAGES_DIR / "2_Validate.py")).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    type_keys = [sb.key for sb in app.selectbox if sb.key.endswith("_type")]
    assert len(type_keys) == QUEUE_PAGE_SIZE
    assert any(
        "Showing the first 25 of 30 pending movements." in caption.value
        for caption in app.caption
    )


def test_transactions_page_reports_limit(isolated_profile: Path) -> None:
    """The transactions page says when the listing hit its row limit."""
    _seed_pending(isolated_profile, [-1] * 500)

    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert any(
        "Showing only the 500 most recent matching movements." in caption.value
        for caption in app.caption
    )


def test_validate_preselects_history_type(isolated_profile: Path) -> None:
    """An applied history suggestion also preselects its transaction type."""
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seed_neutral_data(session)
        account = Account(name="Demo", currency_code="EUR")
        session.add(account)
        session.commit()
        savings = next(
            category
            for category in list_categories(session)
            if category.name_key == "category.savings"
        )
        history = _add_pending(session, account, amount_minor=-2000, identity="old")
        history.transaction_type = TransactionType.SAVINGS_INVESTMENT.value
        history.category_id = savings.id
        history.status = TransactionStatus.VALIDATED.value
        session.commit()
        savings_id = savings.id
        pending_id = _add_pending(
            session, account, amount_minor=-3000, identity="new", day=20
        ).id

    app = AppTest.from_file(str(PAGES_DIR / "2_Validate.py")).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert app.selectbox(key=f"validate_{pending_id}_type").value == (
        TransactionType.SAVINGS_INVESTMENT.value
    )
    assert (
        app.selectbox(key=f"validate_{pending_id}_savings_investment_category").value.id
        == savings_id
    )


def _seed_import(isolated_profile: Path) -> None:
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seed_neutral_data(session)
        account = Account(name="Demo", currency_code="EUR")
        session.add(account)
        session.commit()
        session.add(Import(account_id=account.id, file_name="demo.xls", file_hash="h"))
        session.commit()


def test_import_revert_requires_selection_and_confirmation(
    isolated_profile: Path,
) -> None:
    """No import is preselected; the button waits for the confirmation."""
    _seed_import(isolated_profile)
    factory = build_session_factory(_profile_url(isolated_profile))

    app = AppTest.from_file(str(PAGES_DIR / "1_Import.py")).run()
    assert not app.exception, f"App raised an exception: {app.exception}"
    assert app.selectbox(key="revert_import_select").value is None
    assert not [b for b in app.button if b.label == "Revert import"]

    with factory() as session:
        import_row = session.execute(select(Import)).scalar_one()
        session.expunge(import_row)
    app.selectbox(key="revert_import_select").set_value(import_row).run()
    assert "Rules you created from validations stay." in [m.value for m in app.markdown]
    revert = next(b for b in app.button if b.label == "Revert import")
    assert revert.disabled
    with factory() as session:
        assert session.execute(select(Import)).first() is not None

    app.checkbox(key=f"revert_confirm_{import_row.id}").check().run()
    revert = next(b for b in app.button if b.label == "Revert import")
    assert not revert.disabled
    revert.click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert any(s.value.startswith("Import reverted:") for s in app.toast)
    with factory() as session:
        assert session.execute(select(Import)).first() is None


def test_import_page_translates_skipped_row_warnings(isolated_profile: Path) -> None:
    """Skipped-row warnings appear with their count in the profile's language."""
    _seed_import(isolated_profile)
    with build_session_factory(_profile_url(isolated_profile))() as session:
        set_language(session, "es")
    app = AppTest.from_file(str(PAGES_DIR / "1_Import.py"))
    app.session_state["import_summary"] = ImportSummary(
        first_transaction_date=None,
        last_transaction_date=None,
        rows_read=0,
        new_count=0,
        duplicate_count=0,
        truncated_count=0,
        warnings=(
            ParserWarning("import.warning.skipped_state", 2),
            ParserWarning("import.warning.skipped_type", 3),
        ),
        near_duplicates=(),
    )
    try:
        app.run()
    finally:
        set_active_locale("en")

    assert not app.exception, f"App raised an exception: {app.exception}"
    shown = [m.value for m in app.markdown]
    assert "- 2 fila(s) omitida(s): el movimiento no está completado." in shown
    assert "- 3 fila(s) omitida(s): el tipo no se reconoce." in shown


def test_import_page_reports_empty_holder(isolated_profile: Path) -> None:
    """An empty holder name shows an error and no success message."""
    app = AppTest.from_file(str(PAGES_DIR / "1_Import.py")).run()
    app.button(key="new_holder_submit").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert [e.value for e in app.error] == ["Enter the holder's name."]
    assert not app.toast


def test_validate_has_one_submit_button_with_help(isolated_profile: Path) -> None:
    """Each queue row has a single, explained Validate button."""
    (txn_id,) = _seed_pending(isolated_profile, [-1000])

    app = AppTest.from_file(str(PAGES_DIR / "2_Validate.py")).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    buttons = [b for b in app.button if b.key and b.key.startswith("validate_")]
    assert [(b.key, b.label) for b in buttons] == [
        (f"validate_{txn_id}_submit", "Validate")
    ]
    assert "validated with the type" in buttons[0].help


def test_validate_success_message_survives_the_rerun(isolated_profile: Path) -> None:
    """Validating a movement shows a confirmation on the page that follows."""
    (txn_id,) = _seed_pending(isolated_profile, [-1000])
    expense_index = _category_index(isolated_profile, CategoryKind.EXPENSE)

    app = AppTest.from_file(str(PAGES_DIR / "2_Validate.py")).run()
    app.selectbox(key=f"validate_{txn_id}_expense_category").select_index(expense_index)
    app.button(key=f"validate_{txn_id}_submit").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert [s.value for s in app.toast] == ["Movement validated."]
    assert _stored(isolated_profile, txn_id).status == TransactionStatus.VALIDATED.value
    app.run()
    assert not app.toast, "the message is shown once"


def test_validate_rule_validates_every_matching_pending_row(
    isolated_profile: Path,
) -> None:
    """Creating a rule clears all matching rows and says how many it handled."""
    ids = _seed_pending(isolated_profile, [-1000, -1100, -1200])
    expense_index = _category_index(isolated_profile, CategoryKind.EXPENSE)

    app = AppTest.from_file(str(PAGES_DIR / "2_Validate.py")).run()
    app.selectbox(key=f"validate_{ids[0]}_expense_category").select_index(expense_index)
    app.checkbox(key=f"validate_{ids[0]}_create_rule").check()
    app.button(key=f"validate_{ids[0]}_submit").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert [s.value for s in app.toast] == [
        "Movement validated.",
        "Rule created. It classified and validated 2 other pending movements.",
    ]
    for txn_id in ids:
        stored = _stored(isolated_profile, txn_id)
        assert stored.status == TransactionStatus.VALIDATED.value
    assert not [
        sb for sb in app.selectbox if sb.key and sb.key.endswith("_category")
    ], "the queue is empty"


def _seed_rule_validated(profile: Path) -> UUID:
    """Create one pending movement and validate it through a user rule."""
    (txn_id,) = _seed_pending(profile, [-1000])
    factory = build_session_factory(_profile_url(profile))
    with factory() as session:
        expense = next(
            c for c in list_categories(session) if c.kind == CategoryKind.EXPENSE.value
        )
        create_rule(
            session,
            RuleSpec(
                priority=0,
                mode="contains",
                pattern="synthetic party",
                transaction_type="expense",
                category_id=expense.id,
                cost_center_id=None,
                person_id=None,
                amount_min_minor=None,
                amount_max_minor=None,
                day_of_month_min=None,
                day_of_month_max=None,
                is_active=True,
            ),
        )
    return txn_id


def test_transactions_filter_shows_rule_validated_and_sends_back(
    isolated_profile: Path,
) -> None:
    """The rule-validated filter lists the rows and can return one to the queue."""
    txn_id = _seed_rule_validated(isolated_profile)
    assert _stored(isolated_profile, txn_id).validated_by_rule is True

    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()
    app.selectbox(key="transactions_status").select("validated_by_rule").run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert len(app.dataframe) == 1
    assert app.dataframe[0].value["Status"].tolist() == ["Validated by rule"]

    app.button(key="transactions_send_back_button").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Movement sent back to the Validate queue." in [s.value for s in app.toast]
    stored = _stored(isolated_profile, txn_id)
    assert stored.status == TransactionStatus.PENDING.value
    assert stored.validated_by_rule is False


SETTINGS_PAGE = PAGES_DIR / "4_Settings.py"


@pytest.fixture(autouse=True)
def _reset_locale() -> None:
    """Keep the process-wide active language from leaking between tests."""
    yield
    set_active_locale("en")


def test_validate_page_notice_without_owner_cost_center(
    isolated_profile: Path,
) -> None:
    """Validate points to Settings only when no active cost center exists."""
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seed_neutral_data(session)
        for center in list_cost_centers(session):
            set_cost_center_active(session, center.id, active=False)

    app = AppTest.from_file(str(LAUNCHER)).run()
    app.switch_page("pages/2_Validate.py").run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    infos = [info.value for info in app.info]
    assert any("cost center" in text for text in infos)
    assert "Open Settings" in [link.label for link in app.get("page_link")]


def test_validate_page_notice_disappears_with_cost_center(
    isolated_profile: Path,
) -> None:
    """The built-in Personal and Household cost centers keep the notice away."""
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seed_neutral_data(session)

    app = AppTest.from_file(str(LAUNCHER)).run()
    app.switch_page("pages/2_Validate.py").run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert not any("cost center" in info.value for info in app.info)
    assert app.get("page_link") == []


def test_settings_page_renders_seed_items_with_help(isolated_profile: Path) -> None:
    """Settings lists seed items and shows their descriptions."""
    app = AppTest.from_file(str(SETTINGS_PAGE)).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Settings" in [h.value for h in app.header]
    section = app.radio(key="settings_section")
    assert section.value == "cost_centers"
    assert list(section.options) == [
        "Cost centers",
        "Categories",
        "Rules",
        "Templates",
        "Recurring charges",
        "Backup",
    ]
    captions = [caption.value for caption in app.caption]
    assert (
        "Movements shared by everyone at home: rent or mortgage, bills and groceries."
        in captions
    )
    _open_section(app, "categories")
    captions = [caption.value for caption in app.caption]
    assert "Groceries, restaurants and takeaway." in captions
    labels = [expander.label for expander in app.expander]
    assert "Rental expenses " in labels or "Rental expenses" in labels


def test_settings_creates_and_deactivates_cost_center(isolated_profile: Path) -> None:
    """A cost center can be created, renamed, deactivated and reactivated."""
    app = AppTest.from_file(str(SETTINGS_PAGE)).run()
    app.button(key="settings_cost_center_create_toggle").click().run()
    app.text_input[1].input("Flat A")
    app.button(key="settings_cost_center_create_submit").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert 'Cost center "Flat A" created.' in [s.value for s in app.toast]
    flat = next(e for e in app.expander if e.label.startswith("Flat A"))
    assert flat is not None

    key = next(b.key for b in app.button if b.key and b.key.endswith("_toggle"))
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        created = session.execute(
            select(CostCenter).where(CostCenter.custom_name == "Flat A")
        ).scalar_one()
    toggle = app.button(key=f"settings_cc_{created.id}_toggle")
    toggle.click().run()
    assert not app.exception, f"App raised an exception: {app.exception}"
    with factory() as session:
        assert not session.get(CostCenter, created.id).is_active
    assert any(e.label.startswith("Flat A (inactive)") for e in app.expander)

    app.button(key=f"settings_cc_{created.id}_toggle").click().run()
    with factory() as session:
        assert session.get(CostCenter, created.id).is_active
    assert key


def test_settings_shows_help_for_cost_centers_and_categories(
    isolated_profile: Path,
) -> None:
    """Each catalog list explains its concept and points to the user guide."""
    app = AppTest.from_file(str(SETTINGS_PAGE)).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    cost_center_help = next(
        caption.value
        for caption in app.caption
        if caption.value.startswith("A cost center answers")
    )
    assert "who or what does this belong to?" in cost_center_help
    assert "docs/usage.md" in cost_center_help
    assert "Cost centers and categories" in cost_center_help
    assert not any(expander.label.startswith("Work") for expander in app.expander)

    _open_section(app, "categories")
    category_help = next(
        caption.value
        for caption in app.caption
        if caption.value.startswith("A category answers")
    )
    assert "what type of movement is it?" in category_help
    assert "docs/usage.md" in category_help
    assert "Cost centers and categories" in category_help


def test_settings_delete_message_names_usage_and_places(
    isolated_profile: Path,
) -> None:
    """A used cost center says what uses it, how many, and where to change it."""
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seed_neutral_data(session)
        personal = (
            session.query(CostCenter).filter_by(name_key="costcenter.personal").one()
        )
        category = next(
            category
            for category in list_categories(session)
            if category.kind == CategoryKind.EXPENSE.value
        )
        for pattern, active in (("synthetic", True), ("other", False)):
            create_rule(
                session,
                RuleSpec(
                    priority=0,
                    mode="contains",
                    pattern=pattern,
                    transaction_type="expense",
                    category_id=category.id,
                    cost_center_id=personal.id,
                    person_id=None,
                    amount_min_minor=None,
                    amount_max_minor=None,
                    day_of_month_min=None,
                    day_of_month_max=None,
                    is_active=active,
                ),
            )

    app = AppTest.from_file(str(SETTINGS_PAGE)).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    message = next(c.value for c in app.caption if "2 rule(s)" in c.value)
    assert "0 movement(s), 2 rule(s), 0 template(s) and 0 account default(s)" in message
    assert "Settings → Rules" in message
    assert "Account defaults cannot be changed in the app yet" in message
    assert "Import →" not in message


def test_settings_rejects_duplicate_cost_center(isolated_profile: Path) -> None:
    """A duplicate name shows an error instead of crashing."""
    app = AppTest.from_file(str(SETTINGS_PAGE)).run()
    app.button(key="settings_cost_center_create_toggle").click().run()
    app.text_input[1].input("Household")
    app.button(key="settings_cost_center_create_submit").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert any("already in use" in e.value for e in app.error)


def test_settings_shows_catalog_errors_in_spanish(isolated_profile: Path) -> None:
    """A catalog error is shown in the chosen interface language."""
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seed_neutral_data(session)
        set_language(session, "es")
    app = AppTest.from_file(str(SETTINGS_PAGE)).run()
    app.button(key="settings_cost_center_create_toggle").click().run()
    app.text_input[1].input("Household")
    app.button(key="settings_cost_center_create_submit").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert [e.value for e in app.error] == ['El nombre "Household" ya está en uso.']


def test_settings_rule_editor_keeps_inactive_cost_center(
    isolated_profile: Path,
) -> None:
    """Editing a rule never swaps its inactive cost center for another one."""
    _seed_pending(isolated_profile, [])
    rule = next(r for r in _rules(isolated_profile) if r.pattern == "salary")
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        flat = create_cost_center(session, "Flat A")
        flat_id = flat.id
        stored = session.get(Rule, rule.id)
        stored.cost_center_id = flat_id
        session.commit()
        set_rule_active(session, rule.id, active=False)
        set_cost_center_active(session, flat_id, active=False)

    app = AppTest.from_file(str(SETTINGS_PAGE)).run()
    _open_section(app, "rules")
    selector = app.selectbox(key=f"settings_rule_{rule.id}_cost_center")
    assert selector.value is not None
    assert selector.value.id == flat_id

    app.text_input(key=f"settings_rule_{rule.id}_pattern").input("wages")
    app.button(
        key=f"FormSubmitter:settings_rule_{rule.id}_edit-Save rule"
    ).click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    saved = next(r for r in _rules(isolated_profile) if r.id == rule.id)
    assert saved.cost_center_id == flat_id


def _open_section(app: AppTest, name: str) -> None:
    """Choose a Settings section the way the owner does."""
    app.radio(key="settings_section").set_value(name).run()
    assert not app.exception, f"App raised an exception: {app.exception}"


def test_settings_rule_error_stays_in_rules_section(
    isolated_profile: Path,
) -> None:
    """A failed rule save keeps the owner in Rules with the error on screen."""
    _seed_pending(isolated_profile, [])
    rule = next(r for r in _rules(isolated_profile) if r.pattern == "salary")
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        flat = create_cost_center(session, "Flat A")
        stored = session.get(Rule, rule.id)
        stored.cost_center_id = flat.id
        session.commit()
        set_rule_active(session, rule.id, active=False)
        set_cost_center_active(session, flat.id, active=False)

    app = AppTest.from_file(str(SETTINGS_PAGE)).run()
    _open_section(app, "rules")
    app.text_input(key=f"settings_rule_{rule.id}_pattern").input("wages")
    app.button(
        key=f"FormSubmitter:settings_rule_{rule.id}_edit-Save rule"
    ).click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert app.radio(key="settings_section").value == "rules"
    assert any("no longer active" in e.value for e in app.error)


def test_settings_success_stays_in_categories_section(
    isolated_profile: Path,
) -> None:
    """A saved category shows its message without leaving Categories."""
    app = AppTest.from_file(str(SETTINGS_PAGE)).run()
    _open_section(app, "categories")
    app.button(key="settings_category_create_toggle").click().run()
    app.text_input(key="settings_category_create_0_name").input("Flat A taxes")
    app.button(key="settings_category_create_submit").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert app.radio(key="settings_section").value == "categories"
    assert 'Category "Flat A taxes" created.' in [s.value for s in app.toast]
    assert "settings_category_create_submit" not in [b.key for b in app.button]
    # The create widgets are replaced by new, empty ones under new keys, so
    # the browser cannot send the previous values back.
    app.button(key="settings_category_create_toggle").click().run()
    keys = {widget.key for widget in app.text_input}
    assert "settings_category_create_0_name" not in keys
    assert app.text_input(key="settings_category_create_1_name").value == ""


def test_settings_creates_category(isolated_profile: Path) -> None:
    """An income category with a source can be created from the page."""
    app = AppTest.from_file(str(SETTINGS_PAGE)).run()
    _open_section(app, "categories")
    app.button(key="settings_category_create_toggle").click().run()
    app.text_input(key="settings_category_create_0_name").input("Flat A rent")
    app.selectbox(key="settings_category_create_0_kind").select("income")
    app.selectbox(key="settings_category_create_0_source").select("rental")
    app.text_input(key="settings_category_create_0_months").input("12")
    app.button(key="settings_category_create_submit").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert 'Category "Flat A rent" created.' in [s.value for s in app.toast]
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        created = session.execute(
            select(Category).where(Category.custom_name == "Flat A rent")
        ).scalar_one()
        assert created.kind == "income"
        assert created.income_source == "rental"
        assert created.default_proration_months == PRORATION_MONTHS


def test_settings_edits_and_deactivates_rule(isolated_profile: Path) -> None:
    """A seed rule can be edited and deactivated from the Rules tab."""
    _seed_pending(isolated_profile, [])
    rule = next(r for r in _rules(isolated_profile) if r.pattern == "salary")
    app = AppTest.from_file(str(SETTINGS_PAGE)).run()
    _open_section(app, "rules")

    app.text_input(key=f"settings_rule_{rule.id}_pattern").input("wages")
    app.button(
        key=f"FormSubmitter:settings_rule_{rule.id}_edit-Save rule"
    ).click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert any("Rule saved" in s.value for s in app.toast)
    assert (
        next(r for r in _rules(isolated_profile) if r.id == rule.id).pattern == "wages"
    )

    app.button(key=f"settings_rule_{rule.id}_toggle").click().run()
    assert not app.exception, f"App raised an exception: {app.exception}"
    assert not next(r for r in _rules(isolated_profile) if r.id == rule.id).is_active


def test_language_switch_is_saved_and_applied(isolated_profile: Path) -> None:
    """Choosing Spanish is stored in the profile and translates every page."""
    app = AppTest.from_file(str(LAUNCHER)).run()
    assert "Home" in [h.value for h in app.header]

    app.sidebar.selectbox(key="language_selector").select("es").run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Inicio" in [h.value for h in app.header]
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        assert get_language(session) == "es"

    # A fresh run (a new session on the same profile) keeps the language, and
    # pages that were already built follow it.
    set_active_locale("en")
    validate = AppTest.from_file(str(PAGES_DIR / "2_Validate.py")).run()
    assert "Validar" in [h.value for h in validate.header]
    settings = AppTest.from_file(str(SETTINGS_PAGE)).run()
    assert "Ajustes" in [h.value for h in settings.header]


def test_default_language_when_unset(isolated_profile: Path) -> None:
    """Without a saved choice the interface stays in English."""
    app = AppTest.from_file(str(LAUNCHER)).run()

    assert app.sidebar.selectbox(key="language_selector").value == "en"
    assert "Home" in [h.value for h in app.header]


def test_settings_edits_cost_center_description(isolated_profile: Path) -> None:
    """A description typed in Settings is saved and shown under the item."""
    app = AppTest.from_file(str(SETTINGS_PAGE)).run()
    app.button(key="settings_cost_center_create_toggle").click().run()
    app.text_input[1].input("Home")
    app.text_area(key="settings_cost_center_create_description").input("Rent")
    app.button(key="settings_cost_center_create_submit").click().run()
    assert not app.exception, f"App raised an exception: {app.exception}"
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        home = session.execute(
            select(CostCenter).where(CostCenter.custom_name == "Home")
        ).scalar_one()
    assert home.description == "Rent"

    field = app.text_area(key=f"settings_cc_{home.id}_description")
    field.input("Rent, electricity and groceries")
    app.button(key=f"FormSubmitter:settings_cc_{home.id}_rename-Save").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    with factory() as session:
        stored = session.get(CostCenter, home.id)
        assert stored.description == "Rent, electricity and groceries"
    assert "Rent, electricity and groceries" in [c.value for c in app.caption]


def test_settings_edits_category_description(isolated_profile: Path) -> None:
    """A seed category keeps its name and gains its own description."""
    app = AppTest.from_file(str(SETTINGS_PAGE)).run()
    _open_section(app, "categories")
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seeded = session.execute(
            select(Category).where(Category.name_key == "category.food")
        ).scalar_one()
    app.text_area(key=f"settings_cat_{seeded.id}_description").input("Only groceries")
    app.button(key=f"settings_cat_{seeded.id}_save").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    with factory() as session:
        stored = session.get(Category, seeded.id)
        assert stored.description == "Only groceries"
        assert stored.custom_name is None
    assert "Only groceries" in [c.value for c in app.caption]


def test_transactions_page_filters_by_catalog(isolated_profile: Path) -> None:
    """Category, cost center and fixed/variable filters narrow the table."""
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seed_neutral_data(session)
        account = _account(session)
        rent = Category(
            custom_name="Home rent", kind="expense", nature="fixed", is_active=True
        )
        food = Category(
            custom_name="Home food", kind="expense", nature="variable", is_active=True
        )
        session.add_all([rent, food])
        session.commit()
        home = create_cost_center(session, "Home", "Household costs")
        _transaction(
            session,
            account=account,
            description="rent a",
            category=rent,
            cost_center=home,
        )
        _transaction(
            session,
            account=account,
            description="food b",
            category=food,
            cost_center=home,
        )
        _transaction(session, account=account, description="other c")

    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()
    assert len(app.dataframe[0].value) == EXPECTED_ALL_ROWS

    app.selectbox(key="transactions_nature").select("fixed").run()
    assert not app.exception, f"App raised an exception: {app.exception}"
    assert app.dataframe[0].value["Description"].tolist() == ["rent a"]

    app.selectbox(key="transactions_nature").select(None).run()
    category_box = app.multiselect(key="transactions_category")
    category_box.select("Home food").run()
    assert app.dataframe[0].value["Description"].tolist() == ["food b"]

    app.multiselect(key="transactions_category").set_value([]).run()
    center_box = app.multiselect(key="transactions_cost_center")
    center_box.select("Home").run()
    assert not app.exception, f"App raised an exception: {app.exception}"
    assert len(app.dataframe[0].value) == EXPECTED_HOME_ROWS
    assert "Household costs" in [c.value for c in app.caption]


def test_transactions_page_has_date_and_income_source_controls(
    isolated_profile: Path,
) -> None:
    """The page exposes the date-range shortcut and income source filters."""
    _seed_pending(isolated_profile, [-1000])

    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    shortcut = app.selectbox(key="transactions_date_shortcut")
    assert shortcut.value is None
    assert list(shortcut.options) == [
        "All dates",
        "Custom range",
        "This month",
        "Last month",
        "This year",
        "Last year",
    ]
    income = app.selectbox(key="transactions_income_source")
    assert income.value is None
    assert list(income.options) == [
        "All income sources",
        "Work",
        "Benefit",
        "Rental",
        "Other",
    ]


def test_transactions_page_puts_search_first_and_filters_in_expander(
    isolated_profile: Path,
) -> None:
    """Search comes first, the filters sit in a collapsed expander with a count."""
    _seed_pending(isolated_profile, [-1000, -2000])

    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert app.text_input[0].key == "transactions_query"
    labels = [e.label for e in app.expander]
    assert labels[:2] == ["Advanced search", "New manual entry"]
    assert not [c.value for c in app.caption if "Active advanced filters" in c.value]

    app.selectbox(key="transactions_status").select("pending").run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    notes = [c.value for c in app.caption if "Active advanced filters" in c.value]
    assert notes == ["Active advanced filters: 1"]


def test_transactions_active_filter_count_skips_empty_custom_range(
    isolated_profile: Path,
) -> None:
    """A custom period without dates narrows nothing and is not counted."""
    _seed_pending(isolated_profile, [-1000, -2000])

    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()
    app.selectbox(key="transactions_date_shortcut").select("custom").run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert not [c.value for c in app.caption if "Active advanced filters" in c.value]

    app.date_input(key="transactions_date_from").set_value(date(2020, 1, 1)).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    notes = [c.value for c in app.caption if "Active advanced filters" in c.value]
    assert notes == ["Active advanced filters: 1"]

    app.selectbox(key="transactions_date_shortcut").select("this_month").run()

    notes = [c.value for c in app.caption if "Active advanced filters" in c.value]
    assert notes == ["Active advanced filters: 1"]


def test_transactions_page_shows_totals(isolated_profile: Path) -> None:
    """Without refunds the page shows a zero refunds total."""
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seed_neutral_data(session)
        account = _account(session)
        _transaction(session, account=account, amount_minor=-1000, description="a")
        _transaction(session, account=account, amount_minor=-2000, description="b")
        _transaction(session, account=account, amount_minor=5000, description="c")

    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    metrics = {m.label: m.value for m in app.metric}
    assert metrics == {
        "Movements": "3",
        "Income": "50.00 EUR",
        "Refunds": "0.00 EUR",
        "Expenses": "-30.00 EUR",
        "Balance": "20.00 EUR",
    }


def test_transactions_page_totals_show_refunds_apart_from_gross_expenses(
    isolated_profile: Path,
) -> None:
    """Refunds have their own total and do not reduce Expenses."""
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seed_neutral_data(session)
        account = _account(session)
        _transaction(session, account=account, amount_minor=-10_000, description="a")
        _transaction(
            session,
            account=account,
            amount_minor=2_000,
            description="b",
            transaction_type=TransactionType.REFUND,
        )

    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    metrics = {m.label: m.value for m in app.metric}
    assert metrics == {
        "Movements": "2",
        "Income": "0.00 EUR",
        "Refunds": "20.00 EUR",
        "Expenses": "-100.00 EUR",
        "Balance": "-80.00 EUR",
    }


def test_reports_page_renders_both_reports(isolated_profile: Path) -> None:
    """The Reports page renders the yearly summary and cost-center view."""
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seed_neutral_data(session)
        account = _account(session)
        categories = list_categories(session)
        expense = next(c for c in categories if c.kind == "expense")
        income = next(c for c in categories if c.kind == "income")
        home = next(
            cc
            for cc in session.execute(select(CostCenter)).scalars()
            if cc.name_key == "costcenter.household"
        )
        _transaction(
            session,
            account=account,
            category=expense,
            cost_center=home,
            amount_minor=-1000,
            transaction_type=TransactionType.EXPENSE,
            status=TransactionStatus.VALIDATED,
            operation_date=date(2024, 3, 15),
        )
        _transaction(
            session,
            account=account,
            category=income,
            cost_center=home,
            amount_minor=5000,
            transaction_type=TransactionType.INCOME,
            status=TransactionStatus.VALIDATED,
            operation_date=date(2024, 3, 15),
        )

    app = AppTest.from_file(str(PAGES_DIR / "5_Reports.py")).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Reports" in [h.value for h in app.header]
    metrics = {m.label: m.value for m in app.metric}
    assert metrics["All cost centers · Income"] == "50.00 EUR"
    assert metrics["All cost centers · Expenses"] == "-10.00 EUR"
    assert metrics["All cost centers · Balance"] == "40.00 EUR"
    assert any(
        download.label == "Download yearly summary (CSV)"
        for download in app.get("download_button")
    )


def test_reports_page_renders_income_view(isolated_profile: Path) -> None:
    """The income view lists holders, unattributed income and the total.

    It follows the yearly summary's year and leaves out pending movements.
    """
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seed_neutral_data(session)
        account = _account(session)
        work = _category(
            session,
            key="category.work",
            kind=CategoryKind.INCOME,
            income_source="work",
        )
        ada = _person(session, name="Ada")
        for amount, person, status, when in (
            (5000, ada, TransactionStatus.VALIDATED, date(2024, 3, 15)),
            (300, None, TransactionStatus.VALIDATED, date(2024, 4, 15)),
            (700, None, TransactionStatus.PENDING, date(2024, 5, 15)),
            (900, ada, TransactionStatus.VALIDATED, date(2023, 5, 15)),
        ):
            _transaction(
                session,
                account=account,
                category=work,
                person=person,
                amount_minor=amount,
                transaction_type=TransactionType.INCOME,
                status=status,
                operation_date=when,
            )

    app = AppTest.from_file(str(PAGES_DIR / "5_Reports.py")).run()
    app.selectbox(key="reports_year").set_value(2024).run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Income view" in [s.value for s in app.subheader]
    frames = [df.value.to_dict("records") for df in app.dataframe]
    rows = next(f for f in frames if f and "Holder" in f[0])
    assert [(r["Holder"], r["Earned"]) for r in rows] == [
        ("Ada", "50.00"),
        ("Unattributed", "3.00"),
        ("Total", "53.00"),
    ]
    assert any(
        d.label == "Download income by holder (CSV)" for d in app.get("download_button")
    )


def test_transactions_creates_manual_entry(isolated_profile: Path) -> None:
    """A manual entry can be created from the Transactions page."""
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seed_neutral_data(session)
        account = Account(name="Cash", currency_code="EUR", is_cash=True)
        session.add(account)
        session.commit()

    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()
    app.text_input(key="new_entry_description").input("Coffee")
    app.text_input(key="new_entry_amount").input("-2.50")
    app.selectbox(key="new_entry_category").select_index(
        _category_index(isolated_profile, CategoryKind.EXPENSE)
    )
    app.date_input(key="new_entry_date").set_value(date(2024, 3, 4))
    app.button(key="new_entry_submit").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Manual entry created." in [s.value for s in app.toast]
    with factory() as session:
        txn = session.execute(select(Transaction)).scalar_one()
        assert txn.is_manual is True
        assert txn.amount_minor == _MANUAL_AMOUNT_MINOR
        assert txn.operation_date == date(2024, 3, 4)


def test_transactions_edits_manual_entry(isolated_profile: Path) -> None:
    """A manual entry can be edited from the Transactions page."""
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seed_neutral_data(session)
        account = Account(name="Cash", currency_code="EUR", is_cash=True)
        session.add(account)
        session.commit()
        category = next(c for c in list_categories(session) if c.kind == "expense")
        txn = Transaction(
            account_id=account.id,
            operation_date=date(2024, 3, 4),
            value_date=date(2024, 3, 4),
            original_description="Coffee",
            normalized_description="coffee",
            counterparty=None,
            amount_minor=_MANUAL_AMOUNT_MINOR,
            balance_minor=None,
            currency_code="EUR",
            transaction_type=TransactionType.EXPENSE.value,
            category_id=category.id,
            origin="manual",
            status=TransactionStatus.VALIDATED.value,
            is_manual=True,
            identity_key="manual:test",
        )
        session.add(txn)
        session.commit()
        txn_id = txn.id

    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()
    app.text_input(key=f"edit_entry_{txn_id}_description").input("Flat white")
    app.button(key=f"edit_entry_{txn_id}_save").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Entry saved." in [s.value for s in app.toast]
    with factory() as session:
        stored = session.get(Transaction, txn_id)
        assert stored.original_description == "Flat white"


def test_settings_creates_template(isolated_profile: Path) -> None:
    """A recurring template can be created from the Settings page."""
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seed_neutral_data(session)
        account = Account(name="Cash", currency_code="EUR", is_cash=True)
        session.add(account)
        session.commit()

    app = AppTest.from_file(str(SETTINGS_PAGE)).run()
    _open_section(app, "templates")
    app.button(key="settings_template_create_toggle").click().run()
    app.text_input(key="settings_template_create_description").input("Sports classes")
    app.text_input(key="settings_template_create_amount").input("-30.00")
    app.text_input(key="settings_template_create_day").input("5")
    expense_position = _category_position(isolated_profile, CategoryKind.EXPENSE)
    app.selectbox(key="settings_template_create_category").select_index(
        expense_position
    )
    today = date.today()
    start = date(today.year - 1, today.month, 1)
    app.date_input(key="settings_template_create_start_month").set_value(start)
    app.button(key="settings_template_create_submit").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert 'Template "Sports classes" created.' in [s.value for s in app.toast]
    with factory() as session:
        template = session.execute(select(RecurringTemplate)).scalar_one()
        assert template.description == "Sports classes"
        assert template.amount_minor == _TEMPLATE_AMOUNT_MINOR
        assert template.day_of_month == _TEMPLATE_DAY
        assert template.is_active is True
        generated = session.execute(
            select(Transaction).where(Transaction.recurring_template_id == template.id)
        ).scalars()
        assert len(list(generated)) == _MONTHS_IN_YEAR + 1


def test_opening_the_app_generates_once_per_browser_session(
    isolated_profile: Path,
) -> None:
    """Missing months are generated when a browser session opens the app."""
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seed_neutral_data(session)
        account = Account(name="Cash", currency_code="EUR", is_cash=True)
        session.add(account)
        session.commit()
        category = next(
            item
            for item in list_categories(session)
            if item.kind == CategoryKind.EXPENSE.value
        )
        today = date.today()
        template = RecurringTemplate(
            account_id=account.id,
            description="Sports classes",
            amount_minor=_TEMPLATE_AMOUNT_MINOR,
            transaction_type=TransactionType.EXPENSE.value,
            category_id=category.id,
            day_of_month=_TEMPLATE_DAY,
            start_month=date(today.year - 1, today.month, 1),
        )
        session.add(template)
        session.commit()
        template_id = template.id

    def _generated() -> list[Transaction]:
        with factory() as session:
            return list(
                session.execute(
                    select(Transaction).where(
                        Transaction.recurring_template_id == template_id
                    )
                ).scalars()
            )

    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()
    assert not app.exception, f"App raised an exception: {app.exception}"
    rows = _generated()
    assert len(rows) == _MONTHS_IN_YEAR + 1

    with factory() as session:
        session.delete(session.get(Transaction, rows[0].id))
        session.commit()
    app.run()
    AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()

    assert len(_generated()) == _MONTHS_IN_YEAR


_MANUAL_AMOUNT_MINOR = -250
_TEMPLATE_AMOUNT_MINOR = -3000
_TEMPLATE_DAY = 5
_MONTHS_IN_YEAR = 12


def _category_position(profile: Path, kind: CategoryKind) -> int:
    """Return the 0-based position of the first category of ``kind``."""
    factory = build_session_factory(_profile_url(profile))
    with factory() as session:
        categories = list_categories(session)
    return next(i for i, c in enumerate(categories) if c.kind == kind.value)


def test_transactions_edits_imported_note(isolated_profile: Path) -> None:
    """An imported movement's note can be edited; its bank data stays intact."""
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seed_neutral_data(session)
        account = _account(session)
        txn = _transaction(session, account=account, status=TransactionStatus.VALIDATED)
        txn_id = txn.id
        description = txn.original_description
        amount = txn.amount_minor

    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()
    app.text_area(key=f"edit_imported_{txn_id}_note").input("Paid by card")
    app.button(key=f"edit_imported_{txn_id}_save").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Movement saved." in [s.value for s in app.toast]
    with factory() as session:
        stored = session.get(Transaction, txn_id)
        assert stored.note == "Paid by card"
        assert stored.original_description == description
        assert stored.amount_minor == amount


def test_transactions_note_only_save_keeps_pending_row_unclassified(
    isolated_profile: Path,
) -> None:
    """A pending uncategorized movement takes a note without being validated."""
    (txn_id,) = _seed_pending(isolated_profile, [-1000])

    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()
    app.text_area(key=f"edit_imported_{txn_id}_note").input("Ask the bank")
    app.button(key=f"edit_imported_{txn_id}_save").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Movement saved." in [s.value for s in app.toast]
    stored = _stored(isolated_profile, txn_id)
    assert stored.note == "Ask the bank"
    assert stored.status == TransactionStatus.PENDING.value
    assert stored.category_id is None


def test_transactions_note_only_save_keeps_rule_validation(
    isolated_profile: Path,
) -> None:
    """A note-only save leaves a rule-validated movement following its rule."""
    txn_id = _seed_rule_validated(isolated_profile)
    before = _stored(isolated_profile, txn_id)

    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()
    app.text_area(key=f"edit_imported_{txn_id}_note").input("Monthly fee")
    app.button(key=f"edit_imported_{txn_id}_save").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Movement saved." in [s.value for s in app.toast]
    stored = _stored(isolated_profile, txn_id)
    assert stored.note == "Monthly fee"
    assert stored.validated_by_rule is True
    assert stored.status == before.status
    assert stored.origin == before.origin
    assert stored.rule_id == before.rule_id
    assert stored.category_id == before.category_id


def _seed_hand_validated(profile: Path) -> UUID:
    """Create one imported movement validated by hand."""
    (txn_id,) = _seed_pending(profile, [-1000])
    factory = build_session_factory(_profile_url(profile))
    with factory() as session:
        expense = next(
            c for c in list_categories(session) if c.kind == CategoryKind.EXPENSE.value
        )
        validate_transaction(
            session,
            txn_id,
            transaction_type=TransactionType.EXPENSE,
            category_id=expense.id,
            cost_center_id=None,
            person_id=None,
        )
    return txn_id


def _confirm_box(app: AppTest, txn_id: UUID):
    prefix = f"edit_imported_{txn_id}_confirm_"
    return next(box for box in app.checkbox if box.key.startswith(prefix))


def test_transactions_reclassifies_validated_movement_after_confirmation(
    isolated_profile: Path,
) -> None:
    """A validated movement warns, refuses unconfirmed and saves once confirmed."""
    txn_id = _seed_hand_validated(isolated_profile)
    before = _stored(isolated_profile, txn_id)

    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()
    assert any("already validated" in w.value for w in app.warning)
    app.selectbox(key=f"edit_imported_{txn_id}_cost_center").select_index(1)
    app.button(key=f"edit_imported_{txn_id}_save").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert any("Confirm that you want" in e.value for e in app.error)
    assert _stored(isolated_profile, txn_id).cost_center_id == before.cost_center_id

    _confirm_box(app, txn_id).check()
    app.button(key=f"edit_imported_{txn_id}_save").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Movement saved." in [s.value for s in app.toast]
    stored = _stored(isolated_profile, txn_id)
    assert stored.cost_center_id is not None
    assert stored.cost_center_id != before.cost_center_id
    assert stored.category_id == before.category_id
    assert _confirm_box(app, txn_id).value is False


def test_transactions_refuses_reclassification_in_closed_month(
    isolated_profile: Path,
) -> None:
    """A confirmed change in a closed month points to reopening the month."""
    txn_id = _seed_hand_validated(isolated_profile)
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        close_month(session, date(2024, 1, 1))

    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()
    app.selectbox(key=f"edit_imported_{txn_id}_cost_center").select_index(1)
    _confirm_box(app, txn_id).check()
    app.button(key=f"edit_imported_{txn_id}_save").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert any("Reopen it" in e.value for e in app.error)
    assert _stored(isolated_profile, txn_id).cost_center_id is None


def test_transactions_asks_to_confirm_right_after_validating(
    isolated_profile: Path,
) -> None:
    """The rerun after Save and validate shows the validated warning."""
    (txn_id,) = _seed_pending(isolated_profile, [-1000])
    position = _category_position(isolated_profile, CategoryKind.EXPENSE)

    app = AppTest.from_file(str(PAGES_DIR / "3_Transactions.py")).run()
    assert not app.warning
    app.selectbox(key=f"edit_imported_{txn_id}_category").select_index(position + 1)
    app.button(key=f"edit_imported_{txn_id}_save").click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert _stored(isolated_profile, txn_id).status == (
        TransactionStatus.VALIDATED.value
    )
    assert any("already validated" in w.value for w in app.warning)
    assert _confirm_box(app, txn_id).value is False


def test_settings_create_forms_are_collapsed_until_plus(
    isolated_profile: Path,
) -> None:
    """Each create form opens with its + button and collapses after a create."""
    app = AppTest.from_file(str(SETTINGS_PAGE)).run()
    for section, key, name_key in (
        ("cost_centers", "settings_cost_center_create", None),
        ("categories", "settings_category_create", "settings_category_create_0_name"),
    ):
        _open_section(app, section)
        assert key + "_submit" not in [b.key for b in app.button]
        assert app.button(key=f"{key}_toggle").label.startswith("+")
        app.button(key=f"{key}_toggle").click().run()
        assert key + "_submit" in [b.key for b in app.button]
        assert app.button(key=f"{key}_toggle").label.startswith("−")
        app.button(key=f"{key}_toggle").click().run()
        assert key + "_submit" not in [b.key for b in app.button]
        app.button(key=f"{key}_toggle").click().run()
        if name_key:
            app.text_input(key=name_key).input("Collapse me")
        else:
            app.text_input[1].input("Collapse me")
        app.button(key=f"{key}_submit").click().run()
        assert not app.exception, f"App raised an exception: {app.exception}"
        assert key + "_submit" not in [b.key for b in app.button]


def test_settings_template_form_is_collapsed_by_default(
    isolated_profile: Path,
) -> None:
    """The template create form is hidden until + is pressed."""
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        seed_neutral_data(session)
        session.add(Account(name="Cash", currency_code="EUR", is_cash=True))
        session.commit()
    app = AppTest.from_file(str(SETTINGS_PAGE)).run()
    _open_section(app, "templates")
    keys = [b.key for b in app.button]
    assert "settings_template_create_toggle" in keys
    assert "settings_template_create_submit" not in keys


def test_settings_income_source_only_for_income_kind(isolated_profile: Path) -> None:
    """The income source field follows the selected kind in the create form."""
    app = AppTest.from_file(str(SETTINGS_PAGE)).run()
    _open_section(app, "categories")
    app.button(key="settings_category_create_toggle").click().run()

    app.selectbox(key="settings_category_create_0_kind").select("income").run()
    assert [
        s.key for s in app.selectbox if s.key == "settings_category_create_0_source"
    ]

    app.selectbox(key="settings_category_create_0_kind").select("expense").run()
    assert not [
        s.key for s in app.selectbox if s.key == "settings_category_create_0_source"
    ]
    assert not app.exception, f"App raised an exception: {app.exception}"


def test_settings_edit_hides_income_source_for_expense(
    isolated_profile: Path,
) -> None:
    """Editing: income categories show the field, expense categories do not."""
    app = AppTest.from_file(str(SETTINGS_PAGE)).run()
    _open_section(app, "categories")
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        categories = list_categories(session)
        income = next(c for c in categories if c.kind == "income")
        expense = next(c for c in categories if c.kind == "expense")
        income_id, expense_id = income.id, expense.id
    keys = [s.key for s in app.selectbox]
    assert f"settings_cat_{income_id}_source" in keys
    assert f"settings_cat_{expense_id}_source" not in keys


def test_settings_saves_recurring_thresholds(isolated_profile: Path) -> None:
    """The recurring thresholds are saved from Settings and validated."""
    app = AppTest.from_file(str(SETTINGS_PAGE)).run()
    _open_section(app, "recurring")
    app.number_input[0].set_value(20)
    app.number_input[1].set_value(4)
    app.button[0].click().run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert "Thresholds saved." in [s.value for s in app.toast]
    factory = build_session_factory(_profile_url(isolated_profile))
    with factory() as session:
        stored = load_detection_settings(session)
    assert (stored.amount_tolerance_percent, stored.min_occurrences) == (20, 4)
