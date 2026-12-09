"""Manual backup: consistent copy through SQLite's online backup API."""

from __future__ import annotations

import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from streamlit.testing.v1 import AppTest

from fiskal.backup import backup_filename, create_backup, profile_name
from fiskal.classification import create_cost_center
from fiskal.db.base import Base

SETTINGS_PAGE = (
    Path(__file__).resolve().parents[1] / "src/fiskal/ui/pages/4_Settings.py"
)


def _file_session(path: Path) -> Session:
    engine = create_engine(f"sqlite:///{path}")
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine)()


def test_backup_is_a_consistent_copy(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The backup opens as SQLite, holds the data and leaves no temp file."""
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    profile = tmp_path / "home"
    profile.mkdir()
    session = _file_session(profile / "fiskal.db")
    create_cost_center(session, "Flat A")

    data = create_backup(session)

    copy = tmp_path / "copy.db"
    copy.write_bytes(data)
    with sqlite3.connect(copy) as conn:
        assert conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
        names = [r[0] for r in conn.execute("SELECT custom_name FROM cost_centers")]
    assert "Flat A" in names
    assert list(scratch.glob("fiskal-backup-*")) == []


def test_backup_name_uses_profile_and_timestamp(tmp_path: Path) -> None:
    """The file name carries the profile name and the date and time."""
    profile = tmp_path / "home"
    profile.mkdir()
    session = _file_session(profile / "fiskal.db")

    assert profile_name(session) == "home"
    name = backup_filename("home", datetime(2026, 12, 10, 9, 5, 7))
    assert name == "fiskal-home-20261210-090507.db"


def test_settings_backup_section_offers_download(isolated_profile: Path) -> None:
    """The Backup section renders without errors."""
    app = AppTest.from_file(str(SETTINGS_PAGE)).run()
    app.radio(key="settings_section").set_value("backup").run()

    assert not app.exception, f"App raised an exception: {app.exception}"
    assert app.radio(key="settings_section").value == "backup"
