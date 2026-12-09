"""Confirm a manual change that touches closed months or may duplicate entries.

A page runs a manual entry or template operation with :func:`attempt`. When
the service refuses it with :class:`~fiskal.entries.ClosedMonthsError` or
:class:`~fiskal.entries.PossibleDuplicatesError`, the operation is remembered
and :func:`render` shows the warnings that apply (the closed months, the
matching movements, or both), one confirmation checkbox and a button that
repeats the operation with everything acknowledged. The services enforce the
acknowledgements; possible duplicates never block saving.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date

import streamlit as st
from sqlalchemy.orm import Session

from fiskal.entries import (
    ClosedMonthsError,
    DuplicateMatch,
    EntriesError,
    PossibleDuplicatesError,
)
from fiskal.i18n import translate
from fiskal.month_close import format_months
from fiskal.ui.labels import format_minor_plain
from fiskal.ui.messages import flash


@dataclass(frozen=True)
class Acknowledgement:
    """What the owner confirmed: closed months and possible duplicates."""

    months: tuple[date, ...] = ()
    duplicates: bool = False


Operation = Callable[[Session, Acknowledgement], str]
"""Run the operation with the given acknowledgements; return the flash."""

_Pending = tuple[Acknowledgement, tuple[DuplicateMatch, ...], Operation]


def _state_key(key: str) -> str:
    return f"closed_months_ack_{key}"


def _remember(key: str, exc: EntriesError, operation: Operation) -> bool:
    """Remember a refusal that needs confirmation; return whether it did."""
    if isinstance(exc, PossibleDuplicatesError):
        pending: _Pending = (
            Acknowledgement(exc.months, duplicates=True),
            exc.duplicates,
            operation,
        )
    elif isinstance(exc, ClosedMonthsError):
        pending = (Acknowledgement(exc.months), (), operation)
    else:
        return False
    st.session_state[_state_key(key)] = pending
    return True


def attempt(session: Session, key: str, operation: Operation) -> None:
    """Run ``operation`` with nothing acknowledged and report the outcome.

    A refusal over closed months or possible duplicates is remembered so
    :func:`render` asks the owner to confirm it.
    """
    try:
        message = operation(session, Acknowledgement())
    except EntriesError as exc:
        session.rollback()
        if _remember(key, exc, operation):
            st.rerun()
        st.error(exc.message())
        return
    flash("success", message)
    st.rerun()


def _describe(match: DuplicateMatch) -> str:
    return (
        f"{match.operation_date.isoformat()} · "
        f"{format_minor_plain(match.amount_minor)} · {match.description}"
    )


def _confirm_label(ack: Acknowledgement, months_label: str) -> str:
    if ack.months and ack.duplicates:
        return translate("duplicates.confirm_with_months").format(months=months_label)
    if ack.months:
        return translate("closed_months.confirm").format(months=months_label)
    return translate("duplicates.confirm")


def render(session: Session, key: str) -> None:
    """Show the pending confirmation for ``key``, if any, and apply it."""
    pending: _Pending | None = st.session_state.get(_state_key(key))
    if pending is None:
        return
    ack, duplicates, operation = pending
    label = format_months(ack.months)
    if ack.months:
        st.warning(translate("closed_months.warning").format(months=label))
    if duplicates:
        st.warning(translate("duplicates.warning"))
        for match in duplicates:
            st.markdown(f"- {_describe(match)}")
    confirmed = st.checkbox(
        _confirm_label(ack, label),
        key=f"{_state_key(key)}_confirm_{label or 'duplicates'}",
    )
    apply_column, cancel_column = st.columns(2)
    if apply_column.button(
        translate("closed_months.apply"),
        disabled=not confirmed,
        key=f"{_state_key(key)}_apply",
    ):
        try:
            message = operation(session, ack)
        except EntriesError as exc:
            session.rollback()
            if _remember(key, exc, operation):
                st.rerun()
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
