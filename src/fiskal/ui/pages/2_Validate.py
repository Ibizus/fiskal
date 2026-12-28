"""Validate page: review the pending queue and confirm internal-transfer pairs."""

from __future__ import annotations

import streamlit as st
from sqlalchemy.orm import Session

from fiskal.classification import (
    ValidationError,
    confirm_pair,
    find_proposals_for_transaction_ids,
    list_pending_transactions,
    pending_proposals,
    proposal_leg_ids,
    reject_pair,
    suggest_from_history,
    validate_and_create_rule,
    validate_transaction,
)
from fiskal.db.models import Category, CostCenter, Person, Transaction
from fiskal.domain.enums import TransactionType
from fiskal.domain.rule_matching import RuleValidationError
from fiskal.domain.transfer_pairing import PairingError, PairProposal
from fiskal.i18n import translate
from fiskal.services import (
    list_accounts,
    list_categories,
    list_cost_centers,
    list_persons,
)
from fiskal.ui.labels import category_label, format_minor, transaction_type_label
from fiskal.ui.language import apply_profile_language
from fiskal.ui.messages import error_text, flash, show_flashes
from fiskal.ui.navigation import show_settings_link
from fiskal.ui.session import open_session
from fiskal.ui.validate_common import (
    TYPE_OPTIONS,
    categories_for_type,
    category_option_label,
    cost_center_option_label,
    none_first_index,
    person_option_label,
    personal_cost_center_id,
)
from fiskal.ui.validate_guided import render_guided, render_progress

QUEUE_PAGE_SIZE = 25


def _default_type_value(txn: Transaction) -> str:
    if txn.amount_minor >= 0:
        return TransactionType.INCOME.value
    return TransactionType.EXPENSE.value


def _type_index(txn: Transaction, value: str) -> int:
    if value not in TYPE_OPTIONS:
        value = _default_type_value(txn)
    return TYPE_OPTIONS.index(value)


def _render_transaction(
    session: Session,
    txn: Transaction,
    categories: list[Category],
    cost_centers: list[CostCenter],
    persons: list[Person],
    account_names: dict[object, str],
) -> None:
    categories_by_id = {category.id: category for category in categories}
    cost_center_ids = [cost_center.id for cost_center in cost_centers]
    person_ids = [person.id for person in persons]

    suggestion = suggest_from_history(session, txn.id)
    category_id = txn.category_id
    cost_center_id = txn.cost_center_id
    type_value = txn.transaction_type
    if suggestion is not None and category_id is None:
        type_value = suggestion.preselected.transaction_type.value
        category_id = suggestion.preselected.category_id
        if cost_center_id is None:
            cost_center_id = suggestion.preselected.cost_center_id
    if cost_center_id is None:
        cost_center_id = personal_cost_center_id(cost_centers)

    caption = (
        f"{account_names.get(txn.account_id, '')} · "
        f"{txn.operation_date.isoformat()} · "
        f"{format_minor(txn.amount_minor, txn.currency_code)} — "
        f"{txn.original_description}"
    )
    st.caption(caption)
    if suggestion is not None:
        suggested = categories_by_id.get(suggestion.preselected.category_id)
        if suggested is not None:
            st.caption(
                f"{translate('validate.history')}: {category_label(suggested)} "
                f"({suggestion.preselected.count})"
            )

    # The type sits outside the form so changing it refreshes the category list.
    chosen_type = st.selectbox(
        translate("validate.type"),
        TYPE_OPTIONS,
        index=_type_index(txn, type_value),
        format_func=transaction_type_label,
        key=f"validate_{txn.id}_type",
    )
    fitting = categories_for_type(categories, chosen_type)
    category_ids = [category.id for category in fitting]

    with st.form(f"validate_{txn.id}"):
        chosen_category = st.selectbox(
            translate("validate.category"),
            [None, *fitting],
            index=none_first_index(category_ids, category_id),
            format_func=category_option_label,
            # The type is part of the key so switching it clears a stale pick.
            key=f"validate_{txn.id}_{chosen_type}_category",
        )
        chosen_cost_center = st.selectbox(
            translate("validate.cost_center"),
            [None, *cost_centers],
            index=none_first_index(cost_center_ids, cost_center_id),
            format_func=cost_center_option_label,
            key=f"validate_{txn.id}_cost_center",
        )
        chosen_person = st.selectbox(
            translate("validate.person"),
            [None, *persons],
            index=none_first_index(person_ids, txn.person_id),
            format_func=person_option_label,
            key=f"validate_{txn.id}_person",
        )

        create_rule = st.checkbox(
            translate("validate.create_rule"),
            help=translate("validate.create_rule_help"),
            key=f"validate_{txn.id}_create_rule",
        )
        pattern = st.text_input(
            translate("validate.rule_pattern"),
            help=translate("validate.rule_pattern_help"),
            value=(txn.counterparty or txn.normalized_description).strip(),
            key=f"validate_{txn.id}_pattern",
        )
        rule_cost_center = st.selectbox(
            translate("validate.rule_cost_center"),
            [None, *cost_centers],
            help=translate("validate.rule_cost_center_help"),
            format_func=cost_center_option_label,
            key=f"validate_{txn.id}_rule_cost_center",
        )

        # Confirming the proposal as shown and saving a correction are the same
        # action: the movement is validated with whatever the fields hold.
        submitted = st.form_submit_button(
            translate("validate.submit"),
            help=translate("validate.submit_help"),
            key=f"validate_{txn.id}_submit",
        )

    if not submitted:
        return

    if chosen_category is None:
        st.error(translate("validate.category_required"))
        return
    cost_center_id = chosen_cost_center.id if chosen_cost_center is not None else None
    person_id = chosen_person.id if chosen_person is not None else None
    try:
        if create_rule:
            outcome = validate_and_create_rule(
                session,
                txn.id,
                transaction_type=chosen_type,
                category_id=chosen_category.id,
                cost_center_id=cost_center_id,
                person_id=person_id,
                pattern=pattern or None,
                rule_cost_center_id=(
                    rule_cost_center.id if rule_cost_center is not None else None
                ),
            )
            flash("success", translate("validate.validated"))
            flash(
                "success",
                translate("validate.rule_created").format(
                    count=outcome.validated_count
                ),
            )
        else:
            validate_transaction(
                session,
                txn.id,
                transaction_type=chosen_type,
                category_id=chosen_category.id,
                cost_center_id=cost_center_id,
                person_id=person_id,
            )
            flash("success", translate("validate.validated"))
    except (RuleValidationError, ValidationError) as exc:
        st.error(error_text(exc))
        return
    st.rerun()


def _render_pair_proposals(session: Session, proposals: list[PairProposal]) -> None:
    if not proposals:
        st.caption(translate("validate.pair_none"))
        return

    st.subheader(translate("validate.pair_proposals"))
    account_names = {
        account.id: account.name
        for account in list_accounts(session, active_only=False)
    }
    for proposal in proposals:
        source = session.get(Transaction, proposal.source_id)
        candidate = session.get(Transaction, proposal.candidate_id)
        if source is None or candidate is None:
            continue
        st.write(
            f"{account_names.get(source.account_id, '')} "
            f"{format_minor(source.amount_minor, source.currency_code)} → "
            f"{account_names.get(candidate.account_id, '')} "
            f"{format_minor(candidate.amount_minor, candidate.currency_code)}"
        )
        confirm_col, reject_col = st.columns(2)
        if confirm_col.button(
            translate("validate.confirm_pair"),
            key=f"pair_confirm_{source.id}_{candidate.id}",
        ):
            try:
                confirm_pair(session, source.id, candidate.id)
            except PairingError as exc:
                st.error(error_text(exc))
                continue
            flash("success", translate("validate.pair_confirmed"))
            st.rerun()
        if reject_col.button(
            translate("validate.reject_pair"),
            key=f"pair_reject_{source.id}_{candidate.id}",
        ):
            try:
                reject_pair(session, source.id, candidate.id)
            except PairingError as exc:
                st.error(error_text(exc))
                continue
            flash("success", translate("validate.pair_rejected"))
            st.rerun()


def _render_queue(
    session: Session, pending: list[Transaction], proposals: list[PairProposal]
) -> None:
    in_proposal = {proposal.source_id for proposal in proposals} | {
        proposal.candidate_id for proposal in proposals
    }
    queue = [txn for txn in pending if txn.id not in in_proposal]
    if not queue:
        st.info(translate("validate.empty"))
        return

    st.subheader(translate("validate.queue_title"))
    if len(queue) > QUEUE_PAGE_SIZE:
        st.caption(
            translate("validate.page_limit").format(
                shown=QUEUE_PAGE_SIZE, total=len(queue)
            )
        )

    categories = list_categories(session)
    cost_centers = list_cost_centers(session)
    persons = list_persons(session)
    account_names = {
        account.id: account.name
        for account in list_accounts(session, active_only=False)
    }
    for txn in queue[:QUEUE_PAGE_SIZE]:
        _render_transaction(
            session, txn, categories, cost_centers, persons, account_names
        )


VIEW_QUEUE = "queue"
VIEW_BY_CONCEPT = "by_concept"
_VIEW_KEY = "validate_view"


def _view_label(view: str) -> str:
    return translate(f"validate.view.{view}")


def _render_queue_view(session: Session) -> None:
    pending = list_pending_transactions(session)
    proposals = find_proposals_for_transaction_ids(session, [txn.id for txn in pending])
    _render_pair_proposals(session, proposals)
    _render_queue(session, pending, proposals)


def _render_guided_view(session: Session) -> None:
    proposals = pending_proposals(session)
    _render_pair_proposals(session, proposals)
    render_guided(session, proposal_leg_ids(proposals))


def main() -> None:
    """Render the validate page."""
    apply_profile_language()
    st.set_page_config(page_title=translate("nav.validate"), page_icon="✅")
    st.header(translate("nav.validate"))
    show_flashes()
    with open_session() as session:
        if not list_cost_centers(session):
            st.info(translate("validate.no_active_cost_center"))
            show_settings_link()
        render_progress(session)
        view = st.radio(
            translate("validate.view"),
            [VIEW_QUEUE, VIEW_BY_CONCEPT],
            format_func=_view_label,
            horizontal=True,
            key=_VIEW_KEY,
        )
        if view == VIEW_BY_CONCEPT:
            _render_guided_view(session)
        else:
            _render_queue_view(session)


if __name__ == "__main__":
    main()
