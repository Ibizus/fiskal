"""Shared report view selectors.

A report can look at the same data in two ways. The cash view places every
movement on the date it was paid; the real-cost view spreads a prorated
movement evenly across the months its proration period covers.
"""

from __future__ import annotations

from enum import StrEnum


class ReportView(StrEnum):
    """How a report places movements in time."""

    CASH = "cash"
    REAL_COST = "real_cost"
