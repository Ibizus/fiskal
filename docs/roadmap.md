# Roadmap

This roadmap reflects the settled product design for Fiskal. The core comes
first; optional modules follow. Items are listed in rough execution order.

## Core scope (v1)

The v1 core is: import bank statements, classify them, validate the queue,
keep transactions, and report by category and cost center.

1. Design docs, fuel removal, CI fixes.
2. Core data model (accounts, imports, transactions, categories, cost centers,
   rules, recurring templates), with money as integer minor units plus currency
   code.
3. Synthetic statement generator: produce test fixtures from a structural
   description of the bank format, never from a real bank file.
4. Openbank importer: HTML-table `.xls` parser, idempotency, balance
   continuity, card-number masking, normalization, duplicate detection. A
   second adapter, the Revolut CSV importer, is done.
5. Internal transfer pairing: propose and confirm counterpart transactions
   between the user's own accounts, so merged views do not double count
   transfers.
6. Classification engine and neutral seed rules.
7. Validation queue: confirm or correct the proposed category and cost
   center, create a rule from a correction, show the history-based suggestion,
   confirm or reject internal-transfer pair proposals, and attribute a holder
   (person). Guided bulk history import mode: the Validate page has a by-concept
   view that groups pending movements by normalized description and validates
   a group in one block, optionally creating a rule, with undo. Follow-up: a
   full transaction editor.
   Settings page: cost centers, categories, rules and the interface language
   are configurable from the interface. Follow-ups: detector thresholds,
   accounts editing.
8. Transactions page with filters (account, type, status, category, cost
   center, fixed or variable, income source, an operation-date range with
   month and year shortcuts, and text search; account, category and cost
   center accept several values at once), manual entries (create, full
   edit, delete after confirmation) and recurring templates managed from
   Settings (create, edit, deactivate, reactivate; generated monthly
   movements are caught up idempotently when the app opens). The page shows
   totals (number of movements, income, refunds, expenses and balance) for the
   whole filtered result. Cost centers and categories have an optional
   description editable in Settings.
   Follow-ups: CSV export, applying the same filters to the reports once they
   exist, per-language names for items the owner creates, subcategories,
   variable-amount templates, automatic duplicate detection between templates
   and bank movements, the full transaction editor for imported rows, month
   close and reports.
9. Reports and proration (cash view vs real-cost view). The yearly summary,
   the cost-center view and the income view are done, with the Transactions
   filters and CSV export, plus a cash versus real-cost selector and proration
   for the first two. Proration is per category by default, anchored to the
   payment month or to the calendar year of the payment. The
   recurring-charge report belongs to task 10, not here.
10. Month close, recurring-charge detector and manual backup. Month close is
    done (closed months, reopen log, enforcement in import, reclassification
    and pairing, acknowledged manual changes), the manual backup (a download
    from Settings) and the recurring-charge detector with its report page
    (confirm and dismiss stored), its configurable thresholds in Settings, its
    notices (page and Home) and the possible double-charge alert (dismissals
    stored) are done.
11. User documentation and usability test. The task-based user guide (English
    and Spanish) and the usability test script are done; running the test and
    acting on its findings come next.

## Optional modules (after the core)

These depend on the core but are not part of it.

- **Mortgage / loan schedules**: paste or upload an amortization schedule;
  split each loan settlement into interest and capital.
- **Rental and tax report**: country-specific tax rules and a report for the
  tax adviser. Per-property views come from the Transactions filters (a cost
  center plus a period); no ownership shares are kept anywhere.

## Later items

- Pluggable AI classifier layer for the validation queue.
- Generic bank-file column mapping.
- More banks and countries.
- Installable executable or installer packaging.
- Onboarding wizard.
- Application-level encrypted backup.
- Optional login and remote access. Remote access is a scalability horizon,
  not a priority: the app keeps a configurable listen address and makes no
  localhost-only assumption.

## Explicitly out of scope

- Fuel tracking as a product feature. Fuel is an ordinary expense category;
  per-vehicle fuel logs, EUR/km and l/100 km belong to a separate future
  project.
- Country tax rules in the core; the optional rental and tax module covers
  them.
- Ownership percentages per cost center and cost center groups: discarded,
  because the owner's accounts already hold the full amounts and the
  Transactions filters cover grouping and personal tax-style views.
- Cross-currency conversion in v1.
- Application-level encryption in v1.
- Deviation alerts and manual budget caps in v1.
- Importing the user's previous spreadsheet history; it is used only to
  compare totals of a closed year.
