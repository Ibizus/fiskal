"""Pure recurring-charge detection.

Given the dated amounts charged by one counterparty, find the recurring charges
among them: each one has a regular interval (monthly, quarterly or annual) with a
stable amount. The module knows nothing about the database; the report builder
in ``fiskal.reports.recurring_charges`` feeds it and stores the user's
decisions. The detector only proposes; it never decides.

Rules, all tunable through the named constants below (a later change can make
them configurable):

* the charges are clustered by amount: sorted by amount, a charge joins the
  current cluster while it is within ``AMOUNT_TOLERANCE_PERCENT`` of the
  cluster's smallest amount, otherwise it starts a new cluster; a stray
  purchase at another amount therefore forms its own cluster and never hides
  or replaces a recurring one;
* a cluster is a recurrence when the median gap (the lower median) between
  its charges falls in an interval band and it has ``MIN_OCCURRENCES`` for
  that interval; one counterparty can hold several recurrences;
* the "last increase" of a recurrence is its first charge, when an older
  recurrence at the same interval ended before it started and cost less.
"""

from __future__ import annotations

import re
import statistics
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


def _amount_clusters(occurrences: list[Occurrence]) -> list[list[Occurrence]]:
    clusters: list[list[Occurrence]] = []
    for item in sorted(occurrences, key=lambda o: (o.amount_minor, o.day)):
        if clusters and _amount_is_stable(
            clusters[-1][0].amount_minor, item.amount_minor
        ):
            clusters[-1].append(item)
        else:
            clusters.append([item])
    return [sorted(cluster, key=lambda o: o.day) for cluster in clusters]


def _interval(cluster: list[Occurrence]) -> Interval | None:
    if len(cluster) < min(MIN_OCCURRENCES.values()):
        return None
    gaps = [
        (after.day - before.day).days
        for before, after in zip(cluster, cluster[1:], strict=False)
    ]
    typical = statistics.median_low(gaps)
    for interval, (low, high) in INTERVAL_DAY_BANDS.items():
        if low <= typical <= high and len(cluster) >= MIN_OCCURRENCES[interval]:
            return interval
    return None


def detect_recurrences(occurrences: list[Occurrence]) -> list[Recurrence]:
    """Return every recurrence in ``occurrences``, oldest first charge first."""
    found = [
        (interval, cluster)
        for cluster in _amount_clusters(occurrences)
        if (interval := _interval(cluster)) is not None
    ]
    found.sort(key=lambda item: item[1][0].day)
    recurrences: list[Recurrence] = []
    for interval, cluster in found:
        older = [
            other
            for other_interval, other in found
            if other_interval is interval and other[-1].day < cluster[0].day
        ]
        previous = max(older, key=lambda other: other[-1].day, default=None)
        rose = (
            previous is not None and cluster[0].amount_minor > previous[-1].amount_minor
        )
        recurrences.append(
            Recurrence(
                interval,
                tuple(cluster),
                cluster[0] if rose else None,
                previous[-1].amount_minor if rose and previous else None,
            )
        )
    return recurrences
