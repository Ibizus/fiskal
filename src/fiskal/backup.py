"""Manual backup of the profile database.

The copy is built with SQLite's online backup API into a temporary file, so it
is consistent even while the application has the database open; the live file
is never copied byte by byte. The temporary file is removed afterwards and the
bytes are returned for the browser to download.
"""

from __future__ import annotations

import sqlite3
import tempfile
from datetime import datetime
from pathlib import Path

from sqlalchemy.orm import Session

DEFAULT_PROFILE_NAME = "profile"


class BackupError(Exception):
    """Raised when a backup cannot be produced."""


def profile_name(session: Session) -> str:
    """Return the profile name: the directory that holds the database file."""
    database = session.get_bind().engine.url.database  # type: ignore[union-attr]
    if not database or database == ":memory:":
        return DEFAULT_PROFILE_NAME
    return Path(database).resolve().parent.name or DEFAULT_PROFILE_NAME


def backup_filename(profile: str, now: datetime) -> str:
    """Return the download name: profile, date and time of the backup."""
    safe = "".join(c if c.isalnum() or c in "-_" else "_" for c in profile)
    return f"fiskal-{safe or DEFAULT_PROFILE_NAME}-{now:%Y%m%d-%H%M%S}.db"


def create_backup(session: Session) -> bytes:
    """Return a consistent copy of the profile database as bytes."""
    session.commit()  # end any open read transaction on this connection
    raw = session.connection().connection.dbapi_connection
    if not isinstance(raw, sqlite3.Connection):
        raise BackupError("backup is only supported for SQLite databases")
    with tempfile.TemporaryDirectory(prefix="fiskal-backup-") as tmp:
        target = Path(tmp) / "backup.db"
        dest = sqlite3.connect(target)
        try:
            raw.backup(dest)
        finally:
            dest.close()
        return target.read_bytes()
