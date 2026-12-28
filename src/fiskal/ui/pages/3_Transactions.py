"""Transactions page: filter, list, create, edit and delete transactions.

Any listed movement can be selected for editing. Manual and template-generated
rows are fully editable and deletable; imported bank rows only allow their note
and, unless paired as an internal transfer, their classification (ADR 0007).
Reclassifying a validated imported row needs a confirmation. A change to
a manual or template-generated row that touches a closed month is applied only
after the owner confirms a warning listing it.
"""

from __future__ import annotations

from uuid import UUID

import streamlit as st
from sqlalchemy.orm import Session

from fiskal.classification import ValidationError, return_to_queue, validate_transaction
from fiskal.db.models import Account, Category, CostCenter, Transaction
from fiskal.domain.enums import (
    CategoryNature,
    IncomeSource,
    TransactionStatus,
    TransactionType,
)
from fiskal.entries import (
    ENTRY_TYPES,
    EntriesError,
    ManualEntrySpec,
    create_manual_entry,
    delete_manual_entry,
    update_imported_note,
    update_manual_entry,
)
from fiskal.i18n import translate
from fiskal.reports.helpers import (
    TransactionFilter,
    list_transactions,
    transaction_totals,
)
from fiskal.services import (
    list_accounts,
    list_categories,
    list_cost_centers,
    list_persons,
)
from fiskal.ui import closed_months_ack
from fiskal.ui.filters import (
    render_account_filter,
    render_category_cost_center_filters,
    render_period_filter,
)
from fiskal.ui.forms import (
    FormValueError,
    format_optional_amount,
    parse_amount_minor,
)
from fiskal.ui.labels import (
    category_label,
    cost_center_label,
    format_minor,
    person_label,
    status_label,
    transaction_type_label,
)
from fiskal.ui.language import apply_profile_language
from fiskal.ui.messages import error_text, flash, show_flashes
from fiskal.ui.session import open_session
from fiskal.ui.validate_common import none_first_index

_TYPE_OPTIONS = [
    None,
    TransactionType.EXPENSE.value,
    TransactionType.INCOME.value,
    TransactionType.SAVINGS_INVESTMENT.value,
    TransactionType.INTERNAL_TRANSFER.value,
    TransactionType.REFUND.value,
]
_ENTRY_TYPES = [entry_type.value for entry_type in ENTRY_TYPES]
# ``VALIDATED_BY_RULE`` is a filter value only: those rows have status validated
# and carry the ``validated_by_rule`` marker.
VALIDATED_BY_RULE = "validated_by_rule"
_STATUS_OPTIONS = [
    None,
    TransactionStatus.PENDING.value,
    TransactionStatus.VALIDATED.value,
    VALIDATED_BY_RULE,
]
_NATURE_OPTIONS = [None, CategoryNature.FIXED.value, CategoryNature.VARIABLE.value]
_INCOME_SOURCE_OPTIONS = [None, *(source.value for source in IncomeSource)]
LIST_LIMIT = 500
_ACK_KEY = "transactions_entry"


def _type_option_label(value: str | None) -> str:
    if value is None:
        return translate("transactions.all_types")
    return transaction_type_label(value)


def _status_option_label(value: str | None) -> str:
    if value is None:
        return translate("transactions.all_statuses")
    if value == VALIDATED_BY_RULE:
        return translate("status.validated_by_rule")
    return status_label(value)


def _nature_option_label(value: str | None) -> str:
    if value is None:
        return translate("transactions.all_natures")
    return translate(f"transactions.nature.{value}")


def _income_source_option_label(value: str | None) -> str:
    if value is None:
        return translate("transactions.all_income_sources")
    return translate(f"settings.source.{value}")


def _index(options: list[object], value: object | None) -> int:
    return options.index(value) if value in options else 0


def _entry_type_index(value: str) -> int:
    return _ENTRY_TYPES.index(value) if value in _ENTRY_TYPES else 0


def _entry_label(txn: Transaction) -> str:
    return (
        f"{txn.operation_date.isoformat()} · "
        f"{format_minor(txn.amount_minor, txn.currency_code)} — "
        f"{txn.original_description}"
    )


def _active_with_current(options: list[object], current: object | None) -> list[object]:
    """Return active options, keeping ``current`` selectable when it is inactive."""
    active = [item for item in options if item.is_active]
    if current is not None and current not in active:
        active.append(current)
    return active


def _create(spec: ManualEntrySpec) -> closed_months_ack.Operation:
    def operation(session: Session, ack: closed_months_ack.Acknowledgement) -> str:
        create_manual_entry(
            session,
            spec,
            acknowledged_closed_months=ack.months,
            acknowledged_duplicates=ack.duplicates,
        )
        return translate("transactions.entry_created")

    return operation


def _update(txn_id: UUID, spec: ManualEntrySpec) -> closed_months_ack.Operation:
    def operation(session: Session, ack: closed_months_ack.Acknowledgement) -> str:
        update_manual_entry(
            session, txn_id, spec, acknowledged_closed_months=ack.months
        )
        return translate("transactions.entry_saved")

    return operation


def _delete(txn_id: UUID) -> closed_months_ack.Operation:
    def operation(session: Session, ack: closed_months_ack.Acknowledgement) -> str:
        delete_manual_entry(session, txn_id, acknowledged_closed_months=ack.months)
        return translate("transactions.entry_deleted")

    return operation


def _render_create_entry(session: Session) -> None:
    accounts = list_accounts(session)
    with st.expander(translate("transactions.new_entry")):
        if not accounts:
            st.caption(translate("transactions.no_accounts"))
            return
        categories = list_categories(session)
        cost_centers = list_cost_centers(session)
        with st.form("transactions_new_entry", clear_on_submit=True):
            account = st.selectbox(
                translate("transactions.account"),
                accounts,
                format_func=lambda item: item.name,
                key="new_entry_account",
            )
            op_date = st.date_input(
                translate("transactions.date"), key="new_entry_date"
            )
            description = st.text_input(
                translate("transactions.description"), key="new_entry_description"
            )
            amount_text = st.text_input(
                translate("transactions.amount"),
                help=translate("entries.amount_sign_help"),
                key="new_entry_amount",
            )
            chosen_type = st.selectbox(
                translate("transactions.type"),
                _ENTRY_TYPES,
                format_func=transaction_type_label,
                key="new_entry_type",
            )
            category = st.selectbox(
                translate("transactions.category"),
                [None, *categories],
                format_func=lambda item: (
                    translate("validate.choose_category")
                    if item is None
                    else category_label(item)
                ),
                key="new_entry_category",
            )
            cost_center = st.selectbox(
                translate("transactions.cost_center"),
                [None, *cost_centers],
                format_func=lambda item: (
                    translate("common.none")
                    if item is None
                    else cost_center_label(item)
                ),
                key="new_entry_cost_center",
            )
            note = st.text_area(translate("transactions.note"), key="new_entry_note")
            submitted = st.form_submit_button(
                translate("transactions.create_entry"), key="new_entry_submit"
            )
    if not submitted:
        return
    if category is None:
        st.error(translate("validate.category_required"))
        return
    try:
        amount_minor = parse_amount_minor(amount_text)
    except FormValueError:
        st.error(translate("entries.error.amount_invalid"))
        return
    spec = ManualEntrySpec(
        account_id=account.id,
        operation_date=op_date,
        description=description,
        amount_minor=amount_minor,
        transaction_type=chosen_type,
        category_id=category.id,
        cost_center_id=cost_center.id if cost_center is not None else None,
        note=note or None,
    )
    closed_months_ack.attempt(session, _ACK_KEY, _create(spec))


def _render_entry_editor(session: Session, txn: Transaction) -> None:
    all_accounts = list_accounts(session, active_only=False)
    current_account = next((a for a in all_accounts if a.id == txn.account_id), None)
    account_choices = _active_with_current(all_accounts, current_account)
    categories = list_categories(session, active_only=False)
    category_choices = _active_with_current(
        categories, next((c for c in categories if c.id == txn.category_id), None)
    )
    cost_centers = list_cost_centers(session, active_only=False)
    cost_center_choices = _active_with_current(
        cost_centers,
        next((c for c in cost_centers if c.id == txn.cost_center_id), None),
    )
    prefix = f"edit_entry_{txn.id}"

    with st.form(f"transactions_edit_entry_form_{txn.id}"):
        account = st.selectbox(
            translate("transactions.account"),
            account_choices,
            index=_index(account_choices, current_account),
            format_func=lambda item: item.name,
            key=f"{prefix}_account",
        )
        op_date = st.date_input(
            translate("transactions.date"),
            value=txn.operation_date,
            key=f"{prefix}_date",
        )
        description = st.text_input(
            translate("transactions.description"),
            value=txn.original_description,
            key=f"{prefix}_description",
        )
        amount_text = st.text_input(
            translate("transactions.amount"),
            value=format_optional_amount(txn.amount_minor),
            help=translate("entries.amount_sign_help"),
            key=f"{prefix}_amount",
        )
        chosen_type = st.selectbox(
            translate("transactions.type"),
            _ENTRY_TYPES,
            index=_entry_type_index(txn.transaction_type),
            format_func=transaction_type_label,
            key=f"{prefix}_type",
        )
        category = st.selectbox(
            translate("transactions.category"),
            [None, *category_choices],
            index=none_first_index([c.id for c in category_choices], txn.category_id),
            format_func=lambda item: (
                translate("validate.choose_category")
                if item is None
                else category_label(item)
            ),
            key=f"{prefix}_category",
        )
        cost_center = st.selectbox(
            translate("transactions.cost_center"),
            [None, *cost_center_choices],
            index=none_first_index(
                [c.id for c in cost_center_choices], txn.cost_center_id
            ),
            format_func=lambda item: (
                translate("common.none") if item is None else cost_center_label(item)
            ),
            key=f"{prefix}_cost_center",
        )
        note = st.text_area(
            translate("transactions.note"),
            value=txn.note or "",
            key=f"{prefix}_note",
        )
        saved = st.form_submit_button(
            translate("transactions.save_entry"), key=f"{prefix}_save"
        )

    confirmed = st.checkbox(
        translate("transactions.delete_confirm"), key=f"{prefix}_delete_confirm"
    )
    deleted = st.button(
        translate("transactions.delete_entry"), key=f"{prefix}_delete_button"
    )

    if saved:
        if category is None:
            st.error(translate("validate.category_required"))
            return
        try:
            amount_minor = parse_amount_minor(amount_text)
        except FormValueError:
            st.error(translate("entries.error.amount_invalid"))
            return
        spec = ManualEntrySpec(
            account_id=account.id,
            operation_date=op_date,
            description=description,
            amount_minor=amount_minor,
            transaction_type=chosen_type,
            category_id=category.id,
            cost_center_id=cost_center.id if cost_center is not None else None,
            note=note or None,
        )
        closed_months_ack.attempt(session, _ACK_KEY, _update(txn.id, spec))
    if deleted:
        if not confirmed:
            st.error(translate("transactions.delete_not_confirmed"))
            return
        closed_months_ack.attempt(session, _ACK_KEY, _delete(txn.id))


def _classification_changed(
    txn: Transaction,
    chosen_type: str | None,
    category: Category | None,
    cost_center: CostCenter | None,
) -> bool:
    """Return whether the form's classification differs from the stored one."""
    return (
        chosen_type != txn.transaction_type
        or (category.id if category is not None else None) != txn.category_id
        or (cost_center.id if cost_center is not None else None) != txn.cost_center_id
    )


def _render_imported_editor(session: Session, txn: Transaction) -> None:
    prefix = f"edit_imported_{txn.id}"
    st.caption(translate("transactions.imported_locked"))
    editable = txn.paired_transaction_id is None
    validated = txn.status == TransactionStatus.VALIDATED.value
    categories = list_categories(session, active_only=False)
    category_choices = _active_with_current(
        categories, next((c for c in categories if c.id == txn.category_id), None)
    )
    cost_centers = list_cost_centers(session, active_only=False)
    cost_center_choices = _active_with_current(
        cost_centers,
        next((c for c in cost_centers if c.id == txn.cost_center_id), None),
    )
    if not editable:
        st.caption(translate("transactions.paired_locked"))
    with st.form(f"transactions_edit_imported_form_{txn.id}"):
        chosen_type = category = cost_center = None
        confirmed = False
        if editable:
            if validated:
                st.warning(translate("transactions.validated_warning"))
            chosen_type = st.selectbox(
                translate("transactions.type"),
                _ENTRY_TYPES,
                index=_entry_type_index(txn.transaction_type),
                format_func=transaction_type_label,
                key=f"{prefix}_type",
            )
            category = st.selectbox(
                translate("transactions.category"),
                [None, *category_choices],
                index=none_first_index(
                    [c.id for c in category_choices], txn.category_id
                ),
                format_func=lambda item: (
                    translate("validate.choose_category")
                    if item is None
                    else category_label(item)
                ),
                key=f"{prefix}_category",
            )
            cost_center = st.selectbox(
                translate("transactions.cost_center"),
                [None, *cost_center_choices],
                index=none_first_index(
                    [c.id for c in cost_center_choices], txn.cost_center_id
                ),
                format_func=lambda item: (
                    translate("common.none")
                    if item is None
                    else cost_center_label(item)
                ),
                key=f"{prefix}_cost_center",
            )
            if validated:
                # Keyed by the stored classification so a saved change asks again.
                confirmed = st.checkbox(
                    translate("transactions.reclassify_confirm"),
                    key=(
                        f"{prefix}_confirm_{txn.transaction_type}_"
                        f"{txn.category_id}_{txn.cost_center_id}"
                    ),
                )
        note = st.text_area(
            translate("transactions.note"),
            value=txn.note or "",
            key=f"{prefix}_note",
        )
        saved = st.form_submit_button(
            translate(
                "transactions.save_imported_validate"
                if editable and not validated
                else "transactions.save_imported"
            ),
            key=f"{prefix}_save",
        )
    if not saved:
        return
    try:
        if editable and _classification_changed(
            txn, chosen_type, category, cost_center
        ):
            if category is None:
                st.error(translate("validate.category_required"))
                return
            validate_transaction(
                session,
                txn.id,
                transaction_type=chosen_type,
                category_id=category.id,
                cost_center_id=cost_center.id if cost_center is not None else None,
                person_id=txn.person_id,
                acknowledged_validated=confirmed,
            )
        update_imported_note(session, txn.id, note)
    except ValidationError as exc:
        st.error(error_text(exc))
        return
    except EntriesError as exc:
        st.error(exc.message())
        return
    flash("success", translate("transactions.movement_saved"))
    st.rerun()


def _render_edit_movement(session: Session, transactions: list[Transaction]) -> None:
    """Let the owner pick any listed movement and edit what ADR 0007 allows."""
    with st.expander(translate("transactions.edit_movement")):
        chosen = st.selectbox(
            translate("transactions.select_movement"),
            transactions,
            format_func=_entry_label,
            key="edit_movement_select",
        )
        # The selectbox may return the object kept from a previous run; read
        # the current row so the editor reflects the latest saved state.
        chosen = session.get(Transaction, chosen.id) or chosen
        if chosen.is_manual:
            _render_entry_editor(session, chosen)
        else:
            _render_imported_editor(session, chosen)


def _render_entries(session: Session) -> None:
    closed_months_ack.render(session, _ACK_KEY)
    _render_create_entry(session)


def _render_catalog_filters(
    session: Session,
) -> tuple[list[Category], list[CostCenter], str | None]:
    """Draw the category, cost center and fixed/variable filters."""
    categories, cost_centers = render_category_cost_center_filters(
        session, "transactions"
    )
    nature = st.selectbox(
        translate("transactions.nature"),
        _NATURE_OPTIONS,
        format_func=_nature_option_label,
        key="transactions_nature",
    )
    return categories, cost_centers, nature


def _row_status_label(txn: Transaction) -> str:
    if txn.validated_by_rule:
        return translate("status.validated_by_rule")
    return status_label(txn.status)


def _origin_label(txn: Transaction) -> str:
    """Return the origin marker for manual and generated entries.

    Imported rows carry a placeholder origin that means nothing, so they show
    no origin here.
    """
    if not txn.is_manual:
        return ""
    return translate(f"origin.{txn.origin}")


def _render_send_back(session: Session, transactions: list[Transaction]) -> None:
    marked = [txn for txn in transactions if txn.validated_by_rule]
    if not marked:
        return
    chosen = st.selectbox(
        translate("transactions.send_back_select"),
        marked,
        format_func=lambda txn: (
            f"{txn.operation_date.isoformat()} · "
            f"{format_minor(txn.amount_minor, txn.currency_code)} — "
            f"{txn.original_description}"
        ),
        key="transactions_send_back",
    )
    if st.button(
        translate("transactions.send_back"),
        help=translate("transactions.send_back_help"),
        key="transactions_send_back_button",
    ):
        try:
            return_to_queue(session, chosen.id)
        except ValidationError as exc:
            st.error(error_text(exc))
            return
        flash("success", translate("transactions.sent_back"))
        st.rerun()


def _render_totals(
    session: Session, filters: TransactionFilter, currency_code: str
) -> None:
    """Show the totals for the whole filtered set, above the table."""
    totals = transaction_totals(session, filters)
    # At most three metrics per row: four columns in the centered layout are
    # too narrow and truncate amounts such as "1400.00 EUR" with an ellipsis.
    top = st.columns(3)
    bottom = st.columns(2)
    top[0].metric(translate("transactions.total_movements"), str(totals.count))
    top[1].metric(
        translate("transactions.total_income"),
        format_minor(totals.income_minor, currency_code),
    )
    top[2].metric(
        translate("transactions.total_refunds"),
        format_minor(totals.refund_minor, currency_code),
    )
    bottom[0].metric(
        translate("transactions.total_expenses"),
        format_minor(totals.expense_minor, currency_code),
    )
    bottom[1].metric(
        translate("transactions.total_balance"),
        format_minor(totals.balance_minor, currency_code),
    )


def _active_advanced_filters(filters: TransactionFilter) -> int:
    """Count the advanced filters that narrow the list in the filter in effect."""
    applied = (
        filters.account_ids,
        filters.transaction_type,
        filters.status,
        filters.category_ids,
        filters.cost_center_ids,
        filters.nature,
        filters.income_source,
        filters.operation_date_from or filters.operation_date_to,
    )
    return sum(1 for value in applied if value)


def _render_filters(
    session: Session, accounts: list[Account]
) -> tuple[TransactionFilter, bool]:
    """Draw the search bar and the advanced filters; return the filter in effect."""
    query = st.text_input(translate("transactions.search"), key="transactions_query")
    active_note = st.empty()
    with st.expander(translate("transactions.advanced_search")):
        selected_accounts = render_account_filter(accounts, "transactions")
        chosen_type = st.selectbox(
            translate("transactions.type"),
            _TYPE_OPTIONS,
            format_func=_type_option_label,
            key="transactions_type",
        )
        chosen_status = st.selectbox(
            translate("transactions.status"),
            _STATUS_OPTIONS,
            format_func=_status_option_label,
            key="transactions_status",
        )
        categories, cost_centers, nature = _render_catalog_filters(session)
        income_source = st.selectbox(
            translate("transactions.income_source"),
            _INCOME_SOURCE_OPTIONS,
            format_func=_income_source_option_label,
            key="transactions_income_source",
        )
        from_date, to_date = render_period_filter("transactions")

    by_rule = chosen_status == VALIDATED_BY_RULE
    filters = TransactionFilter(
        account_ids=tuple(item.id for item in selected_accounts),
        transaction_type=chosen_type,
        status=TransactionStatus.VALIDATED.value if by_rule else chosen_status,
        validated_by_rule=True if by_rule else None,
        query=query or None,
        category_ids=tuple(item.id for item in categories),
        cost_center_ids=tuple(item.id for item in cost_centers),
        nature=nature,
        income_source=income_source,
        operation_date_from=from_date,
        operation_date_to=to_date,
    )
    active = _active_advanced_filters(filters)
    if active:
        active_note.caption(
            translate("transactions.advanced_active").format(count=active)
        )
    return filters, by_rule


def _render_table(
    session: Session,
    accounts: list[Account],
    filters: TransactionFilter,
    by_rule: bool,
) -> None:
    _render_totals(session, filters, accounts[0].currency_code)
    transactions = list_transactions(session, filters, limit=LIST_LIMIT)
    if not transactions:
        st.info(translate("transactions.empty"))
        return
    if len(transactions) == LIST_LIMIT:
        st.caption(translate("transactions.limit_reached").format(limit=LIST_LIMIT))

    account_names = {
        item.id: item.name for item in list_accounts(session, active_only=False)
    }
    categories_by_id = {
        item.id: item for item in list_categories(session, active_only=False)
    }
    cost_centers_by_id = {
        item.id: item for item in list_cost_centers(session, active_only=False)
    }
    persons_by_id = {item.id: item.name for item in list_persons(session)}

    rows = []
    for txn in transactions:
        rows.append(
            {
                translate("transactions.date"): txn.operation_date.isoformat(),
                translate("transactions.description"): txn.original_description,
                translate("transactions.account"): account_names.get(
                    txn.account_id, ""
                ),
                translate("transactions.type"): transaction_type_label(
                    txn.transaction_type
                ),
                translate("transactions.category"): category_label(
                    categories_by_id.get(txn.category_id)
                ),
                translate("transactions.cost_center"): cost_center_label(
                    cost_centers_by_id.get(txn.cost_center_id)
                ),
                translate("transactions.person"): person_label(
                    persons_by_id.get(txn.person_id)
                ),
                translate("transactions.note"): txn.note or "",
                translate("transactions.origin"): _origin_label(txn),
                translate("transactions.status"): _row_status_label(txn),
                translate("transactions.amount"): format_minor(
                    txn.amount_minor, txn.currency_code
                ),
            }
        )
    st.dataframe(rows, use_container_width=True, hide_index=True)
    _render_edit_movement(session, transactions)
    if by_rule:
        _render_send_back(session, transactions)


def main() -> None:
    """Render the transactions page."""
    apply_profile_language()
    st.set_page_config(page_title=translate("nav.transactions"), page_icon="🧾")
    st.header(translate("nav.transactions"))
    st.caption(translate("transactions.intro"))
    show_flashes()
    with open_session() as session:
        accounts = list_accounts(session, active_only=False)
        if not accounts:
            _render_entries(session)
            st.info(translate("transactions.empty"))
            return
        filters, by_rule = _render_filters(session, accounts)
        _render_entries(session)
        _render_table(session, accounts, filters, by_rule)


if __name__ == "__main__":
    main()
