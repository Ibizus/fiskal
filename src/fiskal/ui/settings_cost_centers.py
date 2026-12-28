"""Settings section: list, create, rename, deactivate and reactivate cost centers."""

from __future__ import annotations

import streamlit as st
from sqlalchemy.orm import Session

from fiskal.classification import (
    CatalogError,
    cost_center_usage,
    create_cost_center,
    delete_cost_center,
    set_cost_center_active,
    update_cost_center,
)
from fiskal.db.models import CostCenter
from fiskal.i18n import translate
from fiskal.services import list_cost_centers
from fiskal.ui import settings_create
from fiskal.ui.labels import (
    cost_center_label,
    description_text,
    help_text,
    status_marker,
)
from fiskal.ui.messages import flash
from fiskal.ui.settings_delete import render_delete
from fiskal.ui.settings_search import filter_items, render_search

_CREATE_KEY = "settings_cost_center_create"


def _render_create(session: Session) -> None:
    settings_create.render(
        _CREATE_KEY,
        translate("settings.cost_center_create"),
        lambda: _create_form(session),
    )


def _create_form(session: Session) -> None:
    with st.form("settings_cost_center_create", clear_on_submit=True):
        name = st.text_input(translate("settings.name"))
        description = st.text_area(
            translate("settings.description"),
            help=translate("settings.description_help"),
            key="settings_cost_center_create_description",
        )
        submitted = st.form_submit_button(
            translate("settings.cost_center_create"),
            key="settings_cost_center_create_submit",
        )
    if not submitted:
        return
    try:
        created = create_cost_center(session, name, description)
    except CatalogError as exc:
        st.error(exc.message())
        return
    settings_create.close(_CREATE_KEY)
    flash(
        "success",
        translate("settings.cost_center_created").format(
            name=cost_center_label(created)
        ),
    )
    st.rerun()


def _render_delete(session: Session, cost_center: CostCenter, key: str) -> bool:
    usage = cost_center_usage(session, cost_center.id)
    reason = (
        translate("settings.error.cost_center_in_use").format(**usage.params())
        if usage
        else None
    )
    try:
        return render_delete(
            key,
            lambda: delete_cost_center(session, cost_center.id),
            blocked_reason=reason,
        )
    except CatalogError as exc:
        st.error(exc.message())
        return False


def _render_item(session: Session, cost_center: CostCenter) -> None:
    key = f"settings_cc_{cost_center.id}"
    title = f"{cost_center_label(cost_center)} {status_marker(cost_center.is_active)}"
    with st.expander(title):
        shown = description_text(cost_center)
        if shown:
            st.caption(shown)
        with st.form(f"{key}_rename"):
            name = st.text_input(
                translate("settings.name"),
                value=cost_center_label(cost_center),
                key=f"{key}_name",
            )
            description = st.text_area(
                translate("settings.description"),
                value=cost_center.description or "",
                placeholder=help_text(cost_center.name_key),
                help=translate("settings.description_help"),
                key=f"{key}_description",
            )
            renamed = st.form_submit_button(translate("settings.save"))
        toggled = st.button(
            translate(
                "settings.deactivate"
                if cost_center.is_active
                else "settings.reactivate"
            ),
            key=f"{key}_toggle",
        )
        deleted = _render_delete(session, cost_center, key)
    try:
        if deleted:
            st.rerun()
        if renamed:
            update_cost_center(session, cost_center.id, name, description)
            flash("success", translate("settings.saved"))
            st.rerun()
        if toggled:
            set_cost_center_active(
                session, cost_center.id, active=not cost_center.is_active
            )
            flash("success", translate("settings.saved"))
            st.rerun()
    except CatalogError as exc:
        st.error(exc.message())


def render_cost_centers(session: Session) -> None:
    """Render the cost center management section."""
    query = render_search("cost_centers")
    st.caption(translate("settings.cost_centers_intro"))
    _render_create(session)
    cost_centers = filter_items(
        query,
        list_cost_centers(session, active_only=False),
        lambda item: (cost_center_label(item), description_text(item)),
    )
    for cost_center in cost_centers:
        _render_item(session, cost_center)
