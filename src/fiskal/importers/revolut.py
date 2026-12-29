"""Revolut account statement importer.

The Revolut statement is the CSV that Revolut's website produces when "Excel"
is chosen for a period. The file is UTF-8 without a byte-order mark, comma
separated, dot decimal, with a Spanish header row:

    Tipo,Producto,Fecha de inicio,Fecha de finalización,Descripción,Importe,
    Comisión,Divisa,State,Saldo

This module parses it with the standard library's ``csv`` module; no third-
party library is required.

Design decisions (all derived from the observed format, never guessed):

- **Booking date.** Rows are not sorted by date, and the start and end dates
  differ in about half of the rows. The running balance (``Saldo``) is
  consistent only when rows are ordered by ``Fecha de finalización``, so the
  end date is the booking date: it becomes ``operation_date`` and drives the
  output order. The start date (``Fecha de inicio``) is kept as ``value_date``
  for completeness and as the pairing-window anchor. Rows are output newest
  first (booking date descending), matching the Openbank adapter. Rows booked
  in the same second are ordered by chaining their running balance.

- **Fees.** ``Comisión`` is an extra cost, almost always ``0.00``. When it is
  not zero it is folded into the row's amount as an extra outflow:
  ``amount = importe - comisión``. This keeps the movement a single row whose
  amount equals its cash impact, so the running balance keeps chaining (the
  bank's balance already reflects the fee).

- **Movement kinds.** The ``Tipo`` values seen in the Spanish export map to
  Fiskal movement kinds. ``Reembolso de tarjeta`` (card refund) is marked
  ``refund`` so it nets against its category instead of counting as income.
  ``Recargas`` (top-ups) arrive from another account of the user and stay a
  plain positive inflow: the existing internal-transfer pairing proposes them
  against the matching card charge in the other account, and confirming the
  pair marks them ``internal_transfer`` and excludes them from income and
  expense totals. An unpaired top-up stays income.
  ``Transferir`` keeps its sign (incoming or outgoing transfer); card payments
  and cash withdrawals are expenses. An unknown ``Tipo`` is never guessed: the
  row is skipped and reported.

- **Unobserved values.** A row whose ``Divisa`` is not ``EUR`` rejects the
  whole file, because an account is single-currency and multi-currency imports
  are out of scope. A row whose ``State`` is not ``COMPLETADO`` or whose
  ``Producto`` is not ``Actual`` is skipped and reported rather than imported
  silently.

- **Identity.** The statement has no account identifier, so ``account_hint``
  is ``None`` and the user picks the account. Identity is the same five fields
  the Openbank adapter uses (operation date, value date, masked description,
  amount, balance) plus the in-file occurrence counter; because the counter
  operates on the sorted rows, the same statement re-imported in any row order
  always produces the same identity keys.
"""

from __future__ import annotations

import csv
import io
import re
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime
from itertools import groupby
from typing import ClassVar, Final

from fiskal.domain.enums import TransactionType
from fiskal.importers.base import (
    ImportedTransaction,
    Importer,
    ImporterError,
    ParsedStatement,
    ParserWarning,
    build_identity_key,
    mask_card_numbers,
)

_HEADERS: Final = (
    "Tipo",
    "Producto",
    "Fecha de inicio",
    "Fecha de finalización",
    "Descripción",
    "Importe",
    "Comisión",
    "Divisa",
    "State",
    "Saldo",
)

_CURRENCY: Final = "EUR"
_STATE: Final = "COMPLETADO"
_PRODUCT: Final = "Actual"

# Spanish Tipo values seen in the export; nothing else is guessed.
_TIPO_CARD_PAYMENT: Final = "Pago con tarjeta"
_TIPO_TOP_UP: Final = "Recargas"
_TIPO_TRANSFER: Final = "Transferir"
_TIPO_CARD_REFUND: Final = "Reembolso de tarjeta"
_TIPO_CASH_WITHDRAWAL: Final = "Cajero"
_KNOWN_TIPOS: Final = frozenset(
    {
        _TIPO_CARD_PAYMENT,
        _TIPO_TOP_UP,
        _TIPO_TRANSFER,
        _TIPO_CARD_REFUND,
        _TIPO_CASH_WITHDRAWAL,
    }
)

_DATETIME_RE: Final = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
_AMOUNT_RE: Final = re.compile(r"^-?\d+(?:\.\d{1,2})?$")

# A Revolut transfer description is "Transferencia a/de <name>".
_TRANSFER_PREFIX_RE: Final = re.compile(
    r"^\s*transferencia\s+(?:a|de)\s+", re.IGNORECASE
)
# A top-up description looks like "<words> *1234" where the digits are the last
# four of the funding card. The tail is dropped so it never feeds a rule.
_CARD_TAIL_RE: Final = re.compile(r"\s*\*\d{4}$")


def parse_datetime(text: str) -> datetime:
    """Parse a ``YYYY-MM-DD HH:MM:SS`` cell, raising on malformed input."""
    stripped = text.strip()
    if not _DATETIME_RE.fullmatch(stripped):
        raise ImporterError("invalid datetime format", "errors.import.invalid_date")
    try:
        return datetime.strptime(stripped, "%Y-%m-%d %H:%M:%S")
    except ValueError as exc:
        raise ImporterError("invalid datetime", "errors.import.invalid_date") from exc


def parse_amount_minor(text: str) -> int:
    """Parse a signed dot-decimal amount cell into integer minor units.

    The bank format is plain decimal with a dot separator and an optional
    leading minus. Removing the dot yields the minor units directly, so the
    arithmetic is exact integer arithmetic.
    """
    stripped = text.strip()
    if not _AMOUNT_RE.fullmatch(stripped):
        raise ImporterError("invalid amount format", "errors.import.invalid_amount")
    negative = stripped.startswith("-")
    body = stripped[1:] if negative else stripped
    whole, _, fraction = body.partition(".")
    minor = int(whole) * 100 + int((fraction + "00")[:2])
    return -minor if negative else minor


def normalize_description(original: str) -> str:
    """Return the rule-ready, lowercased description without extra spacing."""
    return " ".join(original.split()).lower().strip()


def extract_counterparty(original: str) -> str | None:
    """Extract the other party from a description with a simple heuristic.

    A transfer's leading ``Transferencia a/de`` phrase and a top-up's trailing
    ``*1234`` card token are removed; what remains is the counterparty. This is
    intentionally minimal and will be refined with the classification engine.
    """
    text = " ".join(original.split())
    text = _TRANSFER_PREFIX_RE.sub("", text).strip()
    text = _CARD_TAIL_RE.sub("", text)
    counterparty = " ".join(text.split()).strip(" :.,")
    return counterparty or None


def _type_hint(tipo: str) -> TransactionType | None:
    """Return the movement kind a ``Tipo`` implies when it is not sign-driven.

    Only a card refund pins a type. Transfers keep their sign, card payments
    and cash withdrawals are expenses because the amount is negative, and
    top-ups stay a positive inflow so internal-transfer pairing can match them.
    """
    if tipo == _TIPO_CARD_REFUND:
        return TransactionType.REFUND
    return None


@dataclass(frozen=True)
class _ParsedRow:
    """One valid movement row after type- and value-level normalization."""

    booking: datetime
    start: datetime
    original_description: str
    normalized_description: str
    counterparty: str | None
    amount_minor: int
    balance_minor: int
    transaction_type: TransactionType | None

    @property
    def opening_minor(self) -> int:
        """Return the running balance just before this movement."""
        return self.balance_minor - self.amount_minor


def _find_opening(rows: list[_ParsedRow]) -> int | None:
    """Return the balance ``rows`` start from, or ``None`` if they net to zero.

    In a coherent chain every opening balance is another row's closing balance
    except the first one, so the unmatched opening is the start.
    """
    unmatched = Counter(row.opening_minor for row in rows)
    unmatched.subtract(row.balance_minor for row in rows)
    return next((balance for balance, count in unmatched.items() if count > 0), None)


def _chain_newest_first(
    rows: list[_ParsedRow], opening: int | None
) -> list[_ParsedRow]:
    """Order same-second rows so each one starts from the previous balance.

    Balances can repeat inside the group (a charge and its refund), so this
    walks an Eulerian trail, balances being nodes and rows edges, instead of
    taking the first match. The trail completes from its end, hence the
    newest-first result. Rows no chain reaches are kept as the newest.
    """
    by_opening: dict[int, list[_ParsedRow]] = {}
    for row in rows:
        by_opening.setdefault(row.opening_minor, []).append(row)
    if opening not in by_opening:
        opening = _find_opening(rows)
    if opening is None:
        opening = rows[0].opening_minor

    chained: list[_ParsedRow] = []
    path: list[_ParsedRow] = []
    balance = opening
    while True:
        if by_opening.get(balance):
            path.append(by_opening[balance].pop())
            balance = path[-1].balance_minor
        elif path:
            chained.append(path.pop())
            balance = path[-1].balance_minor if path else opening
        else:
            break
    unreached = [row for group in by_opening.values() for row in group]
    return unreached + chained


def _order_newest_first(rows: list[_ParsedRow]) -> list[_ParsedRow]:
    """Order rows by booking time, then by running balance, newest first."""
    groups = [
        list(group)
        for _, group in groupby(
            sorted(rows, key=lambda row: row.booking), key=lambda row: row.booking
        )
    ]
    # Groups that net to zero before the first one that does not all start
    # from that one's opening balance.
    openings = (_find_opening(group) for group in groups)
    balance = next((opening for opening in openings if opening is not None), None)
    ordered: list[_ParsedRow] = []
    for group in groups:
        chained = _chain_newest_first(group, balance)
        balance = chained[0].balance_minor
        ordered.extend(reversed(chained))
    ordered.reverse()
    return ordered


class RevolutImporter(Importer):
    """Parse a Revolut CSV statement into neutral transactions."""

    _seen_identity_values: dict[tuple[object, ...], int]

    identity_fields: ClassVar[tuple[str, ...]] = (
        "operation_date",
        "value_date",
        "original_description",
        "amount_minor",
        "balance_minor",
    )
    match_fields: ClassVar[tuple[str, ...]] = (
        "operation_date",
        "value_date",
        "amount_minor",
        "balance_minor",
    )

    def parse(self, content: bytes) -> ParsedStatement:
        """Parse raw Revolut CSV bytes into a neutral statement."""
        # The occurrence counter is per file, so each parse starts fresh.
        self._seen_identity_values = {}
        try:
            text = content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ImporterError(
                "Unsupported file: expected a UTF-8 Revolut statement exported "
                "as CSV (Excel).",
                "errors.import.unsupported_revolut",
            ) from exc

        try:
            rows = list(csv.reader(io.StringIO(text, newline="")))
        except csv.Error as exc:
            raise ImporterError(
                "Unsupported file: the content is not a readable CSV document.",
                "errors.import.unsupported_revolut",
            ) from exc
        self._check_header(rows)

        parsed_rows: list[_ParsedRow] = []
        skipped_state = 0
        skipped_product = 0
        skipped_type = 0
        for cells in rows[1:]:
            if not cells or all(cell == "" for cell in cells):
                continue
            if len(cells) != len(_HEADERS):
                raise ImporterError(
                    "a row in the file has the wrong number of columns",
                    "errors.import.malformed_row",
                )
            if cells[7].strip() != _CURRENCY:
                raise ImporterError(
                    "the statement contains a row in a currency other than EUR; "
                    "only EUR statements are supported",
                    "errors.import.non_eur_currency",
                )
            if cells[8].strip() != _STATE:
                skipped_state += 1
                continue
            if cells[1].strip() != _PRODUCT:
                skipped_product += 1
                continue
            tipo = cells[0].strip()
            if tipo not in _KNOWN_TIPOS:
                skipped_type += 1
                continue
            parsed_rows.append(self._build_row(cells, tipo))

        transactions = tuple(
            self._build_transaction(row) for row in _order_newest_first(parsed_rows)
        )

        skipped = (
            ParserWarning("import.warning.skipped_state", skipped_state),
            ParserWarning("import.warning.skipped_product", skipped_product),
            ParserWarning("import.warning.skipped_type", skipped_type),
        )

        return ParsedStatement(
            account_hint=None,
            transactions=transactions,
            warnings=tuple(warning for warning in skipped if warning.count),
            currency_code=_CURRENCY,
        )

    @staticmethod
    def _check_header(rows: list[list[str]]) -> None:
        if not rows or tuple(cell.strip() for cell in rows[0]) != _HEADERS:
            raise ImporterError(
                "Unsupported file: expected a Revolut statement exported as "
                "CSV (Excel) with the Spanish header row.",
                "errors.import.unsupported_revolut",
            )

    def _build_row(self, cells: list[str], tipo: str) -> _ParsedRow:
        start = parse_datetime(cells[2])
        booking = parse_datetime(cells[3])
        amount_minor = parse_amount_minor(cells[5])
        fee_minor = parse_amount_minor(cells[6])
        balance_minor = parse_amount_minor(cells[9])
        # The fee is an extra cost folded into the amount so the row keeps a
        # single cash-effective amount and the balance keeps chaining.
        effective_amount = amount_minor - fee_minor

        original = mask_card_numbers(cells[4].strip())
        normalized = normalize_description(original)
        counterparty = extract_counterparty(original)
        transaction_type = _type_hint(tipo)

        return _ParsedRow(
            booking=booking,
            start=start,
            original_description=original,
            normalized_description=normalized,
            counterparty=counterparty,
            amount_minor=effective_amount,
            balance_minor=balance_minor,
            transaction_type=transaction_type,
        )

    def _build_transaction(self, row: _ParsedRow) -> ImportedTransaction:
        operation_date: date = row.booking.date()
        value_date: date = row.start.date()

        identity_values: tuple[object, ...] = (
            operation_date,
            value_date,
            row.original_description,
            row.amount_minor,
            row.balance_minor,
        )
        occurrence = self._occurrence_count(identity_values)
        identity_key = build_identity_key(identity_values, occurrence)

        return ImportedTransaction(
            operation_date=operation_date,
            value_date=value_date,
            original_description=row.original_description,
            normalized_description=row.normalized_description,
            counterparty=row.counterparty,
            amount_minor=row.amount_minor,
            balance_minor=row.balance_minor,
            identity_key=identity_key,
            truncated=False,
            transaction_type=row.transaction_type,
        )

    def _occurrence_count(self, identity_values: tuple[object, ...]) -> int:
        """Return the in-file occurrence counter for identical rows."""
        count = self._seen_identity_values.get(identity_values, 0)
        self._seen_identity_values[identity_values] = count + 1
        return count

    def __init__(self) -> None:
        """Create an importer with a fresh per-file occurrence counter."""
        self._seen_identity_values = {}
