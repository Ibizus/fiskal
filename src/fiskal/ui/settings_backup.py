"""Settings section: download a consistent copy of the profile database.

The browser's own save dialog lets the owner choose where the file goes.
"""

from __future__ import annotations

from datetime import datetime

import streamlit as st
from sqlalchemy.orm import Session

from fiskal.backup import backup_filename, create_backup, profile_name
from fiskal.i18n import translate


def render_backup(session: Session) -> None:
    """Render the Backup section with its download button."""
    st.caption(translate("settings.backup_intro"))
    # The copy is built on each render so it always reflects the current data.
    data = create_backup(session)
    st.download_button(
        translate("settings.backup_download"),
        data=data,
        file_name=backup_filename(profile_name(session), datetime.now()),
        mime="application/vnd.sqlite3",
        key="settings_backup_download",
    )
