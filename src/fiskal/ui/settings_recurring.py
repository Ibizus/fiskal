"""Settings section: thresholds of the recurring-charge detector."""

from __future__ import annotations

import streamlit as st
from sqlalchemy.orm import Session

from fiskal.domain.recurring_charges import (
    MIN_OCCURRENCES_RANGE,
    TOLERANCE_RANGE,
    DetectionSettings,
    DetectionSettingsError,
)
from fiskal.i18n import translate
from fiskal.reports.recurring_charges import (
    load_detection_settings,
    save_detection_settings,
)
from fiskal.ui.messages import flash


def render_recurring(session: Session) -> None:
    """Render the Recurring charges section: the detector thresholds."""
    st.caption(translate("settings.recurring_intro"))
    current = load_detection_settings(session)
    with st.form("settings_recurring_form"):
        tolerance = st.number_input(
            translate("settings.recurring_tolerance"),
            min_value=TOLERANCE_RANGE[0],
            max_value=TOLERANCE_RANGE[1],
            value=current.amount_tolerance_percent,
            step=1,
            help=translate("settings.recurring_tolerance_help"),
        )
        minimum = st.number_input(
            translate("settings.recurring_min_occurrences"),
            min_value=MIN_OCCURRENCES_RANGE[0],
            max_value=MIN_OCCURRENCES_RANGE[1],
            value=current.min_occurrences,
            step=1,
        )
        minimum_annual = st.number_input(
            translate("settings.recurring_min_occurrences_annual"),
            min_value=MIN_OCCURRENCES_RANGE[0],
            max_value=MIN_OCCURRENCES_RANGE[1],
            value=current.min_occurrences_annual,
            step=1,
        )
        saved = st.form_submit_button(translate("settings.recurring_save"))
    if saved:
        try:
            save_detection_settings(
                session,
                DetectionSettings(int(tolerance), int(minimum), int(minimum_annual)),
            )
        except DetectionSettingsError:
            st.error(translate("settings.recurring_invalid"))
            return
        flash("success", translate("settings.recurring_saved"))
        st.rerun()
