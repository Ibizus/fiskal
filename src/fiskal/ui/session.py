"""Streamlit bootstrap that provides a cached SQLAlchemy session factory.

Each page opens a session through :func:`open_session`. The factory, the schema
and the neutral seed are created once per process thanks to
``st.cache_resource``. Recurring templates catch up their missing months once
per browser session, the first time any page opens a session.
"""

from __future__ import annotations

import streamlit as st
from sqlalchemy.orm import Session, sessionmaker

from fiskal.classification import seed_neutral_data
from fiskal.db.session import build_session_factory, database_url_from_env
from fiskal.entries import EntriesError, generate_missing_months

_TEMPLATES_GENERATED_KEY = "recurring_templates_generated"


@st.cache_resource
def _session_factory() -> sessionmaker[Session]:
    factory = build_session_factory(database_url_from_env())
    with factory() as session:
        seed_neutral_data(session)
    return factory


def open_session() -> Session:
    """Open a session on the profile database.

    The first call in a browser session also generates missing template months.
    """
    session = _session_factory()()
    if not st.session_state.get(_TEMPLATES_GENERATED_KEY):
        st.session_state[_TEMPLATES_GENERATED_KEY] = True
        try:
            generate_missing_months(session)
        except EntriesError as exc:
            session.rollback()
            st.error(exc.message())
    return session
