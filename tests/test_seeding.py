"""Tests for neutral seed data installation."""

from __future__ import annotations

from sqlalchemy.orm import Session

from fiskal.classification import (
    RuleSpec,
    classify_pending,
    delete_rule,
    seed_neutral_data,
    update_rule,
)
from fiskal.classification.seeding import CATEGORY_SEEDED_PREFIX
from fiskal.db.models import Category, CostCenter, ProfileSetting, Rule
from fiskal.domain.enums import (
    CategoryKind,
    ClassificationOrigin,
    RuleOrigin,
    TransactionStatus,
    TransactionType,
)
from fiskal.domain.seed import DEFAULT_CATEGORIES, DEFAULT_COST_CENTERS, DEFAULT_RULES
from fiskal.i18n import translate
from fiskal.reports.income import total_income
from fiskal.ui.labels import cost_center_label, description_text
from tests.support.factories import (
    _account,
    _category,
    _cost_center,
    _rule,
    _transaction,
)

SEED_COST_CENTER_KEYS = {"costcenter.personal", "costcenter.household"}


def test_seed_neutral_data_is_idempotent(session: Session) -> None:
    """Seeding inserts defaults once and changes nothing on a re-run."""
    first = seed_neutral_data(session)
    assert first.categories_created == len(DEFAULT_CATEGORIES)
    assert first.cost_centers_created == len(DEFAULT_COST_CENTERS)
    assert first.rules_created == len(DEFAULT_RULES)

    second = seed_neutral_data(session)
    assert second.categories_created == 0
    assert second.cost_centers_created == 0
    assert second.rules_created == 0

    rules = session.query(Rule).filter_by(origin=RuleOrigin.SEED.value).all()
    assert len(rules) == len(DEFAULT_RULES)


def test_seed_does_not_resurrect_deleted_seed_rule(session: Session) -> None:
    """Deleting a seed rule and reseeding does not bring it back."""
    seed_neutral_data(session)
    salary = session.query(Rule).filter_by(pattern="salary").one()
    delete_rule(session, salary.id)

    result = seed_neutral_data(session)

    assert result.rules_created == 0
    assert session.query(Rule).filter_by(pattern="salary").count() == 0
    assert session.query(Rule).count() == len(DEFAULT_RULES) - 1


def test_seed_ships_only_personal_and_household_cost_centers(
    session: Session,
) -> None:
    """The neutral seed ships two described cost centers and no Work one."""
    result = seed_neutral_data(session)

    assert result.cost_centers_created == len(SEED_COST_CENTER_KEYS)
    seeded = session.query(CostCenter).order_by(CostCenter.name_key).all()
    assert {cost_center.name_key for cost_center in seeded} == SEED_COST_CENTER_KEYS
    assert session.query(CostCenter).filter_by(name_key="costcenter.work").count() == 0
    for cost_center in seeded:
        assert cost_center.is_active
        assert description_text(cost_center)


def test_seed_keeps_a_work_cost_center_already_stored(session: Session) -> None:
    """An existing profile keeps its Work cost center and its movements."""
    seed_neutral_data(session)
    legacy = _cost_center(session, key="costcenter.work")
    account = _account(session)
    txn = _transaction(session, account=account, cost_center=legacy)

    result = seed_neutral_data(session)

    assert result.cost_centers_created == 0
    session.refresh(legacy)
    session.refresh(txn)
    assert legacy.name_key == "costcenter.work"
    assert legacy.is_active
    assert txn.cost_center_id == legacy.id
    assert cost_center_label(legacy) == "Work"
    assert description_text(legacy) == translate("costcenter.work.help")
    assert description_text(legacy)


def test_seed_does_not_recreate_a_removed_work_cost_center(session: Session) -> None:
    """Deleting a stored Work cost center never brings it back on a re-run."""
    seed_neutral_data(session)
    legacy = _cost_center(session, key="costcenter.work")
    session.delete(legacy)
    session.commit()

    result = seed_neutral_data(session)

    assert result.cost_centers_created == 0
    assert session.query(CostCenter).filter_by(name_key="costcenter.work").count() == 0


def test_seed_cost_centers_have_clear_descriptions(session: Session) -> None:
    """Personal and Household describe what belongs in each one."""
    seed_neutral_data(session)

    assert translate("costcenter.personal.help", "en") == (
        "Movements that belong to one person: their own spending and income."
    )
    assert translate("costcenter.household.help", "en") == (
        "Movements shared by everyone at home: rent or mortgage, bills and groceries."
    )
    assert translate("costcenter.personal.help", "es") != "costcenter.personal.help"
    assert translate("costcenter.household.help", "es") != "costcenter.household.help"


def test_seed_does_not_duplicate_edited_seed_rule(session: Session) -> None:
    """An edited seed rule is not re-added next to the edited copy."""
    seed_neutral_data(session)
    salary = session.query(Rule).filter_by(pattern="salary").one()
    update_rule(
        session,
        salary.id,
        RuleSpec(
            priority=salary.priority,
            mode=salary.mode,
            pattern="monthly wage",
            transaction_type=salary.transaction_type,
            category_id=salary.category_id,
            amount_min_minor=1,
            cost_center_id=None,
            person_id=None,
            amount_max_minor=None,
            day_of_month_min=None,
            day_of_month_max=None,
            is_active=True,
        ),
    )

    result = seed_neutral_data(session)

    assert result.rules_created == 0
    assert session.query(Rule).filter_by(pattern="salary").count() == 0
    assert session.query(Rule).count() == len(DEFAULT_RULES)


def test_seed_does_not_reinstall_rules_after_all_are_deleted(
    session: Session,
) -> None:
    """Deleting every rule and reseeding leaves the rules table empty."""
    seed_neutral_data(session)
    for rule in session.query(Rule).all():
        delete_rule(session, rule.id)
    assert session.query(Rule).count() == 0

    result = seed_neutral_data(session)

    assert result.rules_created == 0
    assert session.query(Rule).count() == 0


def test_seed_installs_default_rules_on_fresh_profile(session: Session) -> None:
    """A fresh profile still receives every default rule."""
    result = seed_neutral_data(session)

    assert result.rules_created == len(DEFAULT_RULES)
    assert session.query(Rule).filter_by(origin=RuleOrigin.SEED.value).count() == len(
        DEFAULT_RULES
    )


def test_existing_profile_with_rules_counts_as_seeded(session: Session) -> None:
    """A profile that already had rules never gets seed rules, even emptied."""
    category = _category(session)
    rule = _rule(session, category=category)
    seed_neutral_data(session)
    delete_rule(session, rule.id)

    result = seed_neutral_data(session)

    assert result.rules_created == 0
    assert session.query(Rule).count() == 0


def test_seed_skips_rules_when_any_rule_exists(session: Session) -> None:
    """A profile with an existing (even inactive) rule gets no seed rules."""
    category = _category(session)
    _rule(session, category=category, is_active=False)

    result = seed_neutral_data(session)

    assert result.rules_created == 0
    assert result.categories_created == len(DEFAULT_CATEGORIES) - 1
    assert session.query(Rule).count() == 1


def test_seed_neutral_data_never_overwrites_custom_names(session: Session) -> None:
    """A customised category name survives a second seeding run."""
    seed_neutral_data(session)
    category = session.query(Category).filter_by(name_key="category.food").one()
    category.custom_name = "Groceries"
    session.commit()

    seed_neutral_data(session)

    session.refresh(category)
    assert category.custom_name == "Groceries"


def test_seed_income_rules_do_not_match_outgoing_payments(session: Session) -> None:
    """An outgoing payment mentioning salary is not classified as income."""
    seed_neutral_data(session)
    account = _account(session)
    outgoing = _transaction(
        session, account=account, description="salary payment", amount_minor=-2000
    )
    payroll_fee = _transaction(
        session, account=account, description="payroll service", amount_minor=-300
    )
    incoming = _transaction(
        session, account=account, description="monthly salary", amount_minor=2000
    )

    classify_pending(session)

    for txn in (outgoing, payroll_fee, incoming):
        session.refresh(txn)
    assert outgoing.category_id is None
    assert outgoing.transaction_type == TransactionType.EXPENSE.value
    assert payroll_fee.category_id is None
    assert incoming.transaction_type == TransactionType.INCOME.value
    assert incoming.origin == ClassificationOrigin.RULE.value


def test_seed_splits_income_categories_with_sources(session: Session) -> None:
    """The neutral seed installs work, benefit, rental and other income categories."""
    seed_neutral_data(session)

    income_categories = (
        session.query(Category)
        .filter(Category.kind == "income")
        .order_by(Category.name_key)
        .all()
    )
    by_key = {category.name_key: category for category in income_categories}

    assert set(by_key) == {
        "category.income.work",
        "category.income.benefit",
        "category.income.rental",
        "category.income.other",
    }
    assert by_key["category.income.work"].income_source == "work"
    assert by_key["category.income.benefit"].income_source == "benefit"
    assert by_key["category.income.rental"].income_source == "rental"
    assert by_key["category.income.other"].income_source == "other"


def test_seed_keeps_legacy_income_category_on_existing_profile(
    session: Session,
) -> None:
    """Seeding an old profile adds the split categories and keeps the old one."""
    legacy = _category(session, key="category.income", kind=CategoryKind.INCOME)
    legacy_rule = _rule(
        session,
        pattern="salary",
        transaction_type="income",
        category=legacy,
        origin=RuleOrigin.SEED,
    )
    account = _account(session)
    amount = 2_000
    _transaction(
        session,
        account=account,
        category=legacy,
        amount_minor=amount,
        origin=ClassificationOrigin.RULE,
        status=TransactionStatus.VALIDATED,
    )

    result = seed_neutral_data(session)

    assert result.categories_created == len(DEFAULT_CATEGORIES)
    assert result.rules_created == 0
    session.refresh(legacy)
    session.refresh(legacy_rule)
    assert legacy.is_active
    assert legacy.income_source is None
    assert legacy_rule.category_id == legacy.id
    assert translate("category.income", locale="en") == "Income"
    assert translate("category.income", locale="es") == "Ingresos"
    breakdown = total_income(session)
    assert breakdown.other_minor == amount
    assert breakdown.earned_minor == 0


def test_seed_income_rules_point_at_work_income(session: Session) -> None:
    """Salary and payroll seed rules classify to the work income category."""
    seed_neutral_data(session)
    account = _account(session)
    txn = _transaction(
        session, account=account, description="monthly salary", amount_minor=2000
    )

    classify_pending(session)

    session.refresh(txn)
    work = session.query(Category).filter_by(name_key="category.income.work").one()
    assert txn.category_id == work.id


def test_seed_withdrawal_rule_does_not_match_positive_reversal(
    session: Session,
) -> None:
    """A positive cash withdrawal reversal is not classified as a withdrawal."""
    seed_neutral_data(session)
    account = _account(session)
    reversal = _transaction(
        session, account=account, description="cash withdrawal", amount_minor=4000
    )
    withdrawal = _transaction(
        session, account=account, description="cash withdrawal", amount_minor=-4000
    )

    classify_pending(session)

    session.refresh(reversal)
    session.refresh(withdrawal)
    assert reversal.category_id is None
    assert reversal.transaction_type == TransactionType.INCOME.value
    assert withdrawal.origin == ClassificationOrigin.RULE.value
    assert withdrawal.transaction_type == TransactionType.EXPENSE.value


def test_seed_has_rental_expenses_category(session: Session) -> None:
    """The neutral seed offers a variable rental expenses category."""
    seed_neutral_data(session)

    rental = (
        session.query(Category).filter_by(name_key="category.rental_expenses").one()
    )
    assert rental.kind == "expense"
    assert rental.nature == "variable"
    assert translate("category.rental_expenses", "en") == "Rental expenses"
    assert translate("category.rental_expenses", "es") == "Gastos de alquiler"


def test_existing_profile_gains_rental_expenses_only(session: Session) -> None:
    """Reseeding an older profile adds the new category and changes nothing else."""
    seed_neutral_data(session)
    session.query(Category).filter_by(name_key="category.rental_expenses").delete()
    session.query(ProfileSetting).filter_by(
        key=CATEGORY_SEEDED_PREFIX + "category.rental_expenses"
    ).delete()
    housing = session.query(Category).filter_by(name_key="category.housing").one()
    housing.custom_name = "Home costs"
    session.commit()

    result = seed_neutral_data(session)

    assert result.categories_created == 1
    assert (
        session.query(Category).filter_by(name_key="category.rental_expenses").count()
        == 1
    )
    assert housing.custom_name == "Home costs"
    assert result.rules_created == 0
