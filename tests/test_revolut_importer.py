"""Tests for the Revolut importer and its interaction with the import service.

All fixtures are synthetic statements produced by the generator under
``tests/support/``; no real bank file is involved. Every merchant, name,
amount, date and card digit is invented.
"""

from __future__ import annotations

import csv
from dataclasses import replace
from datetime import date, datetime
from itertools import permutations
from uuid import uuid4

import pytest
from sqlalchemy.orm import sessionmaker

from fiskal.classification.pairing_service import (
    find_proposals_for_transaction_ids,
)
from fiskal.db.base import Base
from fiskal.db.engine import make_engine
from fiskal.db.models import Account, Import, Transaction
from fiskal.domain.enums import TransactionStatus, TransactionType
from fiskal.i18n import translate
from fiskal.importers import (
    ImporterError,
    ParserWarning,
    RevolutImporter,
    import_statement,
)
from fiskal.importers.revolut import (
    extract_counterparty,
    normalize_description,
    parse_amount_minor,
    parse_datetime,
)
from tests.support.revolut_synthetic import (
    RevolutRow,
    build_statement_csv,
    money,
    sample_rows,
    sample_rows_chronological,
    statement_bytes,
)

_SAMPLE_ROW_COUNT = 7
_SKIPPED_ROW_COUNT = 6
_FEE_ROW_AMOUNT_MINOR = -2_350


@pytest.fixture
def session():
    """Return a session on an empty in-memory database with FKs enabled."""
    engine = make_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    yield session
    session.close()


@pytest.fixture
def account(session):
    """Return a persisted EUR account."""
    account = Account(name="Test account", currency_code="EUR")
    session.add(account)
    session.commit()
    return account


def _sample_bytes() -> bytes:
    """Return the canonical unsorted sample statement as bytes."""
    return statement_bytes(sample_rows())


# --- Parser unit tests -------------------------------------------------------


@pytest.mark.parametrize(
    "text",
    [
        "2024-03-01 10:15:00",
        "2023-12-31 23:59:59",
    ],
)
def test_parse_datetime_valid(text: str) -> None:
    """Datetimes parse strictly as ``YYYY-MM-DD HH:MM:SS``."""
    assert parse_datetime(text) == datetime.strptime(text, "%Y-%m-%d %H:%M:%S")


@pytest.mark.parametrize(
    "value",
    ["2024-03-01", "2024-03-01 10:15", "01/03/2024 10:15:00", "2024-13-01 10:15:00"],
)
def test_parse_datetime_rejects_invalid(value: str) -> None:
    """Anything but the exact bank datetime shape must be rejected."""
    with pytest.raises(ImporterError):
        parse_datetime(value)


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("12.34", 1234),
        ("-12.34", -1234),
        ("0.00", 0),
        ("1234.56", 123_456),
        ("-1234.56", -123_456),
        ("10.5", 1050),
        ("10", 1000),
        ("-0.5", -50),
    ],
)
def test_parse_amount_minor_formats(text: str, expected: int) -> None:
    """Amounts use a dot decimal, optional minus, exact integer arithmetic."""
    assert parse_amount_minor(text) == expected


@pytest.mark.parametrize(
    "value", ["12,34", "1.234", "-", "abc", "1.2345", "-1 2.34", ""]
)
def test_parse_amount_minor_rejects_invalid(value: str) -> None:
    """Anything but the plain dot-decimal money shape must be rejected."""
    with pytest.raises(ImporterError):
        parse_amount_minor(value)


def test_normalize_and_counterparty() -> None:
    """Descriptions normalize, and counterparties drop type words and card tails."""
    assert normalize_description("  Transferencia de   Demo Friend  ") == (
        "transferencia de demo friend"
    )
    assert normalize_description("Card top up *2468") == "card top up *2468"

    assert extract_counterparty("Transferencia a Example Roommate") == (
        "Example Roommate"
    )
    assert extract_counterparty("Transferencia de Demo Friend") == "Demo Friend"
    assert extract_counterparty("Card top up *2468") == "Card top up"
    assert extract_counterparty("Fictional Groceries") == "Fictional Groceries"
    assert extract_counterparty("ATM Example Town") == "ATM Example Town"


# --- Parser integration tests ------------------------------------------------


def test_parse_sample_statement() -> None:
    """The unsorted sample round-trips into booking-order neutral transactions."""
    parsed = RevolutImporter().parse(_sample_bytes())

    assert parsed.account_hint is None
    assert parsed.warnings == ()
    assert len(parsed.transactions) == _SAMPLE_ROW_COUNT

    # Booking order is end date descending, whatever the file order.
    expected = [
        # Only a card refund pins a type; every other row keeps its sign.
        ("Fictional Groceries", 4_560, TransactionType.REFUND),
        ("Transferencia de Demo Friend", 8_000, None),
        ("ATM Example Town", -6_000, None),
        ("Transferencia a Example Roommate", -12_000, None),
        ("Card top up *2468", 5_000, None),
        # The fee row folds its fee into the amount: -23.00 - 0.50 = -23.50.
        ("Fictional Pharmacy", -2_350, None),
        ("Fictional Groceries", -4_560, None),
    ]
    for txn, (description, amount, transaction_type) in zip(
        parsed.transactions, expected, strict=True
    ):
        assert txn.original_description == description
        assert txn.amount_minor == amount
        assert txn.transaction_type is transaction_type

    assert [txn.operation_date for txn in parsed.transactions] == [
        date(2024, 3, 6),
        date(2024, 3, 6),
        date(2024, 3, 5),
        date(2024, 3, 4),
        date(2024, 3, 3),
        date(2024, 3, 3),
        date(2024, 3, 1),
    ]
    # The start date is kept as the value date.
    by_description = {txn.original_description: txn for txn in parsed.transactions}
    assert by_description["Fictional Pharmacy"].value_date == date(2024, 3, 2)
    assert by_description["Transferencia de Demo Friend"].value_date == date(2024, 3, 5)
    assert all(txn.identity_key for txn in parsed.transactions)


def test_parse_keeps_distinct_identities_for_identical_rows() -> None:
    """Two identical rows in one file get distinct identity keys."""
    rows = sample_rows()
    duplicated = [rows[0], replace(rows[0]), *rows[1:]]
    parsed = RevolutImporter().parse(statement_bytes(duplicated))

    assert len(parsed.transactions) == len(duplicated)
    keys = [txn.identity_key for txn in parsed.transactions]
    assert len(set(keys)) == len(duplicated)


def test_kind_is_not_part_of_identity_or_match_fields() -> None:
    """The bank kind never feeds dedup identity or near-duplicate matching."""
    assert "transaction_type" not in RevolutImporter.identity_fields
    assert "transaction_type" not in RevolutImporter.match_fields


def test_parse_rejects_unrecognized_header() -> None:
    """An English-headed export is rejected, never misparsed."""
    english = (
        b"Type,Product,Started Date,Completed Date,Description,Amount,Fee,"
        b"Currency,State,Balance\n"
    )
    with pytest.raises(ImporterError) as exc:
        RevolutImporter().parse(english)
    assert exc.value.key == "errors.import.unsupported_revolut"
    assert "expected a Revolut" in str(exc.value)


def test_parse_rejects_non_utf8() -> None:
    """Content that is not UTF-8 is rejected by the header sniff."""
    with pytest.raises(ImporterError) as exc:
        RevolutImporter().parse(b"\x80\x81\x82\x83")
    assert exc.value.key == "errors.import.unsupported_revolut"


def test_parse_rejects_malformed_row() -> None:
    """A row with the wrong number of columns rejects the file."""
    text = build_statement_csv(sample_rows()[:1])
    malformed = (
        text + "Pago con tarjeta,Actual,2024-03-01 10:15:00,2024-03-01 10:15:00,"
        "Fictional,-45.60,0.00,EUR,COMPLETADO\n"
    )
    with pytest.raises(ImporterError) as exc:
        RevolutImporter().parse(malformed.encode("utf-8"))
    assert exc.value.key == "errors.import.malformed_row"


def test_parse_tolerates_blank_rows() -> None:
    """Blank rows are ignored, as are trailing blank lines."""
    text = build_statement_csv(sample_rows())
    text = text.replace("\n", "\n\n", 1)
    parsed = RevolutImporter().parse(text.encode("utf-8"))
    assert len(parsed.transactions) == _SAMPLE_ROW_COUNT


def test_parse_rejects_non_eur_currency() -> None:
    """A non-EUR row rejects the whole file because accounts are single-currency."""
    rows = sample_rows()
    rows[0] = replace(rows[0], divisa="USD")
    with pytest.raises(ImporterError) as exc:
        RevolutImporter().parse(statement_bytes(rows))
    assert exc.value.key == "errors.import.non_eur_currency"


def test_parse_skips_non_completed_state_rows() -> None:
    """A non-completed row is skipped and reported, not imported silently."""
    rows = sample_rows()
    rows[0] = replace(rows[0], state="RECHAZADO")
    parsed = RevolutImporter().parse(statement_bytes(rows))

    assert len(parsed.transactions) == _SKIPPED_ROW_COUNT
    assert parsed.warnings == (ParserWarning("import.warning.skipped_state", 1),)


def test_parse_skips_non_actual_product_rows() -> None:
    """A row whose product is not the observed one is skipped and reported."""
    rows = sample_rows()
    rows[0] = replace(rows[0], producto="Inversión")
    parsed = RevolutImporter().parse(statement_bytes(rows))

    assert len(parsed.transactions) == _SKIPPED_ROW_COUNT
    assert parsed.warnings == (ParserWarning("import.warning.skipped_product", 1),)


def test_parse_skips_unknown_tipo_rows() -> None:
    """An unknown type is reported and never guessed."""
    rows = sample_rows()
    rows[0] = replace(rows[0], tipo="Depósito")
    parsed = RevolutImporter().parse(statement_bytes(rows))

    assert len(parsed.transactions) == _SKIPPED_ROW_COUNT
    assert parsed.warnings == (ParserWarning("import.warning.skipped_type", 1),)


def test_parser_warnings_reach_the_import_summary(session, account) -> None:
    """Skipped rows surface in the import summary's warnings."""
    rows = sample_rows()
    rows[0] = replace(rows[0], tipo="Depósito")
    result = import_statement(
        session, RevolutImporter(), account, "revolut.csv", statement_bytes(rows)
    )
    assert ParserWarning("import.warning.skipped_type", 1) in result.summary.warnings


def _tied_rows(*movements: tuple[int, int, int]) -> list[RevolutRow]:
    """Build rows from (second, amount, balance) triples in minor units."""
    rows = []
    for second, amount, balance in movements:
        booked = f"2024-03-01 10:15:{second:02d}"
        rows.append(
            replace(
                sample_rows()[0],
                fecha_inicio=booked,
                fecha_finalizacion=booked,
                importe=money(amount),
                saldo=money(balance),
            )
        )
    return rows


@pytest.mark.parametrize(
    "movements",
    [
        pytest.param(
            [(0, -1_000, 9_000), (0, -1_000, 8_000), (1, -500, 7_500)],
            id="oldest-end",
        ),
        pytest.param(
            [(0, -500, 9_500), (1, -1_000, 8_500), (1, 200, 8_700)],
            id="newest-end",
        ),
        pytest.param(
            [(0, -1_000, 9_000), (0, 1_000, 10_000), (0, -2_000, 8_000)],
            id="repeated-balance",
        ),
        pytest.param(
            [(0, -1_000, 9_000), (0, 1_000, 10_000), (1, -2_000, 8_000)],
            id="oldest-group-nets-to-zero",
        ),
    ],
)
def test_same_second_rows_chain_in_any_file_order(session, account, movements) -> None:
    """Rows booked in the same second stay coherent whatever the file order."""
    for rows in permutations(_tied_rows(*movements)):
        parsed = RevolutImporter().parse(statement_bytes(list(rows)))
        balances = [txn.balance_minor for txn in parsed.transactions]
        assert balances == [balance for _, _, balance in reversed(movements)]

    result = import_statement(
        session,
        RevolutImporter(),
        account,
        "revolut.csv",
        statement_bytes(_tied_rows(*movements)),
    )
    assert result.summary.warnings == ()
    assert session.get(Import, result.import_id).continuity_ok is True


def test_parse_keeps_same_second_rows_that_do_not_chain() -> None:
    """Rows whose balances never connect are all kept."""
    rows = _tied_rows((0, -1_000, 9_000), (0, -100, 5_000), (0, -100, 3_000))
    parsed = RevolutImporter().parse(statement_bytes(rows))
    assert sorted(txn.balance_minor for txn in parsed.transactions) == [
        3_000,
        5_000,
        9_000,
    ]


def test_parse_accepts_bare_carriage_returns() -> None:
    """Old-style line endings do not break the CSV reader."""
    text = build_statement_csv(sample_rows()).replace("\r\n", "\r")
    parsed = RevolutImporter().parse(text.encode("utf-8"))
    assert len(parsed.transactions) == _SAMPLE_ROW_COUNT


def test_parse_rejects_unreadable_csv() -> None:
    """A file the CSV reader refuses is reported as unsupported."""
    with pytest.raises(ImporterError) as exc:
        RevolutImporter().parse(b"x" * (csv.field_size_limit() + 1))
    assert exc.value.key == "errors.import.unsupported_revolut"


def test_import_rejects_account_in_another_currency(session) -> None:
    """An EUR statement is never stored in an account of another currency."""
    dollars = Account(name="Dollars", currency_code="USD")
    session.add(dollars)
    session.commit()
    with pytest.raises(ImporterError) as exc:
        import_statement(
            session, RevolutImporter(), dollars, "revolut.csv", _sample_bytes()
        )
    assert exc.value.key == "errors.import.account_currency_mismatch"
    assert translate(exc.value.key, "en").format(**exc.value.params) == (
        "This statement is in EUR, but the account is in USD. Choose an account in EUR."
    )
    assert session.query(Transaction).count() == 0
    assert session.query(Import).count() == 0


# --- Import service tests ----------------------------------------------------


def test_import_persists_movements(session, account) -> None:
    """Importing the sample persists every movement and an import record."""
    result = import_statement(
        session, RevolutImporter(), account, "revolut.csv", _sample_bytes()
    )

    assert result.summary.rows_read == _SAMPLE_ROW_COUNT
    assert result.summary.new_count == _SAMPLE_ROW_COUNT
    assert result.summary.duplicate_count == 0
    assert result.summary.first_transaction_date == date(2024, 3, 1)
    assert result.summary.last_transaction_date == date(2024, 3, 6)

    stored = list(session.query(Transaction).order_by(Transaction.operation_date).all())
    assert len(stored) == _SAMPLE_ROW_COUNT
    import_row = session.get(Import, result.import_id)
    assert import_row is not None
    # The unsorted file sorts into a coherent running balance by booking date.
    assert import_row.continuity_ok is True

    # The fee row keeps the cash-effective amount: -23.00 - 0.50.
    fee_row = next(
        txn for txn in stored if txn.original_description == "Fictional Pharmacy"
    )
    assert fee_row.amount_minor == _FEE_ROW_AMOUNT_MINOR

    # A card refund is already marked refund; an unpaired top-up stays income.
    refund = next(
        txn
        for txn in stored
        if txn.original_description == "Fictional Groceries" and txn.amount_minor > 0
    )
    assert refund.transaction_type == TransactionType.REFUND.value
    assert refund.imported_type == TransactionType.REFUND.value
    top_up = next(txn for txn in stored if "top up" in txn.original_description)
    assert top_up.transaction_type == TransactionType.INCOME.value
    assert top_up.imported_type is None
    assert top_up.amount_minor > 0


def test_reimport_in_any_order_creates_zero_duplicates(session, account) -> None:
    """The same rows re-imported in a different order are all duplicates."""
    first = import_statement(
        session, RevolutImporter(), account, "revolut.csv", _sample_bytes()
    )
    assert first.summary.new_count == _SAMPLE_ROW_COUNT

    reordered = statement_bytes(sample_rows_chronological())
    second = import_statement(
        session, RevolutImporter(), account, "revolut-sorted.csv", reordered
    )
    assert second.summary.new_count == 0
    assert second.summary.duplicate_count == _SAMPLE_ROW_COUNT
    assert second.summary.adds_no_movement is True
    assert session.query(Transaction).count() == _SAMPLE_ROW_COUNT


def test_top_up_feeds_internal_transfer_pairing(session, account) -> None:
    """A Revolut top-up gets proposed against a matching card charge elsewhere."""
    result = import_statement(
        session, RevolutImporter(), account, "revolut.csv", _sample_bytes()
    )
    top_up = next(
        txn
        for txn in session.query(Transaction).all()
        if "top up" in txn.original_description
    )
    # No counterpart yet: no proposal.
    assert result.summary.proposed_pair_count == 0

    other = Account(name="Openbank account", currency_code="EUR")
    session.add(other)
    session.commit()
    session.add(
        Transaction(
            account_id=other.id,
            operation_date=date(2024, 3, 3),
            value_date=date(2024, 3, 3),
            original_description="Card charge to Revolut",
            normalized_description="card charge to revolut",
            counterparty="Revolut",
            amount_minor=-5_000,
            balance_minor=None,
            currency_code="EUR",
            transaction_type=TransactionType.EXPENSE.value,
            origin="manual",
            status=TransactionStatus.PENDING.value,
            identity_key=f"openbank:{uuid4()}",
            is_manual=False,
        )
    )
    session.commit()

    proposals = find_proposals_for_transaction_ids(session, [top_up.id])
    assert proposals
    assert any(proposal.source_id == top_up.id for proposal in proposals)


def test_import_rejects_cash_account(session) -> None:
    """A cash account never receives a bank import."""
    cash = Account(name="Cash", currency_code="EUR", is_cash=True)
    session.add(cash)
    session.commit()
    with pytest.raises(ImporterError):
        import_statement(
            session, RevolutImporter(), cash, "revolut.csv", _sample_bytes()
        )
    assert list(session.query(Transaction).all()) == []


def test_build_statement_csv_round_trips_header() -> None:
    """The generator emits the exact Spanish header the importer requires."""
    rows = [sample_rows()[0]]
    text = build_statement_csv(rows)
    first_line = text.splitlines()[0]
    assert first_line == (
        "Tipo,Producto,Fecha de inicio,Fecha de finalización,Descripción,"
        "Importe,Comisión,Divisa,State,Saldo"
    )
