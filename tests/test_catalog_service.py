"""Tests for cost center and category management."""

from __future__ import annotations

from collections.abc import Callable
from datetime import date
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from fiskal.classification import (
    CatalogError,
    CatalogUsage,
    CategorySpec,
    create_category,
    create_cost_center,
    delete_category,
    delete_cost_center,
    has_owner_cost_center,
    rename_cost_center,
    seed_neutral_data,
    set_category_active,
    set_cost_center_active,
    update_category,
    update_cost_center,
)
from fiskal.classification.catalog_service import category_usage, cost_center_usage
from fiskal.db.models import Category, CostCenter
from fiskal.domain.enums import CategoryKind, ProrationAnchor
from fiskal.domain.seed import DEFAULT_CATEGORIES, DEFAULT_COST_CENTERS
from fiskal.entries import RecurringTemplateSpec, create_template
from fiskal.i18n import translate
from fiskal.ui.labels import (
    category_label,
    cost_center_label,
    description_text,
    help_text,
)
from tests.support.factories import (
    _account,
    _category,
    _cost_center,
    _rule,
    _transaction,
)

YEAR_MONTHS = 12
HALF_YEAR_MONTHS = 6


def _spec(**overrides: object) -> CategorySpec:
    values: dict[str, object] = {
        "name": "Property A taxes",
        "kind": "expense",
        "nature": "variable",
        "income_source": None,
        "default_proration_months": None,
        "proration_anchor": ProrationAnchor.PAYMENT_MONTH,
    }
    values.update(overrides)
    return CategorySpec(**values)  # type: ignore[arg-type]


def test_create_cost_center_stores_plain_name(session: Session) -> None:
    """A created cost center has a custom name, no key, and is active."""
    created = create_cost_center(session, "  Flat   A ")

    assert created.custom_name == "Flat A"
    assert created.name_key is None
    assert created.is_active
    assert cost_center_label(created) == "Flat A"


@pytest.mark.parametrize("name", ["", "   "])
def test_create_cost_center_rejects_empty_name(session: Session, name: str) -> None:
    """An empty name is refused and nothing is written."""
    with pytest.raises(CatalogError):
        create_cost_center(session, name)
    assert session.query(CostCenter).count() == 0


def test_cost_center_names_are_unique_case_insensitively(session: Session) -> None:
    """Duplicate names, including seed translations, are refused."""
    seed_neutral_data(session)
    create_cost_center(session, "Flat A")

    with pytest.raises(CatalogError):
        create_cost_center(session, "flat a")
    with pytest.raises(CatalogError):
        create_cost_center(session, "Household")
    with pytest.raises(CatalogError):
        create_cost_center(session, translate("costcenter.household", "es"))


def test_rename_cost_center_keeps_seed_key(session: Session) -> None:
    """Renaming a seed item stores a custom name and keeps the key."""
    seed_neutral_data(session)
    household = (
        session.query(CostCenter).filter_by(name_key="costcenter.household").one()
    )

    rename_cost_center(session, household.id, "Home")

    assert household.name_key == "costcenter.household"
    assert cost_center_label(household) == "Home"
    seed_neutral_data(session)
    assert (
        session.query(CostCenter).filter_by(name_key="costcenter.household").count()
        == 1
    )
    assert cost_center_label(household) == "Home"


def test_rename_to_own_name_is_allowed_and_restores_key(session: Session) -> None:
    """Typing the seed name again clears the custom name."""
    seed_neutral_data(session)
    personal = session.query(CostCenter).filter_by(name_key="costcenter.personal").one()
    rename_cost_center(session, personal.id, "Mine")

    rename_cost_center(session, personal.id, "Personal")

    assert personal.custom_name is None


def test_rename_unknown_cost_center_fails(session: Session) -> None:
    """Renaming a missing item raises a catalog error."""
    with pytest.raises(CatalogError):
        rename_cost_center(session, uuid4(), "X")


def test_cost_center_deactivate_and_reactivate(session: Session) -> None:
    """A cost center is deactivated and reactivated, never deleted."""
    created = create_cost_center(session, "Flat A")

    set_cost_center_active(session, created.id, active=False)
    assert not created.is_active
    set_cost_center_active(session, created.id, active=True)

    assert created.is_active
    assert session.query(CostCenter).count() == 1


def test_cost_center_with_active_rule_cannot_be_deactivated(session: Session) -> None:
    """A cost center still assigned by an active rule stays active."""
    category = _category(session)
    center = _cost_center(session)
    rule = _rule(session, category=category, cost_center=center)

    with pytest.raises(CatalogError):
        set_cost_center_active(session, center.id, active=False)

    rule.is_active = False
    session.commit()
    set_cost_center_active(session, center.id, active=False)
    assert not center.is_active


def test_cost_center_default_of_account_cannot_be_deactivated(session: Session) -> None:
    """An account's default cost center cannot be hidden."""
    center = _cost_center(session)
    _account(session, default_cc=center)

    with pytest.raises(CatalogError):
        set_cost_center_active(session, center.id, active=False)


def test_deactivated_cost_center_keeps_label_on_transactions(session: Session) -> None:
    """A deactivated cost center is still shown on its movements."""
    center = create_cost_center(session, "Flat A")
    txn = _transaction(session, account=_account(session), cost_center=center)

    set_cost_center_active(session, center.id, active=False)

    assert txn.cost_center_id == center.id
    assert cost_center_label(center) == "Flat A"


def test_has_owner_cost_center_ignores_seed_and_inactive(session: Session) -> None:
    """Only active owner-created cost centers count."""
    seed_neutral_data(session)
    assert not has_owner_cost_center(session)

    created = create_cost_center(session, "Flat A")
    assert has_owner_cost_center(session)

    set_cost_center_active(session, created.id, active=False)
    assert not has_owner_cost_center(session)


def test_create_expense_category(session: Session) -> None:
    """An expense category stores kind, nature and proration months."""
    created = create_category(
        session, _spec(nature="fixed", default_proration_months=12)
    )

    assert created.kind == "expense"
    assert created.nature == "fixed"
    assert created.income_source is None
    assert created.default_proration_months == YEAR_MONTHS
    assert created.proration_anchor == ProrationAnchor.PAYMENT_MONTH.value
    assert category_label(created) == "Property A taxes"


def test_create_category_with_calendar_year_anchor(session: Session) -> None:
    """A category can anchor its default proration to the calendar year."""
    created = create_category(
        session,
        _spec(
            default_proration_months=12,
            proration_anchor=ProrationAnchor.CALENDAR_YEAR,
        ),
    )

    assert created.proration_anchor == ProrationAnchor.CALENDAR_YEAR.value


def test_create_income_category_needs_source(session: Session) -> None:
    """An income category requires a valid income source."""
    with pytest.raises(CatalogError):
        create_category(session, _spec(kind="income"))
    with pytest.raises(CatalogError):
        create_category(session, _spec(kind="income", income_source="bogus"))

    created = create_category(
        session, _spec(name="Flat A rent", kind="income", income_source="rental")
    )
    assert created.income_source == "rental"


def test_expense_category_drops_income_source(session: Session) -> None:
    """An expense category never keeps an income source."""
    created = create_category(session, _spec(income_source="work"))

    assert created.income_source is None


@pytest.mark.parametrize(
    "overrides",
    [
        {"name": " "},
        {"kind": "bogus"},
        {"nature": "bogus"},
        {"default_proration_months": 0},
        {"default_proration_months": -3},
        {"proration_anchor": "bogus"},
    ],
)
def test_create_category_rejects_invalid_input(
    session: Session, overrides: dict[str, object]
) -> None:
    """Invalid input is refused and nothing is written."""
    with pytest.raises(CatalogError):
        create_category(session, _spec(**overrides))
    assert session.query(Category).count() == 0


def test_category_names_are_unique(session: Session) -> None:
    """Duplicate category names are refused, including seed names."""
    seed_neutral_data(session)
    create_category(session, _spec())

    with pytest.raises(CatalogError):
        create_category(session, _spec(name="PROPERTY A TAXES"))
    with pytest.raises(CatalogError):
        create_category(session, _spec(name="Rental expenses"))


def test_update_category_edits_fields(session: Session) -> None:
    """Updating replaces name, nature, source and proration months."""
    created = create_category(session, _spec())

    update_category(
        session,
        created.id,
        _spec(
            name="Property A costs",
            nature="fixed",
            default_proration_months=6,
            proration_anchor=ProrationAnchor.CALENDAR_YEAR,
        ),
    )

    assert category_label(created) == "Property A costs"
    assert created.nature == "fixed"
    assert created.default_proration_months == HALF_YEAR_MONTHS
    assert created.proration_anchor == ProrationAnchor.CALENDAR_YEAR.value


def test_update_seed_category_without_rename_keeps_key(session: Session) -> None:
    """Editing other fields of a seed category does not freeze its name."""
    seed_neutral_data(session)
    housing = session.query(Category).filter_by(name_key="category.housing").one()

    update_category(
        session,
        housing.id,
        _spec(name=translate("category.housing"), nature="variable"),
    )

    assert housing.custom_name is None
    assert housing.nature == "variable"


def test_update_category_kind_blocked_when_in_use(session: Session) -> None:
    """The kind of a category used by a transaction cannot change."""
    category = _category(session)
    _transaction(session, account=_account(session), category=category)

    with pytest.raises(CatalogError):
        update_category(
            session, category.id, _spec(kind="income", income_source="work")
        )

    update_category(session, category.id, _spec(name="Groceries", kind="expense"))


def test_update_category_kind_allowed_when_unused(session: Session) -> None:
    """An unused category can change kind."""
    category = _category(session)

    update_category(
        session,
        category.id,
        _spec(name="Side income", kind="income", income_source="other"),
    )

    assert category.kind == CategoryKind.INCOME.value


def test_update_unknown_category_fails(session: Session) -> None:
    """Updating a missing category raises a catalog error."""
    with pytest.raises(CatalogError):
        update_category(session, uuid4(), _spec())


def test_category_deactivate_keeps_rows_and_label(session: Session) -> None:
    """A used category is deactivated, not deleted, and keeps its label."""
    category = create_category(session, _spec())
    txn = _transaction(session, account=_account(session), category=category)

    set_category_active(session, category.id, active=False)

    assert not category.is_active
    assert txn.category_id == category.id
    assert category_label(category) == "Property A taxes"
    set_category_active(session, category.id, active=True)
    assert category.is_active


def test_category_with_active_rule_cannot_be_deactivated(session: Session) -> None:
    """A category assigned by an active rule stays active until the rule changes."""
    category = _category(session)
    rule = _rule(session, category=category)

    with pytest.raises(CatalogError):
        set_category_active(session, category.id, active=False)

    rule.is_active = False
    session.commit()
    set_category_active(session, category.id, active=False)
    assert not category.is_active


def test_seed_items_have_help_text() -> None:
    """Every seed category and cost center has help text in both languages."""
    for item in (*DEFAULT_CATEGORIES, *DEFAULT_COST_CENTERS):
        for locale in ("en", "es"):
            assert not translate(f"{item.key}.help", locale).startswith("[")
    assert help_text(None) == ""
    assert help_text("category.housing") == translate("category.housing.help")


def test_cost_center_description_is_stored_trimmed(session: Session) -> None:
    """A created cost center keeps its trimmed description; blank is none."""
    described = create_cost_center(session, "Home", "  Rent and bills.  ")
    plain = create_cost_center(session, "Car", "   ")

    assert described.description == "Rent and bills."
    assert plain.description is None
    assert description_text(described) == "Rent and bills."


def test_update_cost_center_edits_description_of_seed_item(session: Session) -> None:
    """A seed item gets its own description; clearing it restores the default."""
    seed_neutral_data(session)
    seeded = session.query(CostCenter).filter(CostCenter.name_key.is_not(None)).first()
    assert seeded is not None
    default_text = description_text(seeded)
    assert default_text
    name = cost_center_label(seeded)

    update_cost_center(session, seeded.id, name, "My own text")
    assert seeded.description == "My own text"
    assert seeded.custom_name is None
    assert description_text(seeded) == "My own text"

    update_cost_center(session, seeded.id, name, "")
    assert seeded.description is None
    assert description_text(seeded) == default_text


def test_description_too_long_is_rejected(session: Session) -> None:
    """A description beyond the limit is refused and nothing is written."""
    with pytest.raises(CatalogError) as caught:
        create_cost_center(session, "Home", "x" * 1001)

    assert caught.value.key == "settings.error.description_too_long"
    assert session.query(CostCenter).count() == 0


def test_category_description_create_and_update(session: Session) -> None:
    """Category descriptions are stored on create and replaced on update."""
    created = create_category(session, _spec(description=" Fuel only "))
    assert created.description == "Fuel only"
    assert description_text(created) == "Fuel only"

    update_category(session, created.id, _spec(description=None))
    assert created.description is None
    assert description_text(created) == ""


def test_description_text_falls_back_to_seed_help(session: Session) -> None:
    """Without an own description a seed item resolves its translated help."""
    seed_neutral_data(session)
    seeded = session.query(Category).filter(Category.name_key.is_not(None)).first()
    assert seeded is not None
    assert description_text(seeded) == help_text(seeded.name_key)
    assert description_text(None) == ""


def test_unused_owner_cost_center_can_be_deleted(session: Session) -> None:
    """A cost center nothing references is removed for good."""
    center = create_cost_center(session, "Flat A")
    center_id = center.id

    delete_cost_center(session, center_id)

    assert session.get(CostCenter, center_id) is None


@pytest.mark.parametrize("user", ["transaction", "rule", "account"])
def test_used_cost_center_cannot_be_deleted(session: Session, user: str) -> None:
    """Any reference blocks deletion; the item survives and can be deactivated."""
    center = create_cost_center(session, "Flat A")
    account = _account(session)
    if user == "transaction":
        _transaction(session, account=account, cost_center=center)
    elif user == "rule":
        _rule(session, category=_category(session), cost_center=center)
    else:
        account.default_cost_center_id = center.id
        session.commit()

    with pytest.raises(CatalogError) as raised:
        delete_cost_center(session, center.id)

    assert raised.value.key == "settings.error.cost_center_in_use"
    assert session.get(CostCenter, center.id) is not None


def test_cost_center_usage_counts_each_kind(session: Session) -> None:
    """The usage breakdown counts movements, rules, templates and accounts."""
    center = create_cost_center(session, "Flat A")
    account = _account(session, default_cc=center)
    category = _category(session)
    _transaction(session, account=account, category=category, cost_center=center)
    _rule(session, category=category, cost_center=center)
    _rule(
        session,
        pattern="other",
        category=category,
        cost_center=center,
        is_active=False,
    )
    create_template(
        session,
        RecurringTemplateSpec(
            account_id=account.id,
            description="Flat A rent",
            amount_minor=-1000,
            transaction_type="expense",
            category_id=category.id,
            cost_center_id=center.id,
            day_of_month=1,
            start_month=date(2024, 1, 1),
            end_month=None,
        ),
    )

    usage = cost_center_usage(session, center.id)

    assert usage == CatalogUsage(movements=1, rules=2, templates=1, accounts=1)
    assert usage


def test_cost_center_in_use_message_names_counts_and_places(
    session: Session,
) -> None:
    """The refusal says what still uses the cost center and where to change it."""
    center = create_cost_center(session, "Flat A")
    _rule(session, category=_category(session), cost_center=center)

    with pytest.raises(CatalogError) as raised:
        delete_cost_center(session, center.id)

    message = raised.value.message("en")
    assert "0 movement(s), 1 rule(s), 0 template(s) and 0 account default(s)" in message
    assert "imported ones validated by hand or paired are locked" in message
    assert "Settings → Rules" in message
    assert "they can be edited, not removed" in message
    assert "Account defaults cannot be edited in the app yet" in message
    assert "Import →" not in message
    spanish = raised.value.message("es")
    assert "1 regla(s)" in spanish
    assert "Ajustes → Reglas" in spanish
    assert "aún no se puede editar en la aplicación" in spanish
    assert "Importar →" not in spanish


def test_cost_center_deletable_after_reassigning_movements(session: Session) -> None:
    """Once the movements point elsewhere, the item is unused and can go."""
    old = create_cost_center(session, "Flat A")
    new = create_cost_center(session, "Flat B")
    txn = _transaction(session, account=_account(session), cost_center=old)
    txn.cost_center_id = new.id
    session.commit()
    old_id = old.id

    delete_cost_center(session, old_id)

    assert session.get(CostCenter, old_id) is None


def test_unused_seed_items_can_be_deleted_and_stay_deleted(session: Session) -> None:
    """An unused default item is deleted and seeding never brings it back."""
    seed_neutral_data(session)
    center = _unused_seed(session, CostCenter, cost_center_usage)
    category = _unused_seed(session, Category, category_usage)
    center_key, category_key = center.name_key, category.name_key

    delete_cost_center(session, center.id)
    delete_category(session, category.id)
    result = seed_neutral_data(session)

    assert result.cost_centers_created == 0
    assert result.categories_created == 0
    assert session.query(CostCenter).filter_by(name_key=center_key).count() == 0
    assert session.query(Category).filter_by(name_key=category_key).count() == 0


def test_used_seed_items_cannot_be_deleted(session: Session) -> None:
    """A default item used by a movement is refused like any other used item."""
    seed_neutral_data(session)
    center = _unused_seed(session, CostCenter, cost_center_usage)
    category = _unused_seed(session, Category, category_usage)
    account = _account(session)
    _transaction(session, account=account, category=category, cost_center=center)

    with pytest.raises(CatalogError) as center_error:
        delete_cost_center(session, center.id)
    with pytest.raises(CatalogError) as category_error:
        delete_category(session, category.id)

    assert center_error.value.key == "settings.error.cost_center_in_use"
    assert category_error.value.key == "settings.error.category_in_use"
    assert session.get(CostCenter, center.id) is not None
    assert session.get(Category, category.id) is not None


def _unused_seed(
    session: Session,
    model: type[Category] | type[CostCenter],
    usage: Callable[[Session, UUID], CatalogUsage],
) -> Any:
    items = session.query(model).filter(model.name_key.is_not(None)).all()
    return next(item for item in items if not usage(session, item.id))


def test_unused_owner_category_can_be_deleted(session: Session) -> None:
    """A category nothing references is removed for good."""
    category = create_category(session, _spec(name="Pets"))
    category_id = category.id

    delete_category(session, category_id)

    assert session.get(Category, category_id) is None


@pytest.mark.parametrize("user", ["transaction", "rule"])
def test_used_category_cannot_be_deleted(session: Session, user: str) -> None:
    """A movement or rule using the category blocks its deletion."""
    category = create_category(session, _spec(name="Pets"))
    if user == "transaction":
        _transaction(session, account=_account(session), category=category)
    else:
        _rule(session, category=category)

    with pytest.raises(CatalogError) as raised:
        delete_category(session, category.id)

    assert raised.value.key == "settings.error.category_in_use"
    assert session.get(Category, category.id) is not None


def test_category_usage_counts_each_kind(session: Session) -> None:
    """The usage breakdown counts movements, rules and templates, not accounts."""
    category = create_category(session, _spec(name="Pets"))
    account = _account(session)
    _transaction(session, account=account, category=category)
    _rule(session, category=category)
    _rule(session, pattern="other", category=category, is_active=False)
    create_template(
        session,
        RecurringTemplateSpec(
            account_id=account.id,
            description="Pet insurance",
            amount_minor=-1000,
            transaction_type="expense",
            category_id=category.id,
            cost_center_id=None,
            day_of_month=1,
            start_month=date(2024, 1, 1),
            end_month=None,
        ),
    )

    usage = category_usage(session, category.id)

    assert usage == CatalogUsage(movements=1, rules=2, templates=1, accounts=0)
    assert usage


def test_category_in_use_message_names_counts_and_places(session: Session) -> None:
    """The refusal says what still uses the category and where to change it."""
    category = create_category(session, _spec(name="Pets"))
    _rule(session, category=category)

    with pytest.raises(CatalogError) as raised:
        delete_category(session, category.id)

    message = raised.value.message("en")
    assert "0 movement(s), 1 rule(s) and 0 template(s)" in message
    assert "imported ones validated by hand or paired are locked" in message
    assert "they can be edited, not removed" in message
    assert "ccount" not in message
    spanish = raised.value.message("es")
    assert "1 regla(s)" in spanish
    assert "se pueden editar, no eliminar" in spanish


def test_delete_missing_items_raise(session: Session) -> None:
    """Deleting an unknown id reports a missing item."""
    with pytest.raises(CatalogError):
        delete_cost_center(session, uuid4())
    with pytest.raises(CatalogError):
        delete_category(session, uuid4())
