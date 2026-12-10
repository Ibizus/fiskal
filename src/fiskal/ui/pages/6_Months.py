"""Month close page: close a reviewed month, reopen it and read the history.

The history lists closings, reopenings and the acknowledged manual changes made
to closed months from the Transactions and Settings pages.

All rules live in ``fiskal.month_close``; this page only renders the months and
calls the service, which also enforces the closed state on every other page.
"""

from __future__ import annotations

import streamlit as st
from sqlalchemy.orm import Session

from fiskal.db.models import MonthCloseEvent
from fiskal.i18n import translate
from fiskal.month_close import (
    ACTION_CLOSED,
    ACTION_MANUAL,
    MonthCloseError,
    MonthStatus,
    close_month,
    list_events,
    list_month_statuses,
    reopen_month,
)
from fiskal.ui.language import apply_profile_language
from fiskal.ui.messages import flash, show_flashes
from fiskal.ui.session import open_session


def _status_label(status: MonthStatus) -> str:
    return translate(
        "months.status_closed" if status.is_closed else "months.status_open"
    )


def _render_overview(statuses: list[MonthStatus]) -> None:
    st.subheader(translate("months.overview"))
    st.dataframe(
        [
            {
                translate("months.col_month"): f"{status.month:%Y-%m}",
                translate("months.col_movements"): status.transaction_count,
                translate("months.col_pending"): status.pending_count,
                translate("months.col_status"): _status_label(status),
            }
            for status in statuses
        ],
        hide_index=True,
        use_container_width=True,
    )


def _render_actions(session: Session, statuses: list[MonthStatus]) -> None:
    open_months = [status for status in statuses if not status.is_closed]
    # Statuses are newest first; start on the oldest month still to be closed.
    default = statuses.index(open_months[-1]) if open_months else 0
    chosen = st.selectbox(
        translate("months.select"),
        statuses,
        index=default,
        format_func=lambda status: f"{status.month:%Y-%m} · {_status_label(status)}",
        key="months_selected",
    )
    if chosen is None:
        return
    label = f"{chosen.month:%Y-%m}"
    if chosen.is_closed:
        st.info(translate("months.closed_info"))
        st.caption(translate("months.reopen_help"))
        if st.button(translate("months.reopen"), key="months_reopen"):
            try:
                reopen_month(session, chosen.month)
            except MonthCloseError as exc:
                session.rollback()
                st.error(translate(exc.key))
                return
            flash("success", translate("months.reopened_done").format(month=label))
            st.rerun()
        return
    if chosen.pending_count:
        st.warning(
            translate("months.pending_blocks").format(count=chosen.pending_count)
        )
    if st.button(
        translate("months.close"),
        key="months_close",
        disabled=chosen.pending_count > 0,
    ):
        try:
            close_month(session, chosen.month)
        except MonthCloseError as exc:
            session.rollback()
            st.error(translate(exc.key))
            return
        flash("success", translate("months.closed_done").format(month=label))
        st.rerun()


def _event_label(event: MonthCloseEvent) -> str:
    if event.action == ACTION_CLOSED:
        return translate("months.event_closed")
    if event.action == ACTION_MANUAL:
        return translate("months.event_manual")
    return translate("months.event_reopened")


def _render_history(session: Session) -> None:
    st.subheader(translate("months.history"))
    events = list_events(session)
    if not events:
        st.caption(translate("months.history_empty"))
        return
    st.dataframe(
        [
            {
                translate("months.col_when"): f"{event.occurred_at:%Y-%m-%d %H:%M}",
                translate("months.col_month"): event.months or f"{event.month:%Y-%m}",
                translate("months.col_event"): _event_label(event),
            }
            for event in events
        ],
        hide_index=True,
        use_container_width=True,
    )


def main() -> None:
    """Render the month close page."""
    apply_profile_language()
    st.set_page_config(page_title=translate("nav.months"), page_icon="🔒")
    st.header(translate("nav.months"))
    st.caption(translate("months.intro"))
    show_flashes()
    with open_session() as session:
        statuses = list_month_statuses(session)
        if not statuses:
            st.info(translate("months.empty"))
        else:
            _render_overview(statuses)
            _render_actions(session, statuses)
        _render_history(session)


if __name__ == "__main__":
    main()
