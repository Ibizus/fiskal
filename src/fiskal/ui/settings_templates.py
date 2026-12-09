"""Settings section: create, edit, deactivate and reactivate recurring templates.

A template generates one transaction per month for movements that never pass
through the bank. Editing a template only changes future months; generated
transactions are never rewritten. Deactivating stops generation but keeps the
history. Templates are never deleted. Creating, editing or reactivating a
template whose months reach a closed month is applied only after the owner
confirms a warning listing those months.
"""

from __future__ import annotations

from datetime import date
from uuid import UUID

import streamlit as st
from sqlalchemy.orm import Session

from fiskal.db.models import Account, Category, CostCenter, RecurringTemplate
from fiskal.entries import (
    ENTRY_TYPES,
    RecurringTemplateSpec,
    create_template,
    generate_missing_months,
    list_templates,
    set_template_active,
    update_template,
)
from fiskal.i18n import translate
from fiskal.services import list_accounts, list_categories, list_cost_centers
from fiskal.ui import closed_months_ack, settings_create
from fiskal.ui.forms import (
    FormValueError,
    format_optional_amount,
    parse_amount_minor,
    parse_optional_int,
)
from fiskal.ui.labels import (
    category_label,
    cost_center_label,
    format_minor_plain,
    status_marker,
    transaction_type_label,
)
from fiskal.ui.settings_search import filter_items, render_search

_TYPES = [entry_type.value for entry_type in ENTRY_TYPES]
_ACK_KEY = "settings_template"


def _create(spec: RecurringTemplateSpec) -> closed_months_ack.Operation:
    def operation(session: Session, ack: closed_months_ack.Acknowledgement) -> str:
        created = create_template(
            session,
            spec,
            acknowledged_closed_months=ack.months,
            acknowledged_duplicates=ack.duplicates,
        )
        generate_missing_months(
            session,
            templates=[created],
            acknowledged_closed_months=ack.months,
            acknowledged_duplicates=ack.duplicates,
        )
        settings_create.close(_CREATE_KEY)
        return translate("settings.template_created").format(name=created.description)

    return operation


def _update(
    template_id: UUID, spec: RecurringTemplateSpec
) -> closed_months_ack.Operation:
    def operation(session: Session, ack: closed_months_ack.Acknowledgement) -> str:
        template = update_template(
            session,
            template_id,
            spec,
            acknowledged_closed_months=ack.months,
            acknowledged_duplicates=ack.duplicates,
        )
        generate_missing_months(
            session,
            templates=[template],
            acknowledged_closed_months=ack.months,
            acknowledged_duplicates=ack.duplicates,
        )
        return translate("settings.template_saved")

    return operation


def _set_active(template_id: UUID, *, active: bool) -> closed_months_ack.Operation:
    def operation(session: Session, ack: closed_months_ack.Acknowledgement) -> str:
        template = set_template_active(
            session,
            template_id,
            active=active,
            acknowledged_closed_months=ack.months,
            acknowledged_duplicates=ack.duplicates,
        )
        generate_missing_months(
            session,
            templates=[template],
            acknowledged_closed_months=ack.months,
            acknowledged_duplicates=ack.duplicates,
        )
        return translate("settings.template_saved")

    return operation


def _index(options: list[object], value: object | None) -> int:
    return options.index(value) if value in options else 0


def _template_title(
    template: RecurringTemplate, categories_by_id: dict[object, Category]
) -> str:
    category = category_label(categories_by_id.get(template.category_id))
    return (
        f"{template.description} · {format_minor_plain(template.amount_minor)} · "
        f"{translate('settings.template_day')} {template.day_of_month} · "
        f"{category} {status_marker(template.is_active)}"
    ).strip()


def _current(all_items: list[object], current_id: object) -> object | None:
    return next((item for item in all_items if item.id == current_id), None)


def _choices(
    active: list[object], all_items: list[object], current_id: object
) -> list[object]:
    """Return active options, keeping an inactive current option selectable."""
    current = _current(all_items, current_id)
    if current is not None and current not in active:
        return [*active, current]
    return list(active)


def _read_spec(
    *,
    prefix: str,
    template: RecurringTemplate | None,
    accounts: list[Account],
    categories: list[Category],
    cost_centers: list[CostCenter],
) -> RecurringTemplateSpec | None:
    """Draw the template fields and return the spec, or ``None`` if unreadable."""
    account = st.selectbox(
        translate("transactions.account"),
        accounts,
        index=_index(accounts, template.account_id) if template else 0,
        format_func=lambda item: item.name,
        key=f"{prefix}_account",
    )
    description = st.text_input(
        translate("transactions.description"),
        value=template.description if template else "",
        key=f"{prefix}_description",
    )
    amount_text = st.text_input(
        translate("transactions.amount"),
        value=format_optional_amount(template.amount_minor) if template else "",
        help=translate("entries.amount_sign_help"),
        key=f"{prefix}_amount",
    )
    txn_type = st.selectbox(
        translate("transactions.type"),
        _TYPES,
        index=(_index(_TYPES, template.transaction_type) if template else 0),
        format_func=transaction_type_label,
        key=f"{prefix}_type",
    )
    category_ids = [category.id for category in categories]
    category = st.selectbox(
        translate("transactions.category"),
        categories,
        index=_index(category_ids, template.category_id) if template else 0,
        format_func=category_label,
        key=f"{prefix}_category",
    )
    cost_center_ids = [cost_center.id for cost_center in cost_centers]
    cost_center = st.selectbox(
        translate("transactions.cost_center"),
        [None, *cost_centers],
        index=(
            0
            if template is None or template.cost_center_id is None
            else _index(cost_center_ids, template.cost_center_id) + 1
        ),
        format_func=lambda item: (
            translate("common.none") if item is None else cost_center_label(item)
        ),
        key=f"{prefix}_cost_center",
    )
    day_text = st.text_input(
        translate("settings.template_day"),
        value=str(template.day_of_month) if template else "",
        help=translate("settings.template_day_help"),
        key=f"{prefix}_day",
    )
    start_month = st.date_input(
        translate("settings.template_start_month"),
        value=template.start_month if template else date.today(),
        help=translate("settings.template_start_month_help"),
        key=f"{prefix}_start_month",
    )
    has_end = st.checkbox(
        translate("settings.template_has_end"),
        value=template is not None and template.end_month is not None,
        key=f"{prefix}_has_end",
    )
    end_month = None
    if has_end:
        end_month = st.date_input(
            translate("settings.template_end_month"),
            value=(
                template.end_month
                if template is not None and template.end_month is not None
                else date.today()
            ),
            help=translate("settings.template_end_month_help"),
            key=f"{prefix}_end_month",
        )

    try:
        day = parse_optional_int(day_text)
        if day is None:
            st.error(translate("entries.error.day_invalid"))
            return None
        amount_minor = parse_amount_minor(amount_text)
    except FormValueError:
        st.error(translate("entries.error.amount_invalid"))
        return None
    if category is None:
        st.error(translate("validate.category_required"))
        return None
    return RecurringTemplateSpec(
        account_id=account.id,
        description=description,
        amount_minor=amount_minor,
        transaction_type=txn_type,
        category_id=category.id,
        cost_center_id=cost_center.id if cost_center is not None else None,
        day_of_month=day,
        start_month=start_month,
        end_month=end_month,
    )


_CREATE_KEY = "settings_template_create"


def _render_create(
    session: Session,
    accounts: list[Account],
    categories: list[Category],
    cost_centers: list[CostCenter],
) -> None:
    settings_create.render(
        _CREATE_KEY,
        translate("settings.template_create"),
        lambda: _create_form(session, accounts, categories, cost_centers),
    )


def _create_form(
    session: Session,
    accounts: list[Account],
    categories: list[Category],
    cost_centers: list[CostCenter],
) -> None:
    with st.form("settings_template_create", clear_on_submit=True):
        spec = _read_spec(
            prefix="settings_template_create",
            template=None,
            accounts=accounts,
            categories=categories,
            cost_centers=cost_centers,
        )
        submitted = st.form_submit_button(
            translate("settings.template_create"),
            key="settings_template_create_submit",
        )
    if not submitted or spec is None:
        return
    closed_months_ack.attempt(session, _ACK_KEY, _create(spec))


def _render_item(
    session: Session,
    template: RecurringTemplate,
    all_accounts: list[Account],
    all_categories: list[Category],
    all_cost_centers: list[CostCenter],
    categories_by_id: dict[object, Category],
) -> None:
    key = f"settings_template_{template.id}"
    accounts = _choices(
        [account for account in all_accounts if account.is_active],
        all_accounts,
        template.account_id,
    )
    categories = _choices(
        [category for category in all_categories if category.is_active],
        all_categories,
        template.category_id,
    )
    cost_centers = _choices(
        [cost_center for cost_center in all_cost_centers if cost_center.is_active],
        all_cost_centers,
        template.cost_center_id,
    )
    with st.expander(_template_title(template, categories_by_id)):
        with st.form(f"{key}_edit"):
            spec = _read_spec(
                prefix=key,
                template=template,
                accounts=accounts,
                categories=categories,
                cost_centers=cost_centers,
            )
            saved = st.form_submit_button(translate("settings.template_save"))
        toggled = st.button(
            translate(
                "settings.deactivate" if template.is_active else "settings.reactivate"
            ),
            key=f"{key}_toggle",
        )
    if saved and spec is not None:
        closed_months_ack.attempt(session, _ACK_KEY, _update(template.id, spec))
    if toggled:
        closed_months_ack.attempt(
            session,
            _ACK_KEY,
            _set_active(template.id, active=not template.is_active),
        )


def render_templates(session: Session) -> None:
    """Render the recurring template management section."""
    query = render_search("templates")
    st.caption(translate("settings.templates_intro"))
    st.warning(translate("settings.template_warning"))
    closed_months_ack.render(session, _ACK_KEY)
    accounts = list_accounts(session)
    categories = list_categories(session)
    cost_centers = list_cost_centers(session)
    if not accounts or not categories:
        st.caption(translate("transactions.no_accounts"))
        return
    _render_create(session, accounts, categories, cost_centers)

    all_accounts = list_accounts(session, active_only=False)
    all_categories = list_categories(session, active_only=False)
    all_cost_centers = list_cost_centers(session, active_only=False)
    categories_by_id = {category.id: category for category in all_categories}
    templates = list_templates(session)
    if not templates:
        st.caption(translate("settings.templates_empty"))
        return
    shown = filter_items(
        query,
        templates,
        lambda item: (
            item.description,
            category_label(categories_by_id.get(item.category_id)),
        ),
    )
    for template in shown:
        _render_item(
            session,
            template,
            all_accounts,
            all_categories,
            all_cost_centers,
            categories_by_id,
        )
