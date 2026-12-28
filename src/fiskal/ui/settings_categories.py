"""Settings section: list, create, edit and deactivate categories."""

from __future__ import annotations

import streamlit as st
from sqlalchemy.orm import Session

from fiskal.classification import (
    CatalogError,
    CategorySpec,
    category_usage,
    create_category,
    delete_category,
    set_category_active,
    update_category,
)
from fiskal.db.models import Category
from fiskal.domain.enums import (
    CategoryKind,
    CategoryNature,
    IncomeSource,
    ProrationAnchor,
)
from fiskal.i18n import translate
from fiskal.services import list_categories
from fiskal.ui import settings_create
from fiskal.ui.forms import FormValueError, format_optional_int, parse_optional_int
from fiskal.ui.labels import category_label, description_text, help_text, status_marker
from fiskal.ui.messages import flash
from fiskal.ui.settings_delete import render_delete
from fiskal.ui.settings_search import filter_items, render_search

_KINDS = [member.value for member in CategoryKind]
_NATURES = [member.value for member in CategoryNature]
_SOURCES = [member.value for member in IncomeSource]
_ANCHORS = [member.value for member in ProrationAnchor]
_CREATE_PREFIX = "settings_category_create"
_CREATE_VERSION = "settings_category_create_version"


def _spec_from_inputs(prefix: str, category: Category | None) -> CategorySpec | None:
    """Draw the category fields and return the spec, or ``None`` if unreadable."""
    name = st.text_input(
        translate("settings.name"),
        value=category_label(category) if category else "",
        key=f"{prefix}_name",
    )
    description = st.text_area(
        translate("settings.description"),
        value=(category.description or "") if category else "",
        placeholder=help_text(category.name_key) if category else "",
        help=translate("settings.description_help"),
        key=f"{prefix}_description",
    )
    kind = st.selectbox(
        translate("settings.kind"),
        _KINDS,
        index=_KINDS.index(category.kind) if category else 0,
        format_func=lambda value: translate(f"settings.kind.{value}"),
        key=f"{prefix}_kind",
    )
    nature = st.selectbox(
        translate("settings.nature"),
        _NATURES,
        index=_NATURES.index(category.nature) if category else 1,
        format_func=lambda value: translate(f"settings.nature.{value}"),
        key=f"{prefix}_nature",
    )
    source: str | None = None
    if kind == CategoryKind.INCOME.value:
        source = st.selectbox(
            translate("settings.income_source"),
            _SOURCES,
            index=_SOURCES.index(category.income_source)
            if category and category.income_source
            else 0,
            format_func=lambda value: translate(f"settings.source.{value}"),
            help=translate("settings.income_source_help"),
            key=f"{prefix}_source",
        )
    months_text = st.text_input(
        translate("settings.proration_months"),
        value=format_optional_int(category.default_proration_months)
        if category
        else "",
        help=translate("settings.proration_months_help"),
        key=f"{prefix}_months",
    )
    try:
        months = parse_optional_int(months_text)
    except FormValueError:
        st.error(translate("settings.invalid_number"))
        return None
    anchor_value = category.proration_anchor if category else _ANCHORS[0]
    if anchor_value not in _ANCHORS:
        anchor_value = _ANCHORS[0]
    anchor = st.selectbox(
        translate("settings.proration_anchor"),
        _ANCHORS,
        index=_ANCHORS.index(anchor_value),
        format_func=lambda value: translate(f"settings.proration_anchor.{value}"),
        help=translate("settings.proration_anchor_help"),
        key=f"{prefix}_anchor",
    )
    return CategorySpec(
        name=name,
        kind=kind,
        nature=nature,
        income_source=source,
        default_proration_months=months,
        proration_anchor=anchor,
        description=description,
    )


_CREATE_KEY = "settings_category_create"


def _render_create(session: Session) -> None:
    settings_create.render(
        _CREATE_KEY,
        translate("settings.category_create"),
        lambda: _create_form(session),
    )


def _create_form(session: Session) -> None:
    # Plain widgets, not ``st.form``: the income source field must react to the
    # selected kind. A successful creation bumps the version in the widget keys,
    # so the browser renders new, empty widgets instead of the stale values.
    version = st.session_state.get(_CREATE_VERSION, 0)
    spec = _spec_from_inputs(f"{_CREATE_PREFIX}_{version}", None)
    submitted = st.button(
        translate("settings.category_create"),
        key="settings_category_create_submit",
    )
    if not submitted or spec is None:
        return
    try:
        created = create_category(session, spec)
    except CatalogError as exc:
        st.error(exc.message())
        return
    st.session_state[_CREATE_VERSION] = version + 1
    settings_create.close(_CREATE_KEY)
    flash(
        "success",
        translate("settings.category_created").format(name=category_label(created)),
    )
    st.rerun()


def _render_delete(session: Session, category: Category, key: str) -> bool:
    usage = category_usage(session, category.id)
    reason = (
        translate("settings.error.category_in_use").format(**usage.params())
        if usage
        else None
    )
    try:
        return render_delete(
            key,
            lambda: delete_category(session, category.id),
            blocked_reason=reason,
        )
    except CatalogError as exc:
        st.error(exc.message())
        return False


def _render_item(session: Session, category: Category) -> None:
    key = f"settings_cat_{category.id}"
    title = f"{category_label(category)} {status_marker(category.is_active)}"
    with st.expander(title):
        shown = description_text(category)
        if shown:
            st.caption(shown)
        spec = _spec_from_inputs(key, category)
        saved = st.button(translate("settings.save"), key=f"{key}_save")
        toggled = st.button(
            translate(
                "settings.deactivate" if category.is_active else "settings.reactivate"
            ),
            key=f"{key}_toggle",
        )
        deleted = _render_delete(session, category, key)
    try:
        if deleted:
            st.rerun()
        if saved and spec is not None:
            update_category(session, category.id, spec)
            flash("success", translate("settings.saved"))
            st.rerun()
        if toggled:
            set_category_active(session, category.id, active=not category.is_active)
            flash("success", translate("settings.saved"))
            st.rerun()
    except CatalogError as exc:
        st.error(exc.message())


def render_categories(session: Session) -> None:
    """Render the category management section."""
    query = render_search("categories")
    st.caption(translate("settings.categories_intro"))
    _render_create(session)
    categories = filter_items(
        query,
        list_categories(session, active_only=False),
        lambda item: (category_label(item), description_text(item)),
    )
    for category in categories:
        _render_item(session, category)
