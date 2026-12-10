"""Flash messages: confirmations are toasts, problems stay inline."""

from __future__ import annotations

from streamlit.testing.v1 import AppTest


def _app() -> None:
    import streamlit as st  # noqa: PLC0415

    from fiskal.ui.messages import flash, show_flashes  # noqa: PLC0415

    if "queued" not in st.session_state:
        st.session_state["queued"] = True
        flash("success", "saved")
        flash("info", "heads up")
        flash("warning", "check this")
        flash("error", "failed")
    show_flashes()


def test_success_and_info_are_toasts_and_problems_stay_inline() -> None:
    """Several queued messages all show; only errors and warnings are inline."""
    app = AppTest.from_function(_app).run()

    assert [t.value for t in app.toast] == ["saved", "heads up"]
    assert [w.value for w in app.warning] == ["check this"]
    assert [e.value for e in app.error] == ["failed"]
    assert not app.success
    assert not app.info


def test_messages_are_shown_once() -> None:
    """A rerun does not repeat the toasts."""
    app = AppTest.from_function(_app).run()
    app.run()

    assert not app.toast
