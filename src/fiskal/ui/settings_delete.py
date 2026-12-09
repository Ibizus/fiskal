"""Shared delete control for Settings items: confirmation first, then delete."""

from __future__ import annotations

from collections.abc import Callable

import streamlit as st

from fiskal.i18n import translate
from fiskal.ui.messages import flash


def render_delete(
    key: str,
    delete: Callable[[], None],
    *,
    blocked_reason: str | None = None,
    success_message: str | None = None,
) -> bool:
    """Draw a confirmed delete button, or ``blocked_reason`` when not allowed.

    Returns ``True`` after a successful delete (the caller reruns the page).
    ``delete`` may raise; the caller handles its own domain errors.
    """
    if blocked_reason:
        st.caption(blocked_reason)
        return False
    confirmed = st.checkbox(translate("settings.delete_confirm"), key=f"{key}_confirm")
    if not st.button(translate("settings.delete"), key=f"{key}_delete"):
        return False
    if not confirmed:
        st.warning(translate("settings.delete_not_confirmed"))
        return False
    delete()
    flash("success", success_message or translate("settings.deleted"))
    return True
