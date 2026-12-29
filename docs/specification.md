# Fiskal specification

Fiskal is a free, local-first personal finance application. It imports downloaded
bank statements, classifies transactions automatically, asks for manual validation
only for the rest, and turns the result into reports per cost center.

This document is generic by design: it contains no personal data, and every
personal choice (cost centers, rules, account identifiers) lives in a local
profile outside the repository.

## Goals

Fiskal answers three kinds of questions in its core:

1. **Where did the money go?** A classified list of income, expenses, savings
   and internal transfers, grouped by category and cost center.
2. **What is the real monthly cost?** Annual charges are spread over the months
   they cover, while the cash view keeps them on the date they were paid.
3. **Which charges keep repeating?** A recurring-charge detector surfaces
   subscriptions, utilities and other periodic payments.

Principles:

- Free, local and private. No bank credentials, no public hosting, no data
  leaving the machine.
- Maintainable for years with few moving parts.
- Scales by adding rows (new accounts, categories, rules), never columns or
  code.
- Generic: nothing in the code or the repository is specific to one household.
  A household is a profile.
- English in the repository; every user-facing string (categories, cost centers,
  UI) comes from a translation catalog. English and Spanish ship from day one.

## Core scope

The v1 core is limited to:

- importing downloaded bank statements (supported formats: Openbank and Revolut),
- classifying transactions with deterministic rules and history,
- reviewing them in a validation queue,
- maintaining transactions, manual entries and recurring templates, and
- reporting an annual matrix by category and month plus a cost-center view with
  cash and real-cost selectors.

Optional modules described as future work are listed in the
[Roadmap](roadmap.md).

## Stack and architecture

Python, SQLite and Streamlit, all local, no external services in v1.

| Piece | Choice | Reason |
| --- | --- | --- |
| Language | Python 3.12+, `uv` for dependencies | Data ecosystem |
| Database | SQLite, one file per profile | No server; backup is a downloaded copy of the file |
| Data access | SQLAlchemy 2 + Alembic migrations | Evolvable schema without losing data |
| UI | Streamlit | Validation queue, editable tables and charts with little code |
| Tests | pytest with synthetic fixtures | Every importer and rule has a test |

Modules, as independent packages talking through interfaces:

- `importers/`: an `Importer` interface returning raw transactions. Adding a bank
  means adding one class.
- `classification/`: a `Classifier` cascade (rules, history, and later AI).
- `domain/`: model and logic (proration, recurring templates, recurring-charge
  detection).
- `reports/`: reusable aggregate queries shared by the UI and exports.
- `ui/`: Streamlit pages with no business logic, so the UI can be replaced or
  packaged without touching the rest.

The data directory is configurable per operating system and never relative to
this repository. See [profile-directory.md](profile-directory.md).

## Phase 0: repository, CI and agent rules

The repository and CI are the safety net that lets agent-authored PRs be
accepted without reviewing every line. The repository is public and licensed
under AGPL-3.0-or-later, so nothing personal may ever enter it.

- Protected `main`: no direct pushes, PR required, green CI, branch up to date.
  Merging is always a manual decision.
- `pyproject.toml` + `uv.lock`, pinned Python version, `AGENTS.md` with
  conventions, `pre-commit` running the same checks as CI.
- Strict `.gitignore` for databases, spreadsheets, CSV files and the data
  directory, except `tests/fixtures/anon/`.

CI on every PR: format and lint (ruff), strict type checks on the core
packages, tests with a coverage floor, migration check (applies on an empty
database; no model change without a migration), personal-data guard (fails on
data files outside the anonymized fixtures folder, or on any 13-19 digit number
or IBAN), secret scan (gitleaks), dependency audit (pip-audit), and a headless
Streamlit smoke test of every page.

Rules for agent PRs: one task per small PR with the template filled; new logic
ships with tests; protected paths (`.github/`, migrations, `AGENTS.md`, seed
rules, the guard script) require captain approval via `CODEOWNERS`; conventional
commits.

## Data model

Each transaction carries three independent labels: **type** (its effect),
**cost center** (who or what it belongs to) and **category** (what type of
movement it is). A cost center answers "who or what does this belong to?" —
the household, each rented flat, a business, a car. A category answers "what
type of movement is it?" — rent, electricity, groceries.

Every transaction has exactly one cost center and exactly one category. There
are no splits across several cost centers: a mixed purchase goes whole to the
main cost center. Fixed or variable belongs only to the category and cannot be
overridden per cost center; if the same type of spending must be fixed in one
place and variable in another, the owner creates two categories. Categories are
shared by all cost centers, and the cross of both gives the analysis, for
example *Household* with *Electricity*. The neutral seed ships only the
*Personal* and *Household* cost centers and no *Work* cost center; every other
one is created by the owner.

Ownership percentages per cost center and cost center groups were discarded:
the owner's accounts already hold the full amounts, and grouping or personal
tax-style views come from the Transactions filters (for example, all income
from rentals in a given year). Neither is planned.

Both cost centers and categories carry an optional free-text `description` the
owner edits in Settings. Default items resolve their description through the
translation catalog while the row has none of its own; an owner-written
description takes precedence. Names and descriptions the owner writes are not
translated.

Amounts are stored as integer minor units (for example cents) together with an
ISO currency code per transaction. Calculations such as proration use integer
arithmetic with a deterministic distribution of the remainder, while
percentages and rates are converted back to integer minor units through an
explicit rounding rule. There is no cross-currency conversion in v1: one
profile uses one currency.

| Type | Counts as expense/income | Example |
| --- | --- | --- |
| `expense` | Yes | Groceries, utilities |
| `income` | Yes | Salary, rent received |
| `savings_investment` | No, separate block | Brokerage transfer, savings pots |
| `internal_transfer` | No (neutral) | Moving money between own accounts |
| `refund` | Subtracts from the expense category | A friend pays back a shared dinner |

Main tables (field names match the v1 schema):

- **accounts**: id, `name` (display name), `currency_code`, optional
  `default_cost_center_id`, optional `account_hint` (at most four characters),
  `is_active`, `is_cash` (an account without bank import, used for manual
  entries; it is excluded from balances and balance continuity checks). An
  account has one or more holders through the `account_holders` link table.
- **persons**: id, `name`. A lightweight holder entity; holders are never
  seeded and each profile creates its own.
- **account_holders**: `account_id` + `person_id` composite key linking an
  account to its holders.
- **imports**: id, `account_id`, `file_name`, `file_hash`, `imported_at`,
  `rows_read`, `new_count`, `duplicate_count`, `first_transaction_date`,
  `last_transaction_date`, `continuity_ok`.
- **transactions**: id, `account_id`, `import_id`, `operation_date`,
  `value_date`, `original_description`, `normalized_description`,
  `counterparty`, `amount_minor`, `balance_minor`, `currency_code`, `type`,
  `imported_type` (the movement kind the bank importer already knew, when it
  knew one; `NULL` for manual entries, recurring templates and rows imported
  before the column existed), `cost_center_id`, `category_id`, optional `person_id` (the attributed holder;
  `NULL` means the transaction is not personal), `origin` (rule / history / manual /
  template; only meaningful once `category_id` is set — an empty `category_id`
  means unclassified regardless of `origin`, so classification code keys off
  `category_id`, never `origin`), `status` (pending / validated), optional proration period
  (`proration_start_date` and `proration_end_date`), `note`, `is_manual`,
  `identity_key` (unique per account), optional `rule_id` (the rule that
  classified it, when a rule did), `validated_by_rule` (audit marker for a
  transaction a user rule validated automatically; see the classification
  pipeline), optional `recurring_template_id` (the template that generated a
  manual-like entry).
- **cost_centers**: id, `name_key`, optional `custom_name`, optional
  `description`, `is_active`, `attributes`. A legacy nullable `group_label`
  column stays in the v1 schema for compatibility; cost center groups are not
  a feature and are not planned.
- **categories**: id, `name_key`, optional `custom_name`, optional `description`, `kind` (income or
  expense), `nature` (fixed / variable), optional `income_source` (work /
  benefit / rental / other; only meaningful for income categories),
  `default_proration_months`, `proration_anchor` (payment month or calendar
  year), `is_active`.
- **rules**: id, priority, condition on the normalized description
  ("contains" by default, optional regex advanced mode), optional amount range,
  optional day-of-month range, type, cost center, category, optional person,
  active flag, created from (seed / user), hit count, last hit.
- **recurring_templates**: a rule that generates one transaction per month for
  movements that never pass through the bank. Fields: account, description,
  amount, type, category, cost center, day of the month, start month and an
  optional end month, active flag. Generated transactions are created already
  validated, behave like manual entries and point back to their template
  through `transactions.recurring_template_id`.
- **recurring_template_months**: `template_id` + `month` composite key; one row
  per month a template has generated, kept even if the generated transaction is
  later edited or deleted.

Cost centers, categories and rules are data, not code. The repository
ships a neutral default seed; a household's real configuration lives in its
local profile. All display text is a translation key.

## Importers

Every importer is idempotent: loading the same file, or overlapping periods,
duplicates nothing.

### Bank statement (Openbank)

The Openbank export is an HTML table saved with an `.xls` extension, encoded in
`iso-8859-1`, with ten physical columns of which five are always-empty spacer
columns. The logical columns are operation date, value date, description,
amount and balance. Ten header rows precede the column titles; row indexes are
detected by content, not hard-coded.

- Parsing: sniff the container by magic bytes, then parse the table with the
  standard library's HTML parser (`html.parser`); `xlrd` and `read_excel`
  cannot open this format. pandas is not a runtime dependency and is used only
  by tests, if at all.
- Dates: `dd/mm/yyyy` as text.
- Amounts: text with comma decimals, dot thousands, leading minus for expenses,
  no currency symbol.
- Ordering: newest first.
- Account selection: the importer reads the account code from the statement
  header, proposes the account, stores only the last four digits as an account
  hint, and asks the user to confirm. Full account numbers and IBANs are never
  stored.
- Descriptions: space-padded to 100 characters and truncated at 100 characters.
  Rows that reach the truncation limit are flagged.
- Unique key: for Openbank, a hash of (operation date, value date, description,
  amount, balance) plus an occurrence counter for identical rows inside one
  file. Each importer declares how it identifies a transaction; when the bank
  provides its own identifier, that identifier is used. Identity is always
  scoped to the account, so identical rows in two different accounts are never
  treated as duplicates.
- Continuity: sort chronologically per account and verify
  `previous balance + amount = balance`; show a warning for gaps or
  inconsistent overlaps.
- Masking: replace any 13-19 digit card number with its last four digits before
  data leaves the importer. Full IBANs and account numbers are never stored.
- Normalization: recognize the operation kind by prefix and extract the
  counterparty (card purchase, direct debit, transfer, instant payment, cash
  withdrawal, loan settlement, social security). Rules match only normalized
  fields, never raw text, and never depend on the end of a description because
  banks truncate it.
- Duplicate handling: a transaction that reappears in an overlapping import with a
  slightly different description text is treated as a duplicate when account,
  date, amount and balance match. The import summary reports the text
  difference as structured fields (the stored and the incoming description,
  both already masked); nothing is created or modified, and neither text is
  written to logs or error messages.

### Bank statement (Revolut)

The Revolut statement is the CSV that Revolut's website produces when "Excel"
is chosen for a period: UTF-8 without a byte-order mark, comma separated, dot
decimal, with a Spanish header row (`Tipo`, `Producto`, `Fecha de inicio`,
`Fecha de finalización`, `Descripción`, `Importe`, `Comisión`, `Divisa`,
`State`, `Saldo`).

- Parsing: decode as UTF-8 and parse with the standard library's `csv` module;
  an unrecognized header (for example an English export) is rejected, never
  misparsed.
- Dates: `YYYY-MM-DD HH:MM:SS`. Rows are not sorted by date; the running
  balance is consistent only when rows are ordered by the end date, so the end
  date (`Fecha de finalización`) is the booking date and becomes
  `operation_date`. The start date (`Fecha de inicio`) is kept as `value_date`.
- Amounts: signed dot-decimal text (`-45.60`), parsed to integer minor units.
  `Comisión` is an extra cost folded into the row's amount
  (`amount = importe - comisión`), so the movement keeps a single cash-effective
  amount and the running balance keeps chaining.
- Ordering: the file order is arbitrary; rows are emitted in booking date order,
  newest first. Rows booked in the same second are ordered by chaining their
  running balance.
- Account selection: the statement has no account identifier, so the account
  hint is `None` and the user picks the account. Identity uses the same fields
  as Openbank (operation date, value date, masked description, amount, balance)
  plus the in-file occurrence counter, which is order-independent.
- Movement kinds: `Pago con tarjeta` and `Cajero` are expenses, `Transferir`
  keeps its sign, `Recargas` stays a positive inflow so the internal-transfer
  pairing proposes it against the card charge in the other account, and
  `Reembolso de tarjeta` is marked `refund` so it nets against its category. A
  top-up is an internal transfer only once its pair is confirmed; until then it
  is income. A top-up with a non-zero fee may not pair automatically, because
  the folded amount differs from the card charge.
  Only a card refund pins a kind; every other `Tipo` leaves it unset, so
  internal-transfer pairing stays the only way to mark a transfer. The pinned
  kind is kept in `imported_type`, and the resets that undo a classification
  restore it instead of guessing from the amount sign.
  An unknown `Tipo` is reported and the row is skipped, never guessed.
- Unobserved values: a row whose `Divisa` is not `EUR` rejects the file (accounts
  are single-currency), and so does choosing an account in another currency; a
  row whose `State` is not `COMPLETADO` or whose `Producto` is not `Actual` is
  skipped and reported rather than imported silently.

### Import summary

After reading any file the importer reports:

- first and last transaction date,
- total line count,
- how many rows are new and how many were already loaded,
- how many of the new rows have a proposed internal-transfer counterpart in
  another account,
- how many rows were skipped as unsupported, and why, and
- a balance-continuity warning when the check fails.

An alert is raised when the file adds no new transaction, which catches wrong
uploads and downloads with unexpected dates.

### Import revert

An import can be reverted as a whole, even when some of its movements are
validated or paired as internal transfers, as long as none of its movements, nor
the partner of a pair, is in a closed month. Before anything is deleted the
interface shows how many movements will be removed, how many are validated and
how many are paired, and asks for an explicit confirmation; no import is
preselected. A partner kept in another import loses its pair and returns to the
pending queue, unclassified; its type is restored from `imported_type` when the
bank had provided one, and otherwise from the amount sign. Rules created from
validations stay. Rejected pair
decisions involving the removed transactions are deleted with it. The revert is
atomic: it happens completely or not at all.

Single transactions can also be deleted, with a confirmation. Data imported from the bank (dates, amount,
description, balance) is never edited; only classification and note are
editable. Manual entries are fully editable.

## Classification pipeline

A cascade where each layer only receives what the previous one did not resolve,
and every manual correction can become a rule. Target: after the history is
loaded, under 5% of a month's transactions reach the manual queue.

1. Normalization (in the importer).
2. Internal transfer pairing: immediately after import, the core proposes the
   matching counterpart transaction in another account of the profile for
   confirmation. A candidate must be in a different account, have the opposite
   amount, share the same currency and fall within a configurable value-date
   window (default a few days). Several plausible candidates are returned
   ranked deterministically; the core never picks one silently. Confirming a
   proposal links both sides and marks them as `internal_transfer` so merged
   views do not double count them; rejecting remembers the decision; undoing a
   confirmed pair restores both sides to unclassified/pending and gives each
   leg back its `imported_type` (or the amount-sign default when the bank
   provided none). Pairing cannot
   be confirmed or undone when either side was validated by hand, and
   hand-validated transactions are never proposed. Full account numbers are never stored.
3. Deterministic rules by priority: first match assigns type, cost center,
   category and optionally a holder. A match by a rule the owner created also
   validates the transaction automatically (`status` validated, `origin` rule,
   `validated_by_rule` set, `rule_id` kept as the audit trail), both when a
   statement is imported and, when such a rule is created or edited, for the
   transactions already pending. A match by a seed rule only preselects the
   classification and the transaction stays in the queue. A transaction in an
   open internal-transfer proposal is classified but not validated. Conditions: "contains" on the normalized description/counterparty,
   optional amount range, optional day-of-month range. Regular expressions are
   an optional advanced mode. A rule matches only movements of its own
   direction, derived from its type: expenses match outflows (negative
   amounts), income and refunds match inflows (zero or positive amounts), and
   savings and investments have no direction restriction. Amount bounds only
   narrow a match further.
4. History: if the same normalized counterparty was always validated one way,
   propose it; if it had several, queue it with the most frequent one
   preselected. History only learns between movements of the same direction, by
   the sign of the amount: inflows (zero or positive) from inflows, outflows
   from outflows. With no history in its direction a movement stays
   unclassified. History never overwrites an `imported_type`: a movement that
   has one only takes outcomes of that same type.
5. AI (optional module, v2): a `Classifier` implementation that suggests with a
   confidence level and never validates by itself. The history layer and seed
   rules likewise only preselect; only user rules validate. It sends only the normalized
   concept, amount and date.
6. Account default cost center: the last classification layer before the
   validation queue. It only fills the cost center, and only when no earlier
   layer (rules, history, optional AI suggestion) has already set one; it never
   sets type or category and never overrides an earlier layer. The transaction
   still goes through the validation queue with that cost center preselected.
7. Validation queue: validate (a single action that accepts the fields as
   shown, whether or not they were changed); on correction the app offers
   "create rule" with an editable proposed pattern. Creating the rule validates
   the corrected transaction by hand and then every other pending transaction
   the rule matches; the app reports how many. When the chosen type does not
   match the transaction's direction, the transaction is validated but no rule
   is created, and the app says so. By-concept groups behave the same way.

Cross-cutting business rules:

- **Rule precedence**: rules created from the validation queue always beat seed
  rules. Within each group, an editable numeric priority decides; first match
  wins. The rule editor warns when a new rule collides with another; two rules
  of opposite directions never collide.
- **Correcting a classified transaction**: correcting a transaction that a rule
  classified offers a new, more specific rule above it. A rule is never
  modified silently. Rule changes reclassify pending transactions and the
  transactions a user rule validated automatically (they follow the rule: they
  return to the queue when it no longer matches, except that a transaction the
  rule had already validated is kept when only the rule's direction excludes
  it); transactions validated by
  hand never change on their own. The owner can reclassify any validated,
  unpaired transaction in an open month after confirming a warning. That changes
  only that transaction, which becomes a manual classification: no rule is
  created or edited and no other transaction is reclassified. The history layer
  reads the new classification the next time it classifies or suggests. A
  hand-set holder stays manual and a holder
  set by a rule stays rule-owned. The owner can filter the transactions a rule
  validated, correct one (it then sticks as a manual classification) or send it
  back to the queue. An explicit bulk action with a preview can reapply rules
  to validated history. Rule-validated transactions do not feed history
  suggestions, do not need special handling when their import is reverted, and can still be paired as
  internal transfers.
- **Refunds**: an incoming transfer from a person with no rule of its own is a
  refund that nets against its category in the month it arrives. It is not
  linked to the original expense.
- **Proration**: a category can define a default number of proration months;
  the period can also be edited per transaction. The default period starts in
  the payment month, or, per category, at the start of the calendar year of
  the payment, so an annual cost paid mid-year stays inside its natural year
  for accounting. In both cases the period still spans the category's default
  number of months; only its start moves. A movement with its own proration
  period keeps that period unchanged. A prorated transaction is spread evenly
  across months in the real-cost view and shown whole on its date in the cash
  view.
- **Recurring templates**: generated on the configured day each month, for
  example a meal-voucher income and its matching expense. Generation happens
  once per browser session when the app opens, and right after a template is
  created, edited or reactivated; it catches up every missing month since the
  template's start month, never creating the same month twice. Generated months
  are recorded in `recurring_template_months`, so a generated entry that is
  deleted or moved to another date is never recreated. The transaction date is
  the configured day, clamped to the last day of shorter months. Editing a
  template changes only future months; deactivating stops generation but keeps
  the history. Manual entries and templates must use the amount sign of their
  type: expenses negative, income and refunds positive, savings either way.
- **Recurring-charge detector**: groups by normalized counterparty and detects
  periodic charges with a stable amount. Defaults: at least 3 occurrences at a
  monthly or quarterly interval with amount within 10%, or at least 2 if annual.
  It only proposes; confirmation or dismissal is stored. Thresholds are
  configurable. A new recurrence or an amount increase raises a notice.

## Accounts

Account is a first-class entity from day one: every import and transaction
belongs to an account, and balance continuity is checked per account. The
default view of Overview, Reports, Transactions and Validate merges all accounts
of the profile, with a filter to show one or several accounts. Every import
names its account. When the statement carries an account code, the importer
proposes the account from it, storing only the last four digits as a hint and
never the full number, and the user confirms; otherwise the user picks it.
Automatic pairing of both sides of an internal transfer between the user's own
accounts is part of the core, scheduled right after the importer, so merged
views do not double count transfers.

A cash account (``is_cash``) has no bank import. It exists for manual entries
and recurring templates, and it is excluded from balances and balance
continuity checks. The Import page never offers a cash account for a
statement. Cash is counted once: the bank cash withdrawal is the expense
(Miscellaneous by default, or savings if the user chooses), so expense
movements in a cash account are informational and not added to spending totals.
Cash-account income counts as income.

## Holders and income

A holder is a lightweight person entity. An account has one or more holders,
linked through `account_holders`. A transaction can optionally be attributed to
a holder (`person_id`); the attribution can be set on any transaction but is
used only for income reporting at first. There is no automatic default from the
account's holders, and an unattributed transaction is not personal (gifts,
shared rental, refunds). A rule action can assign the person.

Only work (including benefits) and rental are income. Income is not everything
that enters an account. Earned income is work plus benefits (salary, bonus,
unemployment, paternity) plus rental; the headline figures are labor income
(work plus benefits), rental income and total earned income. Gifts and one-off
inflows are shown separately as other inflows and are not income: they count in
the cash balance but never in earned income. Shared-dinner transfers are
refunds, netted against their category.

This is implemented as an optional income source attribute on income categories
(work, benefit, rental, other). The neutral seed splits the single income
category into work, benefit, rental and other categories. Splitting rental income by
property share was discarded: the owner's accounts hold the full amounts and the
Transactions filters cover the need.

## Screens

Six Streamlit pages in the core:

1. **Import**: select or confirm the account; choose the bank; upload files;
   summary of rows read, new, duplicated, date range, skipped rows,
   balance-continuity warning and queue size.
2. **Validate**: pending queue with preselected suggestion; default view merges
   all accounts, with a filter for one or several accounts; inline editing of
   type, cost center, category, proration period and note; validate,
   validate selected, create rule.
3. **Transactions**: filterable table; manual entries (create, full edit,
   delete after confirmation); default view merges all accounts, with a filter
   for one or several accounts. Further filters: type, status, category, cost
   center, fixed or variable (from the category), income source (from the
   category) and text. Account, category and cost center accept several values
   at once (OR inside one filter, AND across filters), and an operation-date
   range with this-month, last-month, this-year and last-year shortcuts.
   Totals for the whole filtered result — number of movements, income,
   refunds, expenses and balance — are shown above the table. Expenses are
   gross here (expense movements only, not reduced by refunds), so income,
   refunds and expenses add up to the balance; reports still net refunds
   against expenses. These totals show the filtered movements as they are,
   including cash-account expenses.
   Unclassified movements match only while the category and cost center
   filters are empty. Full editing and deletion apply only to manual and
   template-generated rows; imported bank data stays immutable (ADR 0007).
4. **Overview**: current month against the 12-month average; default view merges
   all accounts, with a filter for one or several accounts; fixed and variable
   spending; savings; active notices; newly detected recurrences.
5. **Reports**: annual matrix by category and month, cost-center view, income
   view, cash versus real-cost selector; default view merges all accounts,
   with a filter for one or several accounts.
6. **Settings**: rules, cost centers, categories, recurring templates,
   accounts, language. Implemented so far: cost centers (create, rename,
   deactivate, reactivate, delete while unused), categories (kind, fixed or
   variable, income source, default proration months, proration anchor,
   delete while unused), rules (list, edit, deactivate, reactivate, delete;
   changes reclassify only pending movements),
   recurring templates (create, edit, deactivate, reactivate; never delete)
   and the interface language. Language is stored in a `profile_settings`
   key-value table of the profile database and applied to every page; it
   defaults to English when unset. User-created items store a plain
   `custom_name`; default items keep a translation key and an optional
   `custom_name` that wins when present. Items in use by movements, rules or
   templates (and cost centers set as an account default) cannot be deleted
   until those references change, nor deactivated while an active rule or an
   active account's default assigns them; an unused default item can be
   deleted and seeding does not re-create it. Accounts editing and detector
   thresholds remain to be built.

## Reports

All reports are queries over `transactions`; none stores its own totals.

- Yearly summary (category by month plus total, with savings and investments in
  a separate block), in cash and real-cost views.
- Cost-center view: income, expenses and balance for a cost center, with cash
  and real-cost selectors.
- Income view: income per holder, shared or unattributed income and the total;
  labor income (work plus benefits), rental income, total earned income, and
  other inflows (which are not income), all in integer minor units.
- Recurring charges with last increase.

The yearly summary and the cost-center view share one cash versus real-cost
selector and reuse the Transactions filters (account, category and cost center,
each optional and multi-valued), plus a year for the yearly summary and a period
for the cost-center view. The income view reuses the same filters and year,
places every movement on its operation date and has no view selector. Cash
view places every movement on its operation date. Real-cost view spreads a prorated movement evenly across the calendar
months from its proration start month through its end month inclusive, using
integer arithmetic with the remainder distributed to the earliest months so the
months always add back to the exact amount (ADR 0001). A movement without a
period but whose category has a default number of proration months is spread
over that many months starting on its operation month by default; a category
can instead anchor the default spread to the calendar year, so the period
starts in January of the payment's year. A movement with no period and no
default stays whole on its date in both views.

The reports count manual entries and template-generated entries as real
spending, and exclude internal transfers, unclassified and pending rows, and
expense movements of cash accounts (the bank withdrawal already counts),
reporting how many movements were left out and
why. Refunds net against their category. Movements in more than one currency are
never added together; each currency is reported separately. All three
implemented reports can be downloaded as CSV with English headers, plain
decimal amounts and the currency in its own column.

The **Recurring charges** report is implemented: it lists the detector's
proposals and the confirmed recurring charges with the date and amount of the
last increase. Each proposal also lists every charge date (with the amounts when
they differ). The amount tolerance and the minimum occurrences are profile
settings (defaults 10%, 3 and 2 for yearly) edited in Settings and validated
in the domain layer. Notices are implemented: pending proposals show on the
page and as a Home alert, and an increase of a confirmed charge shows until
acknowledged (stored in `profile_settings`, no new table). The
detector considers only expense movements and leaves out internal transfers and
movements generated from recurring templates. Confirmations and dismissals are
stored per entry and currency in `recurring_charge_decisions` (the entry is the
normalized counterparty plus the long numbers of the description, words of at
least six digits such as a loan or contract number; dates, short numbers and
the amount are never part of it) and are allowed on closed months. A
description whose long number changes on every charge is not detected as
recurring.

The **possible double-charge alert** is implemented on the same page: expense
movements with the same normalized description and exactly the same amount in
the same account at most 3 days apart are listed, each with its movements, so
the user can check for a double charge. It only proposes; dismissals are stored
per account, description, calendar month of the first movement and amount in
`double_charge_dismissals` and are allowed on closed months.

Deviation alerts and manual budget caps are deferred to a later version; they
are a query layer on top and require no model change.

## Closed month

A month can be closed by hand once the review is done. In a closed month
nothing can be imported or reclassified until the month is explicitly reopened,
and the reopening is recorded. The month-close task must also guard internal
transfer pairing: transactions in a closed month are not proposed, and pairs
that touch a closed month cannot be confirmed or undone.

A month is the calendar month of the transaction's operation date. It can be
closed only when it has movements and none of them is pending. Closing and
reopening are both stored in an event log that the Month close page shows.

Undoing a confirmed by-concept group is refused as a whole while any of its
movements, including those its rule validated automatically, is in a closed
month. Returning single rows of a group is refused as a whole when any of the
chosen rows is in a closed month. Manual entries and
recurring templates may still change a closed month, but only with an explicit
acknowledgement naming every closed month the operation affects; each such
operation is recorded once in the same event log. The automatic template
generation at start-up has nobody to confirm, so it skips closed months and
fills them after reopening.

## Bulk history import

Importing years of history is a guided mode: transactions are grouped by
normalized description and validated in blocks, so one correction classifies
every occurrence and feeds the rule dictionary. Bulk import must handle
thousands of rows. The mode is an alternative view of the Validate page.

- **Grouping.** Pending, unpaired transactions are grouped in the database by
  the stored normalized description (the text rules match against), with income
  (amount zero or positive) and expenses in separate groups. A description that
  appears once stays in the normal queue. Groups are paginated and ordered from
  most rows to fewest. Rows in an open internal-transfer proposal are excluded
  so a block never validates a transfer leg as income or expense. The top of the
  page shows the pending count and the percentage classified.
- **Confirm.** One decision (type, category, cost center, optional person) is
  applied to every pending row of the group in a single database transaction.
  The type is preselected from the rows' `imported_type` when the bank provided
  a single kind for the group (rows without one are ignored), and otherwise from
  the group's side of the books; the owner can change it.
  By default an owner rule is created from the same decision, with the
  normalized description as an editable ``contains`` pattern (it must stay part
  of the description) and an amount bound that keeps it on the group's side of
  the books, as its type's direction also does. The rule sets category and cost
  center but never a person. The group's
  rows are then validated by that rule, as any owner rule validates the rows it
  matches, so they follow later edits of the rule. When the group sets a person
  (a manual attribution that survives reclassification), its rows are validated
  by hand instead and the rule still applies to other and future rows, which
  arrive without a person.
  The rule is applied through the existing rule path, so it also validates
  other pending rows it matches. Unchecking it validates the group's rows by
  hand (manual classifications) without a rule. Before applying, a write-free
  preview shows how many rows the confirmation affects, including the other
  rows the rule would validate.
- **Spread warning.** Amounts never split a group. When the largest absolute
  amount is at least ``WIDE_SPREAD_FACTOR`` (3) times the smallest, the group
  warns that a rule is not recommended; the rule option stays checked by
  default and the owner decides.
- **Undo.** Each confirmation is recorded as a guided action and its rows point
  to it. Undoing returns the rows still in the state the action left (validated,
  and manual or still validated by the action's rule) to pending as manual rows,
  keeping their classification as a preselection, and
  deactivates the rule the action created. Rows changed afterwards are left
  untouched. Returning single rows leaves the rule alone. This is not a
  transaction editor.

## Privacy and security

Data never leaves the user's machine in v1.

- No bank credentials and no bank connection: only files downloaded by hand.
- Card numbers masked before saving; full IBANs and account numbers are never
  stored.
- The database, statements and real fixtures stay out of the repository. Tests
  use synthetic data only.
- Backup: manual action in Settings that downloads a consistent copy of the
  database file through the browser. Browsers usually save it in the
  Downloads folder without asking, so the page names the file.
  Application-level encryption is deferred.
- The profile (real cost centers, seed rules, account identifiers) is a local
  directory outside the repository.

## Core acceptance criteria

- [ ] A real Openbank file imports correctly, with correct dates, amounts and
      balances.
- [ ] A real Revolut CSV (Excel export) imports correctly, with correct dates,
      amounts, fees and movement kinds, and top-ups feed internal-transfer
      pairing.
- [ ] Re-importing the same or an overlapping file creates zero duplicates; a
      differing description only warns.
- [ ] The import summary reports first and last date, total lines, new and
      duplicate counts, and raises an alert when no transaction is new.
- [ ] The continuity check detects a deliberate gap in a fixture.
- [ ] No full card number is ever stored in the database, logs or error
      messages.
- [ ] Creating a rule from the validation queue classifies the same concept
      automatically on the next import, and user rules beat seed rules.
- [ ] A closed month rejects import and reclassification until explicitly
      reopened.
- [ ] An annual insurance charge with a 12-month period appears whole in the
      cash view and spread in the real-cost view.
- [ ] The annual summary reproduces a closed year from the user's previous
      spreadsheet, except differences explained by the new model.
- [ ] After validating the history, a new month leaves under 5% of its
      transactions in the queue.
- [ ] The recurring-charge detector flags a planted recurrence.
- [ ] Automated tests cover the importer, proration, rule precedence and
      normalization.
- [ ] Documentation lets a new user install, load a statement and finish a
      monthly review without help.
