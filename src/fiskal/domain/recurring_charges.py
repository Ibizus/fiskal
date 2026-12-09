"""Pure recurring-charge detection.

Given the dated amounts charged by one counterparty, decide whether they form a
recurring charge: a regular interval (monthly, quarterly or annual) with a
stable amount. The module knows nothing about the database; the report builder
in ``fiskal.reports.recurring_charges`` feeds it and stores the user's
decisions. The detector only proposes; it never decides.

Rules, all tunable through the named constants below (a later change can make
them configurable):

* the interval is the band holding the most gaps between neighbouring
  charges (the newest wins a tie), so an off-cycle or duplicate charge does
  not hide a recurrence;
* the run is built from the most recent charge backwards, each step taking
  the charge whose gap is in the interval band and closest to the median
  in-band gap, so stray charges are skipped and an old gap does not hide a
  recurrence that is running today;
* a stable stretch is a set of neighbouring charges whose smallest amount is
  within ``AMOUNT_TOLERANCE_PERCENT`` of the largest;
* the newest stable stretch needs ``MIN_OCCURRENCES`` for the interval, or,
  while a price change beyond the tolerance settles, the stretch just before
  it does.

The "last increase" is the latest occurrence in the run that cost more than
the one before it.
"""

from __future__ import annotations

import re
import statistics
from collections import Counter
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


def _regular_run(ordered: list[Occurrence]) -> tuple[Interval, list[Occurrence]] | None:
    """Return the interval and the newest regular run, if any."""
    if len(ordered) < _MIN_RUN:
        return None
    gaps = [
        (after.day - before.day).days
        for before, after in zip(ordered, ordered[1:], strict=False)
    ]
    bands = Counter(
        interval
        for gap in reversed(gaps)
        if (interval := classify_gap(gap)) is not None
    )
    if not bands:
        return None
    interval = bands.most_common(1)[0][0]
    low, high = INTERVAL_DAY_BANDS[interval]
    typical = statistics.median_low(g for g in gaps if low <= g <= high)
    run = [ordered[-1]]
    remaining = ordered[:-1]
    while True:
        in_band = [
            (abs(gap - typical), index)
            for index, earlier in enumerate(remaining)
            if low <= (gap := (run[0].day - earlier.day).days) <= high
        ]
        if not in_band:
            return interval, run
        _, chosen = min(in_band)
        run.insert(0, remaining[chosen])
        remaining = remaining[:chosen]


def _stable_tail(run: list[Occurrence]) -> int:
    """Return how many of the newest charges form a stable stretch."""
    low = high = run[-1].amount_minor
    count = 1
    for earlier in reversed(run[:-1]):
        low, high = min(low, earlier.amount_minor), max(high, earlier.amount_minor)
        if not _amount_is_stable(low, high):
            break
        count += 1
    return count


def detect_recurrence(occurrences: list[Occurrence]) -> Recurrence | None:
    """Return the recurrence in ``occurrences``, or ``None`` when there is none."""
    ordered = sorted(occurrences, key=lambda item: item.day)
    found = _regular_run(ordered)
    if found is None:
        return None
    interval, run = found
    needed = MIN_OCCURRENCES[interval]
    newest = _stable_tail(run)
    if newest < needed and (newest == len(run) or _stable_tail(run[:-newest]) < needed):
        return None
    last_increase: Occurrence | None = None
    previous: int | None = None
    for before, after in zip(run, run[1:], strict=False):
        if after.amount_minor > before.amount_minor:
            last_increase = after
            previous = before.amount_minor
    return Recurrence(interval, tuple(run), last_increase, previous)
