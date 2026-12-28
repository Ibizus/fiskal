"""Framework-free importer interface and neutral result types.

This module has no third-party dependencies beyond the standard library and no
database access. Every bank importer maps its own file format into the neutral
``ImportedTransaction`` value object declared here and announces how one of its
transactions is identified, so the import service can de-duplicate without
knowing any bank-specific field.
"""

from __future__ import annotations

import hashlib
import re
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date
from typing import ClassVar, Final
from uuid import UUID

from fiskal.domain.enums import TransactionType
from fiskal.domain.errors import KeyedError
from fiskal.domain.transfer_pairing import PairProposal


@dataclass(frozen=True)
class ImportedTransaction:
    """A neutral, framework-free movement produced by an importer.

    All bank-specific text has already been normalized: card numbers are
    masked, the description padding is stripped, and ``identity_key`` is fully
    computed. Importers produce this shape; the service persists it.
    """

    operation_date: date
    value_date: date
    original_description: str
    normalized_description: str
    counterparty: str | None
    amount_minor: int
    balance_minor: int
    identity_key: str
    truncated: bool
    # Optional movement kind a bank importer already knows from its format
    # (for example a card refund). When unset the import service derives the
    # type from the amount sign, which is the default for Openbank.
    transaction_type: TransactionType | None = None


@dataclass(frozen=True)
class ParserWarning:
    """A translatable notice about ``count`` rows of a file.

    The interface shows the translated text for ``key``, filled with ``count``.
    """

    key: str
    count: int


@dataclass(frozen=True)
class ParsedStatement:
    """The result of parsing one bank file, before any persistence.

    ``warnings`` carries row-level notices a parser decided to surface (for
    example rows that were skipped as unsupported) without failing the file.
    ``currency_code`` is the currency the file states, or ``None`` when the
    format does not state one.
    """

    account_hint: str | None
    transactions: tuple[ImportedTransaction, ...]
    warnings: tuple[ParserWarning, ...] = ()
    currency_code: str | None = None


@dataclass(frozen=True)
class NearDuplicate:
    """A skipped movement that differs from a loaded one only in its text.

    Both descriptions were masked at the importer boundary, so neither can
    hold a full card number.
    """

    stored_description: str
    incoming_description: str


@dataclass(frozen=True)
class ImportSummary:
    """The summary reported to the user after an import."""

    first_transaction_date: date | None
    last_transaction_date: date | None
    rows_read: int
    new_count: int
    duplicate_count: int
    truncated_count: int
    warnings: tuple[str | ParserWarning, ...]
    near_duplicates: tuple[NearDuplicate, ...]
    proposed_pair_count: int = 0
    classified_by_rule: int = 0
    validated_by_rule: int = 0
    classified_by_history: int = 0
    classified_by_default: int = 0
    unclassified: int = 0

    @property
    def adds_no_movement(self) -> bool:
        """True when the file contributed no new transaction at all."""
        return self.new_count == 0


@dataclass(frozen=True)
class ImportResult:
    """Outcome of a completed import: the persisted record plus the summary."""

    import_id: UUID
    summary: ImportSummary
    account_hint: str | None
    pair_proposals: tuple[PairProposal, ...] = ()


class ImporterError(KeyedError):
    """Raised when a file is not the expected bank format.

    Error messages are user-facing and must never include file content.
    """


class ClosedMonthImportError(ImporterError):
    """Raised when a statement adds movements to closed months.

    Carries every closed month, oldest first, so the interface can show the
    refusal in the owner's language; ``str()`` stays an English message for
    logs and tests.
    """

    def __init__(self, months: tuple[date, ...]) -> None:
        """Store the closed months the statement would change."""
        listed = ", ".join(f"{month:%Y-%m}" for month in months)
        super().__init__(
            f"the statement adds movements to the closed months {listed}; "
            "reopen them to import it"
        )
        self.months = months


class ImportRevertError(Exception):
    """Raised when a whole import cannot be reverted."""


class ImportNotFoundError(ImportRevertError):
    """Raised when the import to revert no longer exists."""


class ClosedMonthRevertError(ImportRevertError):
    """Raised when an import to revert has movements in a closed month.

    Carries the closed month so the interface can show the refusal in the
    owner's language; ``str()`` stays an English message for logs and tests.
    """

    def __init__(self, month: date) -> None:
        """Store the closed month that blocks the revert."""
        super().__init__(
            f"cannot revert an import with movements in the closed month {month:%Y-%m}"
        )
        self.month = month


def field_values(obj: object, fields: tuple[str, ...]) -> tuple[object, ...]:
    """Return the named attribute values of ``obj`` in declaration order."""
    return tuple(getattr(obj, name) for name in fields)


def _serialize(value: object) -> str:
    """Serialize one identity component deterministically."""
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, bool):
        return "1" if value else "0"
    return str(value)


def build_identity_key(values: tuple[object, ...], occurrence: int) -> str:
    """Hash identity field values plus an in-file occurrence counter.

    The occurrence counter keeps genuinely identical rows inside one file
    distinct, while the same row imported again always hashes the same way.
    """
    payload = "|".join(_serialize(value) for value in values) + f"|occ:{occurrence}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def build_match_key(values: tuple[object, ...]) -> str:
    """Hash the near-duplicate fields (identity minus the description)."""
    payload = "|".join(_serialize(value) for value in values)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


# A card number has 13-19 digits, contiguous or split into groups separated by
# spaces or dashes. An unbroken 20-digit account code is never a card number.
_CARD_MIN_DIGITS: Final = 13
_CARD_MAX_DIGITS: Final = 19
_CARD_DIGIT_RUN_RE = re.compile(r"(?<!\d)\d{13,19}(?!\d)")
_DIGIT_GROUP_RUN_RE = re.compile(r"(?<!\d)\d+(?:[\s-]+\d+)+(?!\d)")
_DIGIT_GROUP_RE = re.compile(r"\d+")


def _mask_grouped_run(match: re.Match[str]) -> str:
    """Mask every digit group that can belong to a 13-19 digit card number.

    Every window of consecutive groups is tried. A group is marked when any
    window holding 13-19 digits contains it, and each contiguous span of
    marked groups is replaced with its last four digits. Over-masking a
    neighbouring reference is accepted so no card number can survive.
    """
    token = match.group(0)
    groups = list(_DIGIT_GROUP_RE.finditer(token))
    marked = [False] * len(groups)
    for start in range(len(groups)):
        total = 0
        for end in range(start, len(groups)):
            total += len(groups[end].group(0))
            if total > _CARD_MAX_DIGITS:
                break
            if total >= _CARD_MIN_DIGITS:
                marked[start : end + 1] = [True] * (end + 1 - start)
    spans: list[tuple[int, int]] = []
    for index, is_marked in enumerate(marked):
        if not is_marked:
            continue
        if spans and spans[-1][1] == index - 1:
            spans[-1] = (spans[-1][0], index)
        else:
            spans.append((index, index))
    for first, last in reversed(spans):
        window = token[groups[first].start() : groups[last].end()]
        digits = "".join(char for char in window if char.isdigit())
        token = (
            token[: groups[first].start()] + digits[-4:] + token[groups[last].end() :]
        )
    return token


def mask_card_numbers(text: str) -> str:
    """Replace any 13-19 digit card number with its last four digits.

    Handles both contiguous digit runs and groups separated by spaces or
    dashes. An unbroken 20-digit account code is left untouched.
    """
    masked = _CARD_DIGIT_RUN_RE.sub(lambda match: match.group(0)[-4:], text)
    return _DIGIT_GROUP_RUN_RE.sub(_mask_grouped_run, masked)


class Importer(ABC):
    """Interface every bank importer implements.

    Subclasses declare the ``ImportedTransaction`` field names that identify a
    transaction (``identity_fields``) and the narrower set used to detect a
    near-duplicate whose description text changed (``match_fields``).
    """

    identity_fields: ClassVar[tuple[str, ...]]
    match_fields: ClassVar[tuple[str, ...]]

    @abstractmethod
    def parse(self, content: bytes) -> ParsedStatement:
        """Parse raw file bytes into a neutral statement."""
