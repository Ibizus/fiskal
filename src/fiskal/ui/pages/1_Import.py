"""Import page: upload a bank statement and revert whole imports."""

from __future__ import annotations

import streamlit as st
from sqlalchemy.orm import Session

from fiskal.i18n import translate
from fiskal.importers import (
    ImporterError,
    ImportRevertError,
    OpenbankImporter,
    ParserWarning,
    RevertImpact,
    RevolutImporter,
    import_statement,
    preview_revert,
    revert_import,
)
from fiskal.importers.base import (
    ClosedMonthImportError,
    ClosedMonthRevertError,
    ImportNotFoundError,
    ImportSummary,
)
from fiskal.month_close import format_months
from fiskal.services import (
    AccountCreationError,
    create_account,
    create_person,
    list_accounts,
    list_imports,
    list_persons,
)
from fiskal.ui.language import apply_profile_language
from fiskal.ui.messages import error_text, flash, show_flashes
from fiskal.ui.session import open_session

_ALLOWED_TYPES = ["xls", "html", "htm", "csv"]

_BANK_IMPORTERS = {
    "openbank": OpenbankImporter,
    "revolut": RevolutImporter,
}


def _bank_label(bank: str) -> str:
    return translate(f"import.bank.{bank}")


def _account_label(account: object) -> str:
    hint = getattr(account, "account_hint", None)
    name = getattr(account, "name", "")
    if hint:
        return f"{name} ({translate('import.account_hint_suffix')} {hint})"
    return name


def _import_label(import_row: object) -> str:
    file_name = getattr(import_row, "file_name", "")
    imported_at = getattr(import_row, "imported_at", "")
    if imported_at:
        return f"{file_name} — {imported_at:%Y-%m-%d %H:%M}"
    return str(file_name)


def _warning_text(warning: str | ParserWarning) -> str:
    if isinstance(warning, ParserWarning):
        return translate(warning.key).format(count=warning.count)
    return warning


def _render_summary(summary: ImportSummary) -> None:
    st.subheader(translate("import.summary_title"))
    st.success(translate("import.success").format(new=summary.new_count))
    if summary.first_transaction_date is not None:
        st.write(f"{translate('import.first_date')}: {summary.first_transaction_date}")
    if summary.last_transaction_date is not None:
        st.write(f"{translate('import.last_date')}: {summary.last_transaction_date}")
    st.write(f"{translate('import.rows_read')}: {summary.rows_read}")
    st.write(f"{translate('import.new')}: {summary.new_count}")
    st.write(f"{translate('import.duplicate')}: {summary.duplicate_count}")
    st.write(f"{translate('import.truncated')}: {summary.truncated_count}")
    st.write(f"{translate('import.classified_rule')}: {summary.classified_by_rule}")
    st.write(f"{translate('import.validated_rule')}: {summary.validated_by_rule}")
    st.write(
        f"{translate('import.classified_history')}: {summary.classified_by_history}"
    )
    st.write(
        f"{translate('import.classified_default')}: {summary.classified_by_default}"
    )
    st.write(f"{translate('import.pending')}: {summary.unclassified}")
    st.write(f"{translate('import.proposed_pairs')}: {summary.proposed_pair_count}")
    if summary.adds_no_movement:
        st.warning(translate("import.no_new"))
    if summary.warnings:
        st.subheader(translate("import.warnings"))
        for warning in summary.warnings:
            st.write(f"- {_warning_text(warning)}")


def _render_new_holder(session: Session) -> None:
    with st.form("new_holder", clear_on_submit=True):
        holder_name = st.text_input(
            translate("account.holder_name"), key="new_holder_name"
        )
        submitted = st.form_submit_button(
            translate("account.add_holder"), key="new_holder_submit"
        )
    if not submitted:
        return
    try:
        person = create_person(session, holder_name)
    except AccountCreationError as exc:
        st.error(error_text(exc))
        return
    flash("success", translate("account.holder_created").format(name=person.name))
    st.rerun()


def _render_new_account(session: Session) -> None:
    persons = list_persons(session)
    with st.form("new_account", clear_on_submit=True):
        name = st.text_input(translate("account.name"), key="new_account_name")
        account_hint = st.text_input(
            translate("account.hint"), max_chars=4, key="new_account_hint"
        )
        currency_code = st.text_input(
            translate("account.currency"),
            value="EUR",
            max_chars=3,
            key="new_account_currency",
        )
        holders = st.multiselect(
            translate("account.holders"),
            persons,
            format_func=lambda person: person.name,
            key="new_account_holders",
        )
        is_cash = st.checkbox(
            translate("account.is_cash"),
            help=translate("account.is_cash_help"),
            key="new_account_is_cash",
        )
        submitted = st.form_submit_button(
            translate("account.create"), key="new_account_submit"
        )
    if not submitted:
        return
    try:
        account = create_account(
            session,
            name=name,
            currency_code=currency_code,
            account_hint=account_hint or None,
            holder_ids=[person.id for person in holders],
            is_cash=is_cash,
        )
    except AccountCreationError as exc:
        st.error(error_text(exc))
        return
    flash("success", translate("account.created").format(name=account.name))
    st.rerun()


def _render_account_setup(session: Session, *, expanded: bool) -> None:
    with st.expander(translate("account.setup_title"), expanded=expanded):
        _render_new_holder(session)
        _render_new_account(session)


def _render_import(session: Session) -> None:
    accounts = list_accounts(session, importable_only=True)
    _render_account_setup(session, expanded=not accounts)
    if not accounts:
        st.info(translate("import.no_accounts"))
        return

    account = st.selectbox(
        translate("import.account"),
        accounts,
        format_func=_account_label,
        key="import_account",
    )
    banks = sorted(_BANK_IMPORTERS)
    bank = st.selectbox(
        translate("import.bank"),
        banks,
        format_func=_bank_label,
        key="import_bank",
    )
    uploaded = st.file_uploader(
        translate("import.upload"),
        type=_ALLOWED_TYPES,
        key="import_file",
    )
    if uploaded is not None and st.button(translate("import.import_button")):
        try:
            result = import_statement(
                session,
                _BANK_IMPORTERS[bank](),
                account,
                uploaded.name,
                uploaded.getvalue(),
            )
        except ClosedMonthImportError as exc:
            st.error(
                translate("import.error.month_closed").format(
                    months=format_months(exc.months)
                )
            )
            return
        except ImporterError as exc:
            st.error(error_text(exc))
            return
        st.session_state["import_summary"] = result.summary

    if "import_summary" in st.session_state:
        _render_summary(st.session_state["import_summary"])


def _render_revert_impact(impact: RevertImpact) -> None:
    st.warning(translate("import.revert_warning"))
    st.write(
        translate("import.revert_impact_movements").format(count=impact.movement_count)
    )
    st.write(
        translate("import.revert_impact_validated").format(count=impact.validated_count)
    )
    st.write(translate("import.revert_impact_paired").format(count=impact.paired_count))
    if impact.paired_count:
        st.write(translate("import.revert_impact_pairs"))
    st.write(translate("import.revert_keeps_rules"))


def _render_revert(session: Session) -> None:
    imports = list_imports(session)
    if not imports:
        return

    st.subheader(translate("import.revert_title"))
    selected = st.selectbox(
        translate("import.revert_select"),
        imports,
        index=None,
        placeholder=translate("import.revert_placeholder"),
        format_func=_import_label,
        key="revert_import_select",
    )
    if selected is None:
        return
    try:
        impact = preview_revert(session, selected.id)
    except ClosedMonthRevertError as exc:
        reason = translate("import.error.revert_month_closed").format(
            month=format_months([exc.month])
        )
        st.error(f"{translate('import.revert_error')} {reason}")
        return
    except ImportNotFoundError:
        reason = translate("import.error.revert_not_found")
        st.error(f"{translate('import.revert_error')} {reason}")
        return
    _render_revert_impact(impact)
    confirmed = st.checkbox(
        translate("import.revert_confirm"), key=f"revert_confirm_{selected.id}"
    )
    if st.button(translate("import.revert_button"), disabled=not confirmed):
        try:
            result = revert_import(session, selected.id)
        except ClosedMonthRevertError as exc:
            reason = translate("import.error.revert_month_closed").format(
                month=format_months([exc.month])
            )
            st.error(f"{translate('import.revert_error')} {reason}")
            return
        except ImportRevertError as exc:
            st.error(f"{translate('import.revert_error')} {exc}")
            return
        st.session_state.pop("import_summary", None)
        flash(
            "success",
            translate("import.revert_success").format(
                movements=result.movement_count,
                validated=result.validated_count,
                paired=result.paired_count,
                released=result.released_partner_count,
            ),
        )
        st.rerun()


def main() -> None:
    """Render the import page."""
    apply_profile_language()
    st.set_page_config(page_title=translate("nav.import"), page_icon="📥")
    st.header(translate("nav.import"))
    st.caption(translate("import.intro"))
    show_flashes()
    with open_session() as session:
        _render_import(session)
        _render_revert(session)


if __name__ == "__main__":
    main()
