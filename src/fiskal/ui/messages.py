"""Feedback messages that survive the page rerun that follows an action.

Streamlit clears everything a page drew when it reruns, so a success message
shown right before ``st.rerun()`` is gone before anyone can read it. Pages
queue the message with :func:`flash` and call :func:`show_flashes` once at the
top of the next render. Success and info messages appear as toasts, which show
in a corner of the viewport wherever the page is scrolled and vanish on their
own; errors and warnings stay inline because the owner must act on them.
"""

from __future__ import annotations

from typing import Literal

import streamlit as st

from fiskal.domain.errors import KeyedError
from fiskal.i18n import translate

FlashKind = Literal["success", "error", "warning", "info"]
_STATE_KEY = "flash_messages"
_TOAST_ICONS = {"success": ":material/check_circle:", "info": ":material/info:"}
_TOAST_KINDS = frozenset(_TOAST_ICONS)


def error_text(exc: Exception) -> str:
    """Return the owner-facing text of a service error, in the active language."""
    if isinstance(exc, KeyedError) and exc.key is not None:
        return translate(exc.key).format(**exc.params)
    return str(exc)


def flash(kind: FlashKind, text: str) -> None:
    """Queue ``text`` to be shown once on the next render."""
    queued: list[tuple[str, str]] = st.session_state.setdefault(_STATE_KEY, [])
    queued.append((kind, text))


def show_flashes() -> None:
    """Show and clear every queued message."""
    queued: list[tuple[str, str]] = st.session_state.pop(_STATE_KEY, [])
    for kind, text in queued:
        if kind in _TOAST_KINDS:
            st.toast(text, icon=_TOAST_ICONS[kind])
        else:
            getattr(st, kind)(text)
