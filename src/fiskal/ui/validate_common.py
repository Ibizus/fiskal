"""Widget helpers shared by the Validate page's queue and guided views."""

from __future__ import annotations

from fiskal.db.models import Category, CostCenter, Person
from fiskal.domain.enums import CategoryKind, TransactionType
from fiskal.i18n import translate
from fiskal.ui.labels import category_label, cost_center_label, person_label

TYPE_OPTIONS = [
    TransactionType.EXPENSE.value,
    TransactionType.INCOME.value,
    TransactionType.SAVINGS_INVESTMENT.value,
    TransactionType.REFUND.value,
]


PERSONAL_COST_CENTER_KEY = "costcenter.personal"


def personal_cost_center_id(cost_centers: list[CostCenter]) -> object | None:
    """Return the id of the built-in Personal cost center, if it is offered."""
    for cost_center in cost_centers:
        if cost_center.name_key == PERSONAL_COST_CENTER_KEY:
            return cost_center.id
    return None


def categories_for_type(
    categories: list[Category], transaction_type: str
) -> list[Category]:
    """Return the categories that fit ``transaction_type``, sorted by name.

    Income takes income categories; every other type takes expense categories,
    the same rule the validation service enforces.
    """
    kind = (
        CategoryKind.INCOME
        if transaction_type == TransactionType.INCOME.value
        else CategoryKind.EXPENSE
    )
    fitting = [category for category in categories if category.kind == kind.value]
    return sorted(fitting, key=lambda category: category_label(category).casefold())


def none_first_index(ids: list[object], value: object | None) -> int:
    """Return the selectbox index of ``value`` when ``None`` is option zero."""
    if value is None:
        return 0
    try:
        return ids.index(value) + 1
    except ValueError:
        return 0


def category_option_label(category: Category | None) -> str:
    """Return the label of a category option, or the prompt for ``None``."""
    if category is None:
        return translate("validate.choose_category")
    return category_label(category)


def cost_center_option_label(cost_center: CostCenter | None) -> str:
    """Return the label of a cost center option, or "None" for ``None``."""
    if cost_center is None:
        return translate("common.none")
    return cost_center_label(cost_center)


def person_option_label(person: Person | None) -> str:
    """Return the label of a person option, or "Unattributed" for ``None``."""
    if person is None:
        return translate("person.unattributed")
    return person_label(person.name)
