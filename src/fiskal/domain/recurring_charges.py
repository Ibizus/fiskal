"""Pure recurring-charge detection.

Given the dated amounts charged by one counterparty, decide whether they form a
recurring charge: a regular interval (monthly, quarterly or annual) with a
stable amount. The module knows nothing about the database; the report builder
in ``fiskal.reports.recurring_charges`` feeds it and stores the user's
decisions. The detector only proposes; it never decides.

Rules, all tunable through the named constants below (a later change can make
them configurable):

* the occurrences are judged from the most recent one backwards, so an old
  gap or an old price does not hide a recurrence that is running today;
* every gap between neighbouring occurrences must fall in one interval band;
* the smallest charge in the run must be within ``AMOUNT_TOLERANCE_PERCENT``
  of the largest, so a price rise of up to that size keeps the series together
  while a bigger jump starts a new series;
* the run needs ``MIN_OCCURRENCES`` for its interval.

The "last increase" is the latest occurrence that cost more than the one
before it.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date
from enum import StrEnum


class Interval(StrEnum):
    """The recurrence intervals the detector recognises."""

    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    ANNUAL = "annual"


AMOUNT_TOLERANCE_PERCENT = 10

# Inclusive bands of days between two neighbouring occurrences.
INTERVAL_DAY_BANDS: dict[Interval, tuple[int, int]] = {
    Interval.MONTHLY: (25, 35),
    Interval.QUARTERLY: (80, 100),
    Interval.ANNUAL: (350, 380),
}

MIN_OCCURRENCES: dict[Interval, int] = {
    Interval.MONTHLY: 3,
    Interval.QUARTERLY: 3,
    Interval.ANNUAL: 2,
}

_MIN_RUN = 2
_NON_WORD_RE = re.compile(r"[\W_]+")


def normalize_counterparty(text: str) -> str:
    """Return the grouping key for a counterparty name.

    The text is case-folded, punctuation becomes a space, words containing a
    digit (store numbers, card or reference fragments) are dropped and
    whitespace is collapsed, so "ACME Cloud #123" and "Acme  Cloud" group
    together. An empty result means the text carries no usable name.
    """
    words = _NON_WORD_RE.sub(" ", text.casefold()).split()
    return " ".join(word for word in words if not any(c.isdigit() for c in word))


@dataclass(frozen=True)
class Occurrence:
    """One charge: its date and its positive amount in minor units."""

    day: date
    amount_minor: int


@dataclass(frozen=True)
class Recurrence:
    """A detected recurrence."""

    interval: Interval
    occurrences: tuple[Occurrence, ...]
    last_increase: Occurrence | None
    previous_amount_minor: int | None

    @property
    def last(self) -> Occurrence:
        """The most recent occurrence."""
        return self.occurrences[-1]


def classify_gap(days: int) -> Interval | None:
    """Return the interval whose band contains ``days``, if any."""
    for interval, (low, high) in INTERVAL_DAY_BANDS.items():
        if low <= days <= high:
            return interval
    return None


def _amount_is_stable(low: int, high: int) -> bool:
    return (high - low) * 100 <= high * AMOUNT_TOLERANCE_PERCENT


def _trailing_run(
    ordered: list[Occurrence],
) -> tuple[Interval, list[Occurrence]] | None:
    """Return the interval and the newest regular, stable run, if any."""
    if len(ordered) < _MIN_RUN:
        return None
    interval = classify_gap((ordered[-1].day - ordered[-2].day).days)
    if interval is None:
        return None
    run = [ordered[-1]]
    low = high = ordered[-1].amount_minor
    for earlier in reversed(ordered[:-1]):
        if classify_gap((run[0].day - earlier.day).days) is not interval:
            break
        new_low = min(low, earlier.amount_minor)
        new_high = max(high, earlier.amount_minor)
        if not _amount_is_stable(new_low, new_high):
            break
        low, high = new_low, new_high
        run.insert(0, earlier)
    return interval, run


def detect_recurrence(occurrences: list[Occurrence]) -> Recurrence | None:
    """Return the recurrence in ``occurrences``, or ``None`` when there is none."""
    ordered = sorted(occurrences, key=lambda item: item.day)
    found = _trailing_run(ordered)
    if found is None:
        return None
    interval, run = found
    if len(run) < MIN_OCCURRENCES[interval]:
        return None
    last_increase: Occurrence | None = None
    previous: int | None = None
    for before, after in zip(run, run[1:], strict=False):
        if after.amount_minor > before.amount_minor:
            last_increase = after
            previous = before.amount_minor
    return Recurrence(interval, tuple(run), last_increase, previous)
