"""Confirm a manual change that touches closed months.

A page runs a manual entry or template operation with :func:`attempt`. When
the service refuses it with :class:`~fiskal.entries.ClosedMonthsError`, the
operation is remembered and :func:`render` shows a warning listing the closed
months, a confirmation checkbox and a button that repeats the operation with
those months acknowledged. The service enforces the acknowledgement and logs
the change.
"""

from __future__ import annotations

from collections.abc import Callable
from datetime import date

import streamlit as st
from sqlalchemy.orm import Session

from fiskal.entries import ClosedMonthsError, EntriesError
from fiskal.i18n import translate
from fiskal.month_close import format_months
from fiskal.ui.messages import flash

Operation = Callable[[Session, tuple[date, ...]], str]
"""Run the operation with the given months acknowledged; return the flash."""


def _state_key(key: str) -> str:
    return f"closed_months_ack_{key}"


def attempt(session: Session, key: str, operation: Operation) -> None:
    """Run ``operation`` with nothing acknowledged and report the outcome.

    A refusal over closed months is remembered so :func:`render` asks the
    owner to confirm it.
    """
    try:
        message = operation(session, ())
    except ClosedMonthsError as exc:
        session.rollback()
        st.session_state[_state_key(key)] = (exc.months, operation)
        st.rerun()
    except EntriesError as exc:
        session.rollback()
        st.error(exc.message())
        return
    flash("success", message)
    st.rerun()


def render(session: Session, key: str) -> None:
    """Show the pending confirmation for ``key``, if any, and apply it."""
    pending = st.session_state.get(_state_key(key))
    if pending is None:
        return
    months, operation = pending
    label = format_months(months)
    st.warning(translate("closed_months.warning").format(months=label))
    confirmed = st.checkbox(
        translate("closed_months.confirm").format(months=label),
        key=f"{_state_key(key)}_confirm_{label}",
    )
    apply_column, cancel_column = st.columns(2)
    if apply_column.button(
        translate("closed_months.apply"),
        disabled=not confirmed,
        key=f"{_state_key(key)}_apply",
    ):
        try:
            message = operation(session, months)
        except ClosedMonthsError as exc:
            session.rollback()
            st.session_state[_state_key(key)] = (exc.months, operation)
            st.rerun()
        except EntriesError as exc:
            session.rollback()
            st.error(exc.message())
            return
        del st.session_state[_state_key(key)]
        flash("success", message)
        st.rerun()
    if cancel_column.button(
        translate("closed_months.cancel"), key=f"{_state_key(key)}_cancel"
    ):
        del st.session_state[_state_key(key)]
        st.rerun()
