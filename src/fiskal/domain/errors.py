"""Framework-free base for service errors that the interface shows to the owner."""

from __future__ import annotations


class KeyedError(Exception):
    """An error with an English message and an optional translation key.

    The message stays in English for logs and tests. When ``key`` is set, the
    interface shows the translated text for that key, filled with ``params``.
    """

    def __init__(self, message: str, key: str | None = None, **params: object) -> None:
        """Store the English message, the translation key and its values."""
        super().__init__(message)
        self.key = key
        self.params = params
