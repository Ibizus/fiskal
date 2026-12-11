"""Pure recurring-charge detection.

Given the dated amounts charged by one counterparty, find the recurring charges
among them: each one has a regular interval (monthly, quarterly or annual) with a
stable amount. The module knows nothing about the database; the report builder
in ``fiskal.reports.recurring_charges`` feeds it and stores the user's
decisions. The detector only proposes; it never decides.

Rules; the amount tolerance and the minimum occurrences are the owner's
``DetectionSettings`` (defaults below, validated here), the interval bands are
fixed:

* the charges are clustered by amount: sorted by amount, a charge joins the
  current cluster while it is within ``amount_tolerance_percent`` of the
  cluster's smallest amount, otherwise it starts a new cluster; a stray
  purchase at another amount therefore forms its own cluster and never hides
  or replaces a recurring one;
* a cluster is a recurrence when every gap between its consecutive charges
  falls in the same interval band and it has the minimum occurrences
  for that interval; one counterparty can hold several recurrences;
* the "last increase" of a recurrence is its first charge, when an older
  recurrence at the same interval ended before it started and cost less.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from datetime import date
from enum import StrEnum


class Interval(StrEnum):
    """The recurrence intervals the detector recognises."""

    MONTHLY = "monthly"
    QUARTERLY = "quarterly"
    ANNUAL = "annual"


DEFAULT_AMOUNT_TOLERANCE_PERCENT = 10
DEFAULT_MIN_OCCURRENCES = 3
DEFAULT_MIN_OCCURRENCES_ANNUAL = 2

TOLERANCE_RANGE = (0, 30)
MIN_OCCURRENCES_RANGE = (2, 12)


class DetectionSettingsError(ValueError):
    """Raised when a detection threshold is outside its allowed range."""


@dataclass(frozen=True)
class DetectionSettings:
    """The detector thresholds the owner can change.

    ``min_occurrences`` applies to monthly and quarterly recurrences,
    ``min_occurrences_annual`` to yearly ones. The defaults are the evident
    cases: 3 charges (2 for yearly) within 10% of each other.
    """

    amount_tolerance_percent: int = DEFAULT_AMOUNT_TOLERANCE_PERCENT
    min_occurrences: int = DEFAULT_MIN_OCCURRENCES
    min_occurrences_annual: int = DEFAULT_MIN_OCCURRENCES_ANNUAL

    def __post_init__(self) -> None:
        """Reject a threshold outside its allowed range."""
        checks = (
            (
                "amount_tolerance_percent",
                self.amount_tolerance_percent,
                TOLERANCE_RANGE,
            ),
            ("min_occurrences", self.min_occurrences, MIN_OCCURRENCES_RANGE),
            (
                "min_occurrences_annual",
                self.min_occurrences_annual,
                MIN_OCCURRENCES_RANGE,
            ),
        )
        for name, value, (low, high) in checks:
            if not low <= value <= high:
                raise DetectionSettingsError(
                    f"{name} must be between {low} and {high}, got {value}"
                )

    def minimum_for(self, interval: Interval) -> int:
        """Return the minimum occurrences a recurrence at ``interval`` needs."""
        if interval is Interval.ANNUAL:
            return self.min_occurrences_annual
        return self.min_occurrences


DEFAULT_SETTINGS = DetectionSettings()

# Inclusive bands of days between two neighbouring occurrences.
INTERVAL_DAY_BANDS: dict[Interval, tuple[int, int]] = {
    Interval.MONTHLY: (25, 35),
    Interval.QUARTERLY: (80, 100),
    Interval.ANNUAL: (350, 380),
}

STABLE_WORD_MIN_COUNT = 2
_NON_WORD_RE = re.compile(r"[\W_]+")


def _words(text: str) -> list[str]:
    return _NON_WORD_RE.sub(" ", text.casefold()).split()


def _has_digit(word: str) -> bool:
    return any(c.isdigit() for c in word)


def normalize_counterparty(text: str) -> str:
    """Return the grouping key for a counterparty name.

    The text is case-folded, punctuation becomes a space, words containing a
    digit (store numbers, card or reference fragments) are dropped and
    whitespace is collapsed, so "ACME Cloud #123" and "Acme  Cloud" group
    together. An empty result means the text carries no usable name.
    """
    return " ".join(word for word in _words(text) if not _has_digit(word))


def entry_keys(texts: list[str]) -> list[str]:
    """Return the identity of the recurring entry each text belongs to.

    ``texts`` are the descriptions of charges that share one normalized
    counterparty. An entry's identity is that counterparty plus its stable
    digit words, such as a loan number: a digit word is stable when it shows up
    in at least two of the charges (a card or reference token that varies shows
    up once). The amount is never part of
    the identity, so an entry keeps its key when its price rises.
    """
    split = [_words(text) for text in texts]
    counts = Counter(word for words in split for word in set(words) if _has_digit(word))
    stable = {word for word, count in counts.items() if count >= STABLE_WORD_MIN_COUNT}
    return [
        " ".join(w for w in words if not _has_digit(w) or w in stable)
        for words in split
    ]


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


def _amount_is_stable(low: int, high: int, tolerance_percent: int) -> bool:
    return (high - low) * 100 <= high * tolerance_percent


def _amount_clusters(
    occurrences: list[Occurrence], tolerance_percent: int
) -> list[list[Occurrence]]:
    clusters: list[list[Occurrence]] = []
    for item in sorted(occurrences, key=lambda o: (o.amount_minor, o.day)):
        if clusters and _amount_is_stable(
            clusters[-1][0].amount_minor, item.amount_minor, tolerance_percent
        ):
            clusters[-1].append(item)
        else:
            clusters.append([item])
    return [sorted(cluster, key=lambda o: o.day) for cluster in clusters]


def _interval(
    cluster: list[Occurrence], settings: DetectionSettings
) -> Interval | None:
    if len(cluster) < min(settings.min_occurrences, settings.min_occurrences_annual):
        return None
    gaps = [
        (after.day - before.day).days
        for before, after in zip(cluster, cluster[1:], strict=False)
    ]
    for interval, (low, high) in INTERVAL_DAY_BANDS.items():
        if all(low <= gap <= high for gap in gaps) and len(
            cluster
        ) >= settings.minimum_for(interval):
            return interval
    return None


def detect_recurrences(
    occurrences: list[Occurrence], settings: DetectionSettings = DEFAULT_SETTINGS
) -> list[Recurrence]:
    """Return every recurrence in ``occurrences``, oldest first charge first."""
    found = [
        (interval, cluster)
        for cluster in _amount_clusters(occurrences, settings.amount_tolerance_percent)
        if (interval := _interval(cluster, settings)) is not None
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
