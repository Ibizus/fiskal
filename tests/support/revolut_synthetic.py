"""Deterministic generator for synthetic Revolut-style CSV statements.

The output imitates the structural description of the Revolut "Excel" export
without using any real bank data. Every merchant, name, amount, date and card
digit is invented.

The canonical sample covers every observed ``Tipo`` value, a non-zero fee row,
and an unsorted row order. Edge cases (non-completed state, non-``Actual``
product, unrecognized type and non-EUR currency) are built by the tests on top
of the plain row builder.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from typing import Final

HEADERS: Final = (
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

_OPENING_BALANCE_MINOR: Final = 1_000_000  # 10000.00


@dataclass(frozen=True)
class RevolutRow:
    """One CSV row with every cell already formatted as text."""

    tipo: str
    producto: str
    fecha_inicio: str
    fecha_finalizacion: str
    descripcion: str
    importe: str
    comision: str
    divisa: str
    state: str
    saldo: str


def money(minor: int) -> str:
    """Format an integer minor-unit amount as a signed dot-decimal string."""
    negative = minor < 0
    value = abs(minor)
    text = f"{value // 100}.{value % 100:02d}"
    return f"-{text}" if negative else text


def build_statement_csv(rows: list[RevolutRow]) -> str:
    """Build the CSV text for ``rows``, including the Spanish header row."""
    buffer = io.StringIO(newline="")
    writer = csv.writer(buffer)
    writer.writerow(HEADERS)
    for row in rows:
        writer.writerow(
            [
                row.tipo,
                row.producto,
                row.fecha_inicio,
                row.fecha_finalizacion,
                row.descripcion,
                row.importe,
                row.comision,
                row.divisa,
                row.state,
                row.saldo,
            ]
        )
    return buffer.getvalue()


def statement_bytes(rows: list[RevolutRow]) -> bytes:
    """Return the CSV statement encoded as UTF-8 without a byte-order mark."""
    return build_statement_csv(rows).encode("utf-8")


@dataclass(frozen=True)
class _Spec:
    """One chronological movement in integer minor units."""

    tipo: str
    fecha_inicio: str
    fecha_finalizacion: str
    descripcion: str
    importe_minor: int
    comision_minor: int = 0
    producto: str = "Actual"
    divisa: str = "EUR"
    state: str = "COMPLETADO"


def _chronological_specs() -> list[_Spec]:
    """Return the canonical movements in booking (end-date) order."""
    return [
        _Spec(
            "Pago con tarjeta",
            "2024-03-01 10:15:00",
            "2024-03-01 10:15:00",
            "Fictional Groceries",
            -4_560,
        ),
        _Spec(
            "Pago con tarjeta",
            "2024-03-02 18:30:00",
            "2024-03-03 08:00:00",
            "Fictional Pharmacy",
            -2_300,
            comision_minor=50,
        ),
        _Spec(
            "Recargas",
            "2024-03-03 09:00:00",
            "2024-03-03 09:00:00",
            "Card top up *2468",
            5_000,
        ),
        _Spec(
            "Transferir",
            "2024-03-04 12:00:00",
            "2024-03-04 12:00:00",
            "Transferencia a Example Roommate",
            -12_000,
        ),
        _Spec(
            "Cajero",
            "2024-03-05 11:00:00",
            "2024-03-05 11:00:00",
            "ATM Example Town",
            -6_000,
        ),
        _Spec(
            "Transferir",
            "2024-03-05 20:00:00",
            "2024-03-06 07:30:00",
            "Transferencia de Demo Friend",
            8_000,
        ),
        _Spec(
            "Reembolso de tarjeta",
            "2024-03-06 09:00:00",
            "2024-03-06 09:00:00",
            "Fictional Groceries",
            4_560,
        ),
    ]


def _to_rows(specs: list[_Spec]) -> list[RevolutRow]:
    """Turn chronological specs into rows with a coherent running balance.

    The fee is folded into the cash impact, exactly as the importer does, so
    each row's balance equals the previous balance plus (importe - comisión).
    """
    rows: list[RevolutRow] = []
    balance = _OPENING_BALANCE_MINOR
    for spec in specs:
        balance += spec.importe_minor - spec.comision_minor
        rows.append(
            RevolutRow(
                tipo=spec.tipo,
                producto=spec.producto,
                fecha_inicio=spec.fecha_inicio,
                fecha_finalizacion=spec.fecha_finalizacion,
                descripcion=spec.descripcion,
                importe=money(spec.importe_minor),
                comision=money(spec.comision_minor),
                divisa=spec.divisa,
                state=spec.state,
                saldo=money(balance),
            )
        )
    return rows


def sample_rows_chronological() -> list[RevolutRow]:
    """Return the canonical sample rows in booking (end-date) order."""
    return _to_rows(_chronological_specs())


# The file is unsorted; this fixed order puts several rows out of date order
# while keeping the sample deterministic (booking order indices: 6 5 4 3 2 1 0).
_UNSORTED_ORDER: Final = (5, 1, 3, 0, 6, 2, 4)


def sample_rows() -> list[RevolutRow]:
    """Return the canonical sample rows in a deliberately unsorted order."""
    chronological = sample_rows_chronological()
    return [chronological[index] for index in _UNSORTED_ORDER]
