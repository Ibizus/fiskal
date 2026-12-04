"""Filter widgets shared by the Transactions and Reports pages.

Every widget takes a key prefix so each page keeps its own widget state while
drawing the same account, category, cost center and period filters.
"""

from __future__ import annotations

from datetime import date

import streamlit as st
from sqlalchemy.orm import Session

from fiskal.db.models import Account, Category, CostCenter
from fiskal.i18n import translate
from fiskal.reports.helpers import DATE_SHORTCUTS, date_range_shortcut
from fiskal.services import list_categories, list_cost_centers
from fiskal.ui.labels import category_label, cost_center_label, description_text

_DATE_SHORTCUT_OPTIONS = [None, "custom", *DATE_SHORTCUTS]


def _date_shortcut_label(value: str | None) -> str:
    if value is None:
        return translate("transactions.date_shortcut.all")
    if value == "custom":
        return translate("transactions.date_shortcut.custom")
    return translate(f"transactions.date_shortcut.{value}")


def render_account_filter(accounts: list[Account], key_prefix: str) -> list[Account]:
    """Draw the account multiselect and return the chosen accounts."""
    return st.multiselect(
        translate("transactions.account"),
        accounts,
        format_func=lambda value: value.name,
        key=f"{key_prefix}_account",
    )


def render_category_cost_center_filters(
    session: Session, key_prefix: str
) -> tuple[list[Category], list[CostCenter]]:
    """Draw the category and cost center multiselects with their descriptions."""
    categories = st.multiselect(
        translate("transactions.category"),
        list_categories(session, active_only=False),
        format_func=category_label,
        key=f"{key_prefix}_category",
    )
    cost_centers = st.multiselect(
        translate("transactions.cost_center"),
        list_cost_centers(session, active_only=False),
        format_func=cost_center_label,
        key=f"{key_prefix}_cost_center",
    )
    for chosen in (*categories, *cost_centers):
        shown = description_text(chosen)
        if shown:
            st.caption(shown)
    return categories, cost_centers


def render_period_filter(key_prefix: str) -> tuple[date | None, date | None]:
    """Draw the operation-date range with its shortcuts."""
    shortcut = st.selectbox(
        translate("transactions.date_shortcut"),
        _DATE_SHORTCUT_OPTIONS,
        format_func=_date_shortcut_label,
        key=f"{key_prefix}_date_shortcut",
    )
    if shortcut == "custom":
        from_date = st.date_input(
            translate("transactions.date_from"),
            value=None,
            key=f"{key_prefix}_date_from",
        )
        to_date = st.date_input(
            translate("transactions.date_to"),
            value=None,
            key=f"{key_prefix}_date_to",
        )
        return from_date, to_date
    if shortcut in DATE_SHORTCUTS:
        return date_range_shortcut(shortcut, date.today())
    return None, None
