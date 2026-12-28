"""Shared pytest fixtures for the test suite."""

from __future__ import annotations

from functools import partial
from pathlib import Path

import pytest
from sqlalchemy.orm import Session, sessionmaker
from streamlit.testing.v1 import AppTest

from fiskal.db.base import Base
from fiskal.db.engine import make_engine
from fiskal.ui.session import _session_factory

# Streamlit's 3 s default is too tight for the first page run on a slow CI
# runner, which also imports the UI's dependencies under coverage.
APP_TEST_TIMEOUT_SECONDS = 30


@pytest.fixture(autouse=True)
def _app_test_timeout(monkeypatch: pytest.MonkeyPatch) -> None:
    """Give every AppTest script run a timeout that only catches real hangs."""
    for name in ("from_file", "from_function"):
        factory = partial(
            getattr(AppTest, name), default_timeout=APP_TEST_TIMEOUT_SECONDS
        )
        monkeypatch.setattr(AppTest, name, staticmethod(factory))


@pytest.fixture
def session() -> Session:
    """Return a session on an empty in-memory database with FKs enabled."""
    engine = make_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    s = sessionmaker(bind=engine)()
    yield s
    s.close()


@pytest.fixture
def isolated_profile(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Point the cached session factory at a fresh temporary database."""
    monkeypatch.setenv("FISKAL_DB_URL", f"sqlite:///{tmp_path / 'profile.db'}")
    _session_factory.clear()
    yield tmp_path
    _session_factory.clear()
