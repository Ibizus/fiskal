"""Collapsed create forms for the Settings sections.

A create form stays hidden behind a ``+`` button. Pressing it opens the form;
a successful create calls :func:`close`, so the form is collapsed again.
"""

from __future__ import annotations

from collections.abc import Callable

import streamlit as st


def _state_key(key: str) -> str:
    return f"{key}_open"


def close(key: str) -> None:
    """Collapse the create form ``key`` (call after a successful create)."""
    st.session_state[_state_key(key)] = False


def render(key: str, label: str, body: Callable[[], None]) -> None:
    """Show a ``+`` button labelled ``label``; run ``body`` while it is open."""
    state_key = _state_key(key)
    is_open = bool(st.session_state.get(state_key, False))
    if st.button(
        f"{'−' if is_open else '+'} {label}",
        key=f"{key}_toggle",
    ):
        st.session_state[state_key] = not is_open
        st.rerun()
    if is_open:
        body()
