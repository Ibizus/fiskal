"""Manual entries and recurring templates.

These services own hand-typed transactions and the templates that generate
them, keeping Streamlit pages thin. Imported bank data is immutable and is
never handled here (ADR 0007).
"""

from fiskal.entries.duplicates import (
    DUPLICATE_WINDOW_DAYS,
    DuplicateMatch,
    find_possible_duplicates,
)
from fiskal.entries.errors import (
    ClosedMonthsError,
    EntriesError,
    PossibleDuplicatesError,
)
from fiskal.entries.imported_edits import update_imported_note
from fiskal.entries.manual_entries import (
    ENTRY_TYPES,
    ManualEntrySpec,
    create_manual_entry,
    delete_manual_entry,
    is_fully_editable,
    list_editable_entries,
    update_manual_entry,
)
from fiskal.entries.recurring_templates import (
    RecurringTemplateSpec,
    create_template,
    generate_missing_months,
    list_templates,
    set_template_active,
    update_template,
)

__all__ = [
    "DUPLICATE_WINDOW_DAYS",
    "ENTRY_TYPES",
    "ClosedMonthsError",
    "DuplicateMatch",
    "EntriesError",
    "ManualEntrySpec",
    "PossibleDuplicatesError",
    "RecurringTemplateSpec",
    "create_manual_entry",
    "create_template",
    "delete_manual_entry",
    "find_possible_duplicates",
    "generate_missing_months",
    "is_fully_editable",
    "list_editable_entries",
    "list_templates",
    "set_template_active",
    "update_imported_note",
    "update_manual_entry",
    "update_template",
]
