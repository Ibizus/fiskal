# Architecture overview

Fiskal is organized into packages with clear responsibilities.

## Package responsibilities

| Package | Responsibility |
|---------|----------------|
| `domain` | Core entities, value objects, and repository interfaces. Must stay free of UI, import, and framework code. |
| `db` | SQLAlchemy declarative base, engine helpers, and session utilities. |
| `importers` | Adapters that read downloaded bank/files and map them to domain objects. Only parsing and mapping; no business logic. |
| `classification` | Rules that assign categories and cost centers to transactions. Only configurable, non-personal default rules belong here. |
| `entries` | Manual entries and recurring templates, including monthly generation and the possible-duplicate lookup. |
| `backup` | Manual backup: a consistent copy of the profile database built with the SQLite online backup API (module `backup.py`); the Settings Backup section only offers it as a download. |
| `month_close` | Closed months and the close, reopen and manual-change log (module `month_close.py`). Every service that writes transactions asks it whether a month is closed; the Month close page only calls it. |
| `reports` | Builders that aggregate domain data into report structures, including the recurring-charge report, the possible double-charge alert and their stored decisions. |
| `ui` | Streamlit pages and launch helpers. Pages contain no business logic. |
| `i18n` | Translation catalogs and lookup helpers. |

Outside `src/fiskal/`, `migrations/` holds the Alembic migrations (every schema
change needs one), `tests/` is the pytest suite, and `scripts/` holds tooling
including the personal-data guard.

## Data flow

1. Importers parse external files into `Transaction` and related domain objects.
2. Classification rules enrich transactions with categories and cost centers.
3. Reports aggregate classified transactions.
4. The UI renders reports and lets the user review and adjust data.

## Glossary and decisions

Domain terms are defined in [`GLOSSARY.md`](../GLOSSARY.md). Architecture
decisions are recorded in [`docs/adr/`](adr/).

## Local-first design

User data is stored in SQLite databases outside the repository. The exact
location is configurable per profile. See [profile-directory.md](profile-directory.md).
