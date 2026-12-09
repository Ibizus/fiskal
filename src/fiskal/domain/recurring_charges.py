"""Pure recurring-charge detection.

Given the dated amounts charged by one counterparty, decide whether they form a
recurring charge: a regular interval (monthly, quarterly or annual) with a
stable amount. The module knows nothing about the database; the report builder
in ``fiskal.reports.recurring_charges`` feeds it and stores the user's
decisions. The detector only proposes; it never decides.

Rules, all tunable through the named constants below (a later change can make
them configurable):

* a stable stretch chains charges one interval apart (each step takes the
  charge whose gap is in the interval band and closest to its middle) whose
  smallest amount is within ``AMOUNT_TOLERANCE_PERCENT`` of the largest, so a
  stray charge at another amount or off the cycle is skipped;
* the recurrence is the newest stable stretch that reaches
  ``MIN_OCCURRENCES`` for its interval, searched from the most recent charge
  backwards and trying the intervals from the shortest, so old history at
  another interval does not hide a recurrence that is running today;
* a price change beyond the tolerance is followed through the stretches one
  interval before and after it, so the charge stays listed while the new
  amount repeats and the change shows as the last increase.

The "last increase" is the latest occurrence in the run that cost more than
the one before it.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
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


def _amount_is_stable(low: int, high: int) -> bool:
    return (high - low) * 100 <= high * AMOUNT_TOLERANCE_PERCENT


def _step(
    ordered: list[Occurrence],
    days: list[int],
    head: int,
    interval: Interval,
    bounds: tuple[int, int] | None,
    *,
    forward: bool,
) -> int | None:
    """Return the charge one interval from ``head`` that keeps ``bounds`` stable."""
    low, high = INTERVAL_DAY_BANDS[interval]
    middle = (low + high) / 2
    if forward:
        window = range(
            bisect_left(days, days[head] + low), bisect_right(days, days[head] + high)
        )
    else:
        window = range(
            bisect_left(days, days[head] - high), bisect_right(days, days[head] - low)
        )
    candidates = [
        index
        for index in window
        if bounds is None
        or _amount_is_stable(
            min(bounds[0], ordered[index].amount_minor),
            max(bounds[1], ordered[index].amount_minor),
        )
    ]
    return min(
        candidates,
        key=lambda index: abs(abs(days[index] - days[head]) - middle),
        default=None,
    )


def _stretch(
    ordered: list[Occurrence],
    days: list[int],
    start: int,
    interval: Interval,
    *,
    forward: bool,
) -> list[int]:
    """Return the stable stretch from ``start`` one way, oldest first."""
    stretch = [start]
    low = high = ordered[start].amount_minor
    while (
        step := _step(
            ordered, days, stretch[-1], interval, (low, high), forward=forward
        )
    ) is not None:
        stretch.append(step)
        low = min(low, ordered[step].amount_minor)
        high = max(high, ordered[step].amount_minor)
    return stretch if forward else stretch[::-1]


def _neighbour(
    ordered: list[Occurrence],
    days: list[int],
    edge: int,
    interval: Interval,
    *,
    forward: bool,
) -> list[int]:
    """Return the stable stretch one interval beyond ``edge``, at any amount."""
    start = _step(ordered, days, edge, interval, None, forward=forward)
    if start is None:
        return []
    return _stretch(ordered, days, start, interval, forward=forward)


def _find_run(ordered: list[Occurrence]) -> tuple[Interval, list[int]] | None:
    days = [item.day.toordinal() for item in ordered]
    for anchor in reversed(range(len(ordered))):
        for interval in Interval:
            base = _stretch(ordered, days, anchor, interval, forward=False)
            if len(base) >= MIN_OCCURRENCES[interval]:
                older = _neighbour(ordered, days, base[0], interval, forward=False)
                newer = _neighbour(ordered, days, base[-1], interval, forward=True)
                return interval, older + base + newer
    return None


def detect_recurrence(occurrences: list[Occurrence]) -> Recurrence | None:
    """Return the recurrence in ``occurrences``, or ``None`` when there is none."""
    ordered = sorted(occurrences, key=lambda item: item.day)
    found = _find_run(ordered)
    if found is None:
        return None
    interval, indexes = found
    run = [ordered[index] for index in indexes]
    last_increase: Occurrence | None = None
    previous: int | None = None
    for before, after in zip(run, run[1:], strict=False):
        if after.amount_minor > before.amount_minor:
            last_increase = after
            previous = before.amount_minor
    return Recurrence(interval, tuple(run), last_increase, previous)
