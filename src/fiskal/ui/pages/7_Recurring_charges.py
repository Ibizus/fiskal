"""Recurring charges page: proposals to confirm or dismiss, and confirmed charges.

The detector only proposes. Each decision is stored by entry (the
counterparty plus its long numbers, such as a loan number; see ``entry_key``)
and currency, so it survives re-imports and is allowed on closed months. All
logic lives in ``fiskal.reports.recurring_charges``; this page only renders it.
"""

from __future__ import annotations

import streamlit as st
from sqlalchemy.orm import Session

from fiskal.i18n import translate
from fiskal.reports.double_charges import (
    DoubleChargeAlert,
    clear_double_charge_dismissal,
    detect_double_charges,
    dismiss_double_charge,
)
from fiskal.reports.recurring_charges import (
    Decision,
    RecurringCharge,
    acknowledge_increase,
    clear_decision,
    detect_recurring_charges,
    record_decision,
)
from fiskal.ui.labels import format_minor
from fiskal.ui.language import apply_profile_language
from fiskal.ui.messages import show_flashes
from fiskal.ui.session import open_session


def _last_increase(charge: RecurringCharge) -> str:
    if charge.last_increase_date is None or charge.last_increase_amount_minor is None:
        return translate("recurring.no_increase")
    return translate("recurring.increase_detail").format(
        date=f"{charge.last_increase_date:%Y-%m-%d}",
        previous=format_minor(charge.previous_amount_minor or 0, charge.currency_code),
        amount=format_minor(charge.last_increase_amount_minor, charge.currency_code),
    )


def _charge_dates(charge: RecurringCharge) -> str:
    """List every charge date, with each amount only when the amounts differ."""
    if len({o.amount_minor for o in charge.occurrences}) == 1:
        return ", ".join(f"{o.day:%Y-%m-%d}" for o in charge.occurrences)
    return "\n".join(
        f"- {o.day:%Y-%m-%d}: {format_minor(o.amount_minor, charge.currency_code)}"
        for o in charge.occurrences
    )


def _row(charge: RecurringCharge) -> dict[str, str]:
    return {
        translate("recurring.col_counterparty"): charge.name,
        translate("recurring.col_interval"): translate(
            f"recurring.interval.{charge.interval.value}"
        ),
        translate("recurring.col_occurrences"): str(len(charge.occurrences)),
        translate("recurring.col_last_date"): f"{charge.last_date:%Y-%m-%d}",
        translate("recurring.col_amount"): format_minor(
            charge.last_amount_minor, charge.currency_code
        ),
        translate("recurring.col_last_increase"): _last_increase(charge),
    }


def _key(charge: RecurringCharge, action: str) -> str:
    return (
        f"recurring_{action}_{charge.currency_code}_{charge.entry_key}"
        f"_{charge.last_amount_minor}"
    )


def _render_group(
    session: Session,
    charges: list[RecurringCharge],
    *,
    actions: tuple[tuple[str, Decision | None], ...],
    show_dates: bool = False,
) -> None:
    # st.table wraps long names instead of truncating them, so charges that
    # differ only by trailing digits stay distinguishable.
    st.table([_row(c) for c in charges])
    for charge in charges:
        amount = format_minor(charge.last_amount_minor, charge.currency_code)
        label = f"{charge.name} ({amount})"
        columns = st.columns([3, *([1] * len(actions))])
        columns[0].write(label)
        for column, (text_key, decision) in zip(columns[1:], actions, strict=False):
            if column.button(translate(text_key), key=_key(charge, text_key)):
                if decision is None:
                    clear_decision(
                        session,
                        entry_key=charge.entry_key,
                        currency_code=charge.currency_code,
                    )
                else:
                    record_decision(
                        session,
                        entry_key=charge.entry_key,
                        currency_code=charge.currency_code,
                        decision=decision,
                    )
                st.rerun()
        if show_dates:
            with st.expander(translate("recurring.charge_dates")):
                st.markdown(_charge_dates(charge))


def _render_notices(
    session: Session, proposals: list[RecurringCharge], confirmed: list[RecurringCharge]
) -> None:
    """Show the notices: new proposals and unacknowledged increases."""
    increases = [c for c in confirmed if c.increase_notice]
    if proposals:
        st.warning(
            translate("recurring.notice_new").format(count=len(proposals)), icon="🔁"
        )
    for charge in increases:
        columns = st.columns([4, 1])
        columns[0].warning(
            translate("recurring.notice_increase").format(
                name=charge.name,
                currency=charge.currency_code,
                previous=format_minor(
                    charge.previous_amount_minor or 0, charge.currency_code
                ),
                amount=format_minor(
                    charge.last_increase_amount_minor or 0, charge.currency_code
                ),
            ),
            icon="📈",
        )
        if columns[1].button(
            translate("recurring.acknowledge"), key=_key(charge, "ack")
        ):
            acknowledge_increase(session, charge)
            st.rerun()


def _double_rows(alert: DoubleChargeAlert) -> list[dict[str, str]]:
    return [
        {
            translate("recurring.double.col_date"): f"{m.operation_date:%Y-%m-%d}",
            translate("recurring.double.col_description"): m.description,
            translate("recurring.double.col_amount"): format_minor(
                m.amount_minor, alert.currency_code
            ),
            translate("recurring.double.col_account"): alert.account_name,
        }
        for m in alert.movements
    ]


def _render_double_charges(
    session: Session, alerts: list[DoubleChargeAlert], *, dismiss: bool
) -> None:
    action = "recurring.double.dismiss" if dismiss else "recurring.double.reconsider"
    for alert in alerts:
        columns = st.columns([3, 1])
        with columns[0]:
            st.dataframe(_double_rows(alert), hide_index=True, use_container_width=True)
        key = (
            f"double_{dismiss}_{alert.account_id}_{alert.description_key}"
            f"_{alert.first_date}_{alert.amount_minor}"
        )
        if columns[1].button(translate(action), key=key):
            if dismiss:
                dismiss_double_charge(session, alert)
            else:
                clear_double_charge_dismissal(session, alert)
            st.rerun()


def _double_charges_section(session: Session) -> None:
    st.subheader(translate("recurring.double.title"))
    st.caption(translate("recurring.double.intro"))
    alerts = detect_double_charges(session)
    open_alerts = [a for a in alerts if not a.dismissed]
    if open_alerts:
        _render_double_charges(session, open_alerts, dismiss=True)
    else:
        st.info(translate("recurring.double.none"))
    dismissed = [a for a in alerts if a.dismissed]
    if dismissed:
        with st.expander(translate("recurring.double.dismissed")):
            _render_double_charges(session, dismissed, dismiss=False)


def main() -> None:
    """Render the Recurring charges page."""
    apply_profile_language()
    st.set_page_config(page_title=translate("nav.recurring_charges"), page_icon="🔁")
    st.header(translate("nav.recurring_charges"))
    st.caption(translate("recurring.intro"))
    st.caption(translate("recurring.decision_help"))
    show_flashes()
    with open_session() as session:
        charges = detect_recurring_charges(session)
        proposals = [c for c in charges if c.decision is None]
        confirmed = [c for c in charges if c.decision is Decision.CONFIRMED]
        dismissed = [c for c in charges if c.decision is Decision.DISMISSED]
        _render_notices(session, proposals, confirmed)
        st.subheader(translate("recurring.proposals"))
        if proposals:
            _render_group(
                session,
                proposals,
                actions=(
                    ("recurring.confirm", Decision.CONFIRMED),
                    ("recurring.dismiss", Decision.DISMISSED),
                ),
                show_dates=True,
            )
        else:
            st.info(translate("recurring.no_proposals"))
        st.subheader(translate("recurring.confirmed"))
        if confirmed:
            _render_group(session, confirmed, actions=(("recurring.unconfirm", None),))
        else:
            st.info(translate("recurring.no_confirmed"))
        if dismissed:
            with st.expander(translate("recurring.dismissed")):
                _render_group(
                    session, dismissed, actions=(("recurring.reconsider", None),)
                )
        _double_charges_section(session)


if __name__ == "__main__":
    main()
