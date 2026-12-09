"""Shared error type for manual entries and recurring templates.

Errors are translated at the UI boundary, like the catalog errors in the
classification package, so the same failure message works in every language.
"""

from __future__ import annotations

from datetime import date

from fiskal.i18n import translate
from fiskal.month_close import format_months


class EntriesError(Exception):
    """Raised when a manual entry or recurring template operation is not allowed.

    Carries a translation key and its format parameters so the interface shows
    the reason in the owner's language.
    """

    def __init__(self, key: str, **params: object) -> None:
        """Store the translation key and the values its text refers to."""
        super().__init__(key)
        self.key = key
        self.params = params

    def message(self, locale: str | None = None) -> str:
        """Return the translated reason, in the active locale by default."""
        return translate(self.key, locale).format(**self.params)


class ClosedMonthsError(EntriesError):
    """Raised when a change touches closed months the caller did not acknowledge.

    ``months`` lists every closed month the change affects, oldest first, so
    the interface can show them and retry with all of them acknowledged.
    """

    def __init__(self, months: tuple[date, ...]) -> None:
        """Store the affected closed months."""
        super().__init__("entries.error.month_closed", months=format_months(months))
        self.months = months
