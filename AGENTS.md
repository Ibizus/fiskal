# Fiskal agent guidance

This file is project-intrinsic knowledge for every coding session. It applies
to all contributors, including agent workers. Treat it as a hard contract;
escalate to the captain before changing it.

## Project overview

Fiskal is a public, local-first personal finance application written in Python,
using SQLite for persistence and Streamlit for the UI. The repository is
licensed under AGPL-3.0-or-later. **Nothing personal or private may ever be
committed.**

## Documentation and layout

[`docs/architecture.md`](docs/architecture.md) is the source of truth for the
package layout and architecture. Start at [`docs/index.md`](docs/index.md) for
the specification, roadmap, glossary ([`GLOSSARY.md`](GLOSSARY.md)), architecture
decision records ([`docs/adr/`](docs/adr/)), installation and usage.

When adding or renaming a package or doc, update [`docs/architecture.md`](docs/architecture.md)
and [`docs/index.md`](docs/index.md); never duplicate their lists here.

## How to run tests and checks

```bash
# Sync dependencies
uv sync

# Run tests with coverage
uv run pytest

# Lint and format
uv run ruff format --check
uv run ruff check

# Strict mypy on core packages
uv run mypy --strict src/fiskal/domain src/fiskal/classification src/fiskal/importers

# Run migrations on a temporary database
uv run alembic -c migrations/alembic.ini upgrade head

# Pre-commit (runs the same checks as CI)
uv run pre-commit run --all-files
```

## Captain-controlled files

The following files and directories require captain approval before changing:

- `.github/`
- `migrations/`
- `AGENTS.md`
- Seed rules and seed data (`src/fiskal/classification/seed*`,
  `src/fiskal/i18n/*.json` default keys)
- `scripts/guard_personal_data.py`

## Hard safety rules

1. **No personal or financial data in the repository.** This includes real
   account numbers, balances, transaction descriptions, bank files, loan
   details, or photographs of documents.
2. **No personal seed configuration.** Default seeds must be neutral and
   synthetic. Personal rules belong in a local profile directory outside the
   repository.
3. **No real bank files.** Do not commit CSV, XLS, XLSX, OFX, QIF, PDF, or
   image exports from real banks.
4. **Data directory is configurable and OS-specific.** It must never be a path
   relative to the repository root. Use the profile directory concept described
   in `docs/profile-directory.md`.
5. **Ask the captain when in doubt.** If you are unsure whether something counts
   as personal data, stop and ask.

## Personal data guard

CI runs `scripts/guard_personal_data.py`. It fails if:

- A data file (`*.db`, `*.csv`, `*.xls`, `*.xlsx`, and other personal formats)
  appears outside `tests/fixtures/anon/`.
- Any committed file contains a 13-19 digit number or an IBAN.

Keep the guard green. If a legitimate fixture needs an exception, discuss it
with the captain.

## Language and i18n rules

- Everything in the repository (code, comments, docs, commit messages, and PR
  text) is written in English.
- All user-facing text (category names, cost-center labels, UI strings) uses
  translation keys.
- Keys are written in neutral English.
- Spanish translations live only in `src/fiskal/i18n/es.json`. No Spanish text
  in code.
- Add keys to every supported catalog and update tests.
- Keep `src/fiskal/i18n/en.json` and `es.json` sorted alphabetically by key, in the
  same order in both. Insert new keys in their sorted position, never append;
  reorder as a pure reordering that keeps indentation and accented characters.

## Conventional commits

Use conventional commits for all changes:

- `feat:` – new feature
- `fix:` – bug fix
- `docs:` – documentation only
- `style:` – formatting, no logic change
- `refactor:` – code change that neither fixes nor adds a feature
- `test:` – adding or correcting tests
- `chore:` – tooling, dependencies, CI

## Workflow

1. Work in a feature branch, never the default branch.
2. Keep changes small and focused.
3. Ensure CI passes locally before pushing.
4. The captain reviews and merges every PR; there is no automatic merge.

## File size and complexity

A file may grow as long as it keeps a single responsibility; split it when it
starts to mix concerns. There is no numeric file-size limit and no CI check for
file size.
CI enforces ruff's McCabe `max-complexity = 12` and pylint `max-args = 8`
(both relaxed for `tests/`); see `pyproject.toml`.

## Maintaining this file

Keep this file for knowledge useful to almost every future agent session in this project.
Do not repeat what the codebase already shows; point to the authoritative file or command instead.
Prefer rewriting or pruning existing entries over appending new ones.
When updating this file, preserve this bar for all agents and keep entries concise.
