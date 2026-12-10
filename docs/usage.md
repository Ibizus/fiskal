# Usage

## Run the test suite

```bash
uv run pytest
```

## Start the Streamlit UI

```bash
uv run streamlit run src/fiskal/ui/launcher.py
```

Then open the URL printed by Streamlit in your browser.

The launcher opens **Home** and the sidebar lists it first, followed by the
six working pages.

- **Home** — the number of pending movements, the date of the last import, a
  small alert when recurring charges are pending review (see *Recurring
  charges* below) and links to the other pages. The full overview comes later with the reports.

The working pages:

- **Import** — create holders and accounts under **Accounts and holders**
  (an account needs a name and a three-letter currency; the last four digits
  of the account number and its holders are optional, and *Cash account (no
  bank import)* marks an account that never receives a statement), then pick
  an account (with its last-four-digit hint), upload an Openbank statement,
  review the import summary, and revert a whole import. Adding a holder or an
  account confirms with a message, or shows the error. Messages after an
  action stay on screen until your next click.
- **Validate** — internal-transfer pair proposals come first and can be
  confirmed or rejected; both sides of an open proposal stay out of the queue
  until it is decided. Then work through the pending queue, shown 25 movements
  at a time. Each transaction shows the proposed type, category, cost center
  and optional holder. The single **Validate** button accepts the fields as
  shown, whether you changed them or not (hover the button for help). A
  category must be chosen when none was proposed. Tick **Create rule from this
  correction** to also create a ``contains`` rule whose pattern you can edit:
  it validates the other pending movements that match, and the page reports how
  many. The history-based suggestion is preselected.

  The top of the page shows how many movements are still pending and the
  percentage already classified. A **View** selector switches between the queue
  above and the guided **By concept** view, meant for classifying years of
  imported history in blocks (see below).
- **Transactions** — list transactions with filters for account, type, status,
  category, cost center, fixed or variable (taken from the category), income
  source and a text search over the description and counterparty. Account,
  category and cost center accept several values at once: values inside one
  filter combine as OR, different filters combine as AND, and leaving a filter
  empty means no restriction. Unclassified movements appear only while the
  category and cost center filters are empty. An operation-date range (from
  and to, both inclusive) has shortcuts for this month, last month, this year
  and last year. Totals for the whole filtered result — number of movements,
  income, expenses and balance — are shown above the table, not only for the
  rows on screen. The status filter has a **Validated by rule** option to
  review what your rules validated automatically; there you can send a
  movement back to the Validate queue. To correct one, send it back and
  validate it again: it then stays manual. Only the 500 most recent matching
  movements are shown; the page says when that limit is hit, while the totals
  keep covering the whole result. The page also creates manual entries and
  offers full editing and deletion for manual and template-generated rows; see
  *Manual entries, recurring templates and the cash account* below.
- **Settings** — configure the application from the interface, in sections
  picked at the top of the page; the selected section stays open after a save.
  Every section that lists items has a search box at the top that filters them
  by name and description (for templates, by the description and the
  category; for rules, by the text to match and the category), ignoring case;
  it only changes what is shown, never your data.
  The create forms for cost centers, categories and templates stay collapsed
  behind a **+** button; press it to open the form, and it collapses again after
  a successful create.
  *Cost centers*: create one (for example one per rental property), rename it,
  deactivate and reactivate it. *Categories*: create and edit a category with
  its kind (income or expense), fixed or variable, the income source for
  income categories (work, benefit, rental, other), the default proration
  months and where that proration starts (payment month or calendar year);
  deactivate and reactivate it. The **Income source** field groups income in
  the reports (for example labor versus rental income); it appears only while
  the kind is *Income*, and a category saved with any other kind never keeps an
  income source. Default items show a short description
  of what they are for. Cost centers and categories have an optional
  **Description** when you create or edit them. Use it to say what belongs
  there (for example "fuel" for a transport category, or "electricity, water
  and internet" for a services category); a description you write replaces the
  default one of a default item, and clearing it restores the default. Names
  and descriptions you write are shown as typed and are not translated when you
  change the interface language. *Rules*: list every rule (yours first, then the default
  rules), edit one explicitly, deactivate and reactivate it. A rule change
  reclassifies only pending movements; validated movements never change.
  *Templates*: define a recurring template (amount, type, category, cost
  center, day of the month, start month and optional end month), edit it,
  deactivate and reactivate it; see *Manual entries, recurring templates and
  the cash account* below.
  *Backup*: press **Download backup** to get a consistent copy of the profile
  database, named with the profile and the date and time; your browser asks
  where to save it. It is safe to use while the app is open. Restoring is not
  part of Fiskal yet, and the file holds all your financial data, so store it
  somewhere private.
  *Recurring charges*: the detector thresholds; see *Thresholds and notices*
  below.
  A rule can be deleted (after ticking the confirmation); deactivate it instead
  to keep it. Deleting a rule reclassifies pending movements, and validated
  movements keep their classification. A category or cost center can be
  deleted only while nothing uses it (no movements, rules or templates, and for
  a cost center no account default); once used it can only be deactivated, so
  reassign those movements first if you want to delete it. The same applies to
  default items; a deleted
  default item is not re-created on the next start.
  A deactivated item stays visible on the movements that already use it and
  cannot be chosen for new ones. An item still assigned by an active rule
  cannot be deactivated until the rule is changed. Templates are never deleted.
  Renaming a default item keeps its translation key
  and stores your name next to it; typing the original name again restores it.
- **Month close** — close a month once its review is done, reopen it when you
  must change it and read the history of closings, reopenings and confirmed
  manual changes; see *Closing a month* below.
- **Reports** — the yearly summary, cost-center and income views, with a cash
  versus real-cost selector, the Transactions filters and CSV export; see
  *Reports* below.
- **Recurring charges** — proposals of charges that repeat with a stable
  amount, to confirm or dismiss, and the confirmed ones with their last
  increase; see *Recurring charges* below.
- **Language** — the sidebar selector switches the interface between English
  and Spanish and remembers the choice in the profile database (never in the
  repository). Without a saved choice the interface is in English.

Until you create a cost center of your own, the Validate page shows a notice
with a link to Settings. There is no onboarding wizard.

## Cost centers and categories

Two labels classify every movement, and they answer different questions:

- A **cost center** answers *who or what does this belong to?* For example the
  household, each rented flat, a business, a car.
- A **category** answers *what type of movement is it?* For example rent,
  electricity, groceries.

Every movement has exactly one cost center and exactly one category. There are
no splits across several cost centers: a mixed purchase goes whole to the main
cost center. Fixed or variable belongs only to the category and cannot be
overridden per cost center; if the same type of spending must be fixed in one
place and variable in another, create two categories. Categories are shared by
all cost centers, and the cross of both gives the analysis, for example
*Household* with *Electricity*.

The neutral seed ships only two cost centers, **Personal** and **Household**,
each with a description. Create every other one you need (a rented flat, a car,
a business) under **Settings → Cost centers**. The seed no longer ships a Work
cost center; a Work cost center you already stored in your profile is kept.

There are no cost center groups and no ownership percentage per cost center,
and none are planned: your accounts already hold the full amounts. To group
movements, or to get a personal tax-style view, filter the **Transactions**
page instead, as in *Answering common questions with filters* below.

### Worked examples

**Personal spending.** You pay 60.00 by card for a dental appointment. Set cost
center *Personal* and category *Healthcare*. The movement belongs to one person
and is a healthcare expense. The analysis *Personal* with *Healthcare* shows
all such spending for that person.

**Household.** An electricity direct debit of 85.00 arrives on the joint
account. Set cost center *Household* and category *Utilities*. The groceries are
the same: cost center *Household*, category *Food*. The analysis *Household*
with *Utilities* answers "what does the household spend on electricity?"
without mixing it with the electricity of a rented flat.

**A rented flat.** You rent out a flat, so you create a cost center for it
under **Settings → Cost centers**, for example *Flat A*. Everything about that
flat uses it:

- the monthly rent you receive is cost center *Flat A*, category *Rental
  income* (its income source is *Rental*);
- community fees, repairs, insurance and property tax are cost center
  *Flat A*, category *Rental expenses*;
- a single purchase that mixes a new fridge for the flat with your own
  groceries goes whole to *Flat A*, the main cost center, because a movement is
  never split.

*Flat A* with *Rental income* shows what the flat earned, and *Flat A* with
*Rental expenses* shows what it cost. To see all flats together, filter the
Transactions page by income source or by several cost centers instead of
creating a group.

Cash movements you type by hand and the monthly movements a recurring template
generates also need one cost center and one category each. See *Manual entries,
recurring templates and the cash account* below.

### Answering common questions with filters

The **Transactions** filters answer the questions that a cost center alone does
not. Inside one filter, several values combine as OR; different filters combine
as AND.

*All rental income in a given year.* Open **Transactions**, set **Period** to
*Custom range* with **From** 2024-01-01 and **To** 2024-12-31 (or use *This
year* / *Last year* when the year you want is the current or previous one), and
set **Income source** to *Rental*. Leave **Account**, **Type**, **Status**,
**Category**, **Cost center**, **Fixed or variable** and **Search** empty. The
totals above the table show the income for the whole year, even when you
created more than one rental category and when the table shows only the most
recent 500 movements.

*Everything about one rented flat this year.* Open **Transactions**, set
**Cost center** to *Flat A* (you can pick several cost centers at once) and
**Period** to *This year*. The totals show the movements, income, expenses and
balance of the flat for the period.

## Manual entries, recurring templates and the cash account

Cash accounts, manual entries and recurring templates are three different
things. Each is explained once below, and each movement they produce follows
the same rule as any imported movement: exactly one cost center and one
category (see *Cost centers and categories* above).

### The cash account

A **cash account** is an account you mark as *Cash account (no bank import)*
when you create it under **Import → Accounts and holders**. It:

- never receives a bank statement (the Import page never offers it for an
  upload);
- holds movements you type by hand: cash purchases and other movements that
  never appear on a bank statement;
- is excluded from running balances and balance-continuity checks, because it
  has no bank history to be continuous with.

Use a cash account for cash in your wallet, or for movements that stay outside
the bank such as meal vouchers. It is different from a recurring template: the
cash account is where a movement *lives*, while a recurring template is a rule
that *creates* one movement every month. A template can create its movements on
a cash account (the usual case) or on any other account.

### Manual entries

A **manual entry** is a single movement you type by hand, for example a
one-off cash purchase. On the **Transactions** page open **New manual entry**,
then choose the account, date, description, amount, type, category, cost
center and an optional note, and press **Create entry**. Manual entries are
created validated and are fully editable; choose one in **Edit a movement**
on the same page to change it, or tick the confirmation box and press
**Delete entry** to remove it. A change that touches a closed month needs an
extra confirmation; see *Closing a month*.

Before a new entry is created, Fiskal looks for **possible duplicates**: movements
in the same account with exactly the same amount and a date within 3 days
either side of the new one. The description is not compared, because the same
payment often reads differently on the bank statement. If there are any, a
warning lists them and nothing is saved until you tick the confirmation and
press **Apply anyway**; **Cancel** drops the entry. The warning never blocks
saving for good, and when the entry also falls in a closed month, one warning
and one confirmation cover both. Imported movements are never changed.

The sign of the amount must match the type, the same way imported movements
are signed: an expense is negative (-30.00), income and refunds are positive
(30.00), and savings or investments may be either. The form shows this next to
the amount field and refuses an entry or template whose sign does not match.

*Worked example — a one-off cash purchase.* You buy a coffee for 2.50 EUR in
cash. Create a cash account (say "Wallet"), then on the Transactions page
choose account *Wallet*, the purchase date, description "Coffee", amount
-2.50, type *Expense*, category *Food* and cost center *Personal*. The entry
appears in the Transactions table marked *Manual*.

### Editing a movement and its notes

The **Transactions** table has a **Note** column. To edit any listed movement,
open **Edit a movement** below the table and choose it. Manual entries open the
full editor described above. Imported bank movements never allow changes to the
date, description, amount or balance; you can edit the **note** and, while the
movement is pending or was validated by a rule, its type, category and cost
center (changing them validates it; saving only the note leaves its
classification and status alone). Once you validate a movement by hand, or
when it is part of an internal transfer, only its note can be changed.

### Recurring templates

A **recurring template** is a rule you define once that creates one movement
per month for something that never passes through the bank, for example a
meal-voucher income and its matching expense, or monthly sports classes paid
in cash. Define it under **Settings → Templates** with the amount, type,
category, cost center, day of the month, start month and an optional end
month. Do not use a template for a movement that also appears in your bank
statement, or it would be counted twice.

Each time you open the app in your browser, and right after you create, edit
or reactivate a template, it catches up every missing month from the template's
start month to the current month (or its end month), generating each month
once on the configured day; a day such as 31 falls on the last day of shorter
months. A start month in the past therefore creates all the past months at
once. Editing a template changes only future months and never rewrites
movements already generated; deactivating stops generation but keeps the
history, and reactivating catches up the months missed meanwhile. A closed
month is skipped at start-up and needs a confirmation when you create, edit or
reactivate a template; see *Closing a month*.
The same duplicate check applies when you create, edit or reactivate a
template: if any month it is about to generate matches an existing movement
(same account and amount, date within 3 days), you see the list and confirm
once before anything is created. The automatic catch-up when the app opens
does not ask.
Generated movements are marked *Template* and are fully editable on the
Transactions page. The app remembers every month a template has generated, so
if you delete a generated movement (for example a class that was skipped) or
move it to another date, that month is not created again.

*Worked example — a monthly template with a past start month.* You pay 30 EUR
in cash for sports classes on the 5th of each month, starting in January and
still running. Create a cash account "Wallet" if you have none, then under
Settings → Templates create a template: description "Sports classes", amount
-30.00, type *Expense*, category *Entertainment* (or any expense category you
prefer), cost center *Personal*, day 5 and start month January. As soon as you
create it, the app
creates the January movement and every month after up to today, each on the
5th, marked *Template*; each later month is added when you open the app in
that month.

The profile database is created on first run under the OS-specific data
location described in [profile-directory.md](profile-directory.md) (on Linux,
``~/.local/share/Fiskal/default/fiskal.db``). Set the ``FISKAL_DB_URL``
environment variable to a SQLAlchemy SQLite URL to use a different file. Every
start applies pending Alembic migrations to the profile, so it is always at the
latest schema revision. Run the UI from a repository checkout, because the
migrations live in the repository's ``migrations/`` directory.

## Run database migrations

```bash
uv run alembic -c migrations/alembic.ini upgrade head
```

This repository uses a temporary database by default so that migrations can be
run safely in CI without a configured profile directory. Set the
`FISKAL_MIGRATION_URL` environment variable to a SQLAlchemy SQLite URL to
migrate a different database.

## Lint and format

```bash
uv run ruff format --check
uv run ruff check
uv run mypy --strict src/fiskal/domain src/fiskal/classification src/fiskal/importers
```

## Importing an Openbank statement

Fiskal's first supported importer reads the movement export from the Openbank
web portal.

1. In the portal, open the account's movements and choose the export option.
   The download is saved with an `.xls` extension but is actually an HTML
   table encoded in `iso-8859-1`; that is the expected format, so do not
   convert it.
2. The portal export is capped at 1000 movements per file. For accounts with
   more activity, export shorter date ranges so no movements are missed.

After an import Fiskal reports a summary with:

- **First and last movement date** — the earliest and latest movement date in
  the file.
- **Rows read** — how many movement rows the file contained.
- **New / already loaded** — how many movements were added and how many were
  skipped because they were already present.
- **Truncated descriptions** — how many descriptions reached the 100-character
  limit and may have been cut short by the bank.
- **Proposed internal-transfer pairs** — how many newly imported movements have
  a plausible counterpart in another account of the profile.
- **Classified by rule / by history / by default** — how many of the new
  movements received their category from a rule, from validated history, and
  how many received only their cost center from the account default.
- **Still unclassified** — how many of the new movements still have no
  category and therefore wait in the validation queue.
- **Warnings** — balance-continuity notices (a gap in history or an incoherent
  running balance) and movements skipped because their description differed
  slightly from an already-loaded movement; for each of those the summary shows
  the stored and the incoming description.
- An **alert** when the file added no new movement at all.

Re-importing the same or an overlapping file is safe: nothing is ever
duplicated.

## Internal transfer pairing

When you move money between your own accounts, both sides appear as separate
movements, one in each account. Right after an import Fiskal proposes the
matching counterpart in a different account: the opposite amount, the same
currency and a value date within a few days. Several plausible candidates are
shown ranked by date distance; Fiskal never picks one silently.

Confirming a proposal links both movements and marks them as
``internal_transfer`` so they are not counted twice in merged reports. Rejecting
a proposal remembers your choice and stops the same pair from being proposed
again. You can undo a confirmed pair later; both sides return to their default
type and pending status. Pairing never changes imported bank fields.

A pair cannot be confirmed or undone when either side was validated by hand.
A movement a rule validated automatically can still be paired. Movements in a
closed month are not proposed, and a pair that touches a closed month cannot be
confirmed, rejected or undone (see *Closing a month*).

## Closing a month

Once you have reviewed a month, close it on the **Month close** page. The page
lists every month that has movements with its movement count, how many are
still pending and whether it is open or closed. A month can only be closed when
none of its movements is pending, so finish the Validate queue first. A month
is the calendar month of the movement's operation date.

A closed month is frozen:

- an import that would add a movement to it is rejected as a whole (nothing is
  written) and an import with movements in it cannot be reverted; re-importing
  movements that are already loaded still works;
- rules, the by-concept groups and explicit rule reapplication leave its
  movements alone, and validating, correcting or sending back a movement of it
  is refused;
- undoing a confirmed by-concept group is refused as a whole when any of its
  movements, including those its rule validated automatically, is in a closed
  month, and returning single rows of it is refused as a whole when any of the
  chosen rows is; nothing changes until you reopen the month;
- internal-transfer pairing ignores its movements, and a pair that touches it
  cannot be confirmed, rejected or undone.

Manual entries and recurring templates are the exception, because some
movements only exist there. Creating, editing (including moving the date into
or out of a closed month) or deleting a manual entry in a closed month shows a
warning that lists the closed months affected. The change is applied only when
you tick the confirmation and press **Apply anyway**; **Cancel** drops it.
Creating, editing or reactivating a recurring template whose months reach a
closed month works the same way: one warning and one confirmation for the
whole operation, which then fills those months. When the app opens, the
automatic template generation never writes into a closed month; it fills that
month after you reopen it.

To change anything else, select the month and press **Reopen month**. Every
close, every reopen and every confirmed manual change to a closed month is
recorded and shown in the history at the bottom of the page. Closing again is
possible once the review is done again.

## Classifying a large history by concept

After importing years of history, switch the Validate page to **By concept
(guided)**. Pending movements are grouped by their normalized description, with
income and expenses in separate groups even when the description matches.
Descriptions that appear only once stay in the normal queue. Groups are
paginated (10 per page) and ordered from the most movements to the fewest, so
the biggest reduction of the queue comes first. Each group shows the amount of
its individual movements, so a loan or a mortgage is recognized by its usual
monthly amount: "3 movements of -480.07 EUR". When the amounts differ, the
group lists each distinct amount with how many movements have it ("-480.07 EUR
×2, -500.00 EUR ×1"), or only the range when there are more than five
different amounts. The date range and the total are always shown. A group
mixing currencies shows no total; it lists the amounts of each currency
separately by the same rules, never adding them across currencies. The page
draws one form per group, never one per movement, so it stays responsive with
thousands of movements.

For each group choose the type, category, cost center and, optionally, the
person it is attributed to, then press **Classify the group**. The group says
beforehand how many movements will be affected, including the other pending
movements the rule would validate. Confirming:

- validates every pending movement of the group in one database transaction:
  if anything fails, nothing is written. The validated movements feed the
  history suggestions;
- by default also creates a rule of yours whose pattern is the normalized
  description (editable before confirming, as long as it stays part of the
  description). The group's movements are validated by that rule, like any
  movement one of your rules validates, so they follow the rule if you edit it
  later in Settings. The rule is limited to the same side of the books
  (expenses or income), sets category and cost center only (never a person),
  validates other pending movements that contain the pattern and classifies
  future imports;
- with **Also create a rule for this description** unchecked, validates only
  the movements of the group, by hand: they become manual classifications and
  never change on their own;
- applies the chosen person to every movement as a manual attribution, which
  later reclassification never clears. When a person is set, the group's
  movements are validated by hand even if the rule is created; the rule still
  validates the other and future matching movements, which arrive without a
  person.

Amounts are not used to split a group. When the amounts in a group differ widely
(the largest is at least three times the smallest) the group shows a warning
that recommends not creating a rule: validate only those movements, or review
them one by one in the queue. The rule option stays checked; uncheck it if you
follow the recommendation.

Movements that are halves of a pending internal-transfer proposal, and paired
transfers, never appear in a group: confirm or reject the pair first.

### Undoing a group

Below the groups, **Recently validated groups** lists the latest groups you
validated this way. **Return group to pending** sends the group's movements
back to pending (they keep their classification as a preselection) and
deactivates the rule the group created, if any, which also returns to pending
the movements that rule had validated automatically. **Return only some
movements** returns selected movements of the group and leaves the rule alone.
A movement changed after the group was validated, for example by an explicit
reapply of rules over validated history, is left as it is and reported. This is
a safety net for a mistake in a large group, not a transaction editor. Both
actions are refused while any affected movement is in a closed month.

## Classification

Right after an import, and after internal-transfer proposals, Fiskal runs a
classification cascade over the new, pending movements:

1. **Rules** — an active rule whose condition matches assigns the type, cost
   center, category and optionally a holder (person). Rules are data in the
   database, never code. A rule has a numeric priority, a case-insensitive
   ``contains`` condition on the normalized description and counterparty (or an
   optional regex advanced mode), an optional amount range and an optional
   day-of-month range. User rules always beat seed rules; inside each group the
   lower priority wins first, ties break on the rule id. The import summary
   reports how many movements were classified by rule.
2. **History** — when every validated transaction with the same normalized
   counterparty was classified the same way, that classification is applied.
   When history disagrees, the movement stays unclassified; nothing is stored,
   and the validation queue recomputes the most frequent outcome (with the
   alternatives) through ``suggest_from_history`` to preselect it.
3. **Account default cost center** — the last layer fills only the cost center
   when no earlier layer set one, and never sets type or category.

Only rules you created validate movements: a movement that matches one is
classified and validated automatically (``validated by rule``), when importing
and when you create or edit such a rule for movements already pending. Seed
rules and history suggestions only preselect the category; those movements
stay ``pending`` until you validate them in the validation queue. Rule
changes reclassify pending movements and the movements a rule validated; a
movement you validated yourself never changes, and a bulk reapply over
validated history always shows a preview first. On a pending movement classified by a
rule, the holder belongs to the engine and is cleared when it is reclassified;
a manual edit switches the movement to manual, and manual movements keep their
holder.

### Neutral seed data

The repository ships neutral default categories, cost centers and a tiny set of
seed rules (all non-personal and merchant-independent). The seed ships exactly
two cost centers, *Personal* and *Household*, with a description each; every
other cost center is yours to create. The seed includes a
variable *Rental expenses* expense category; profiles created earlier gain it
the next time the application starts, without any other change. The single income
category is split into work, benefit, rental and other income categories, each
with its income source, so the neutral seed already distinguishes labor income,
rental income and other inflows. Categories and cost centers are installed by key
and never overwrite user-customised names or delete a stored row: a cost center
you already have, including an old *Work* one, stays as it is. Each default key
is installed once and a profile setting records that, so a default category or
cost center you delete is never re-created, while a default added in a later
release still reaches older profiles. Rule seeding is a first-run action: seed rules
are installed once and a profile setting records that, so a deleted or edited
seed rule never comes back on a later run, even after every rule is deleted
(a profile that already has rules counts as seeded). Restoring the default rules
would be a separate, explicit feature:

```python
from fiskal.classification import seed_neutral_data

seed_neutral_data(session)
```

## Holders and income

A holder is a lightweight person entity; an account has one or more holders.
A transaction can optionally be attributed to a holder, with no default taken
from the account's holders. The validation queue shows the optional
"attributed to" field on every pending transaction; the report helpers are also
ready:

```python
from fiskal.reports.income import (
    earned_income_minor,
    income_by_holder,
    income_summaries,
    labor_income_minor,
    other_inflows_minor,
    rental_income_minor,
    total_income,
    unattributed_income,
)
```

Only work (including benefits) and rental are income. Income is split into
labor income (work plus benefits), rental income and other inflows (gifts and
one-offs). Earned income is labor plus rental; other inflows are not income and
only help the cash balance, so they never count in earned income. All amounts
are integer minor units. Income in a category without an income source counts
as other inflows. Like the yearly summary, the helpers leave out pending and
unclassified movements. `income_by_holder`, `unattributed_income`,
`total_income` and `income_summaries` accept an optional year and the shared
report filters, and `income_summaries` keeps each currency apart. Rental income
is not split by property share; use the Transactions filters instead.

An existing profile is not migrated: seeding adds the new work, benefit, rental
and other income categories next to the old single income category, which
keeps its name, its rules and its transactions. That old category has no income
source, so its income keeps counting as other inflows until you move it or set
its source yourself.

## Reports

The **Reports** page holds the **yearly summary**, the **cost-center view** and
the **income view** (described below). All three share the same account,
category and cost center filters as the Transactions page (several values each, empty means no
restriction), plus a year for the yearly summary and the income view and a
period for the cost-center view. The yearly summary and the cost-center view
have a **View** selector with two ways of looking at the same data:

- **Cash** puts every movement on the date it was paid.
- **Real cost** spreads a prorated movement evenly across the calendar months
  its proration period covers.

Internal transfers are never counted, refunds net against their category,
unclassified and pending movements are left out, and savings and investment
movements appear in their own block (never inside income or expenses). When a
report leaves movements out it says how many and why. Movements in different
currencies are never added together; each currency is reported separately.

### Cash versus real cost

A category can define a default number of proration months under **Settings →
Categories**, and the proration period can also be set per transaction. A
movement without a period and whose category has no default stays whole on its
date in both views. A movement whose category has a default number of months
is spread over that many months. By default the spread starts in the month it
was paid; a category can instead choose to start it at the beginning of the
calendar year of the payment, so an annual cost paid in June falls inside that
natural year instead of running from June to the next May.

*Worked example — an annual insurance.* You pay 120.00 EUR in January for a
year of home insurance, and set its proration period to the twelve months from
January to December. In the **cash** view the whole 120.00 appears in January.
In the **real-cost** view it appears as 10.00 in every month from January to
December, so each month shows the cost of the insurance it actually used. The
remainder, when an amount does not divide evenly, is added one cent at a time
to the earliest months, so the months always add back to the exact original
amount.

*Worked example — calendar-year anchoring.* The same 120.00 insurance is paid
in June and its category has twelve default proration months anchored to the
calendar year. Its **real-cost** view spreads the 120.00 over January to
December of the payment's year (10.00 a month), even though the cash left your
account in June. A movement with its own proration period always keeps that
period and ignores the category's anchor.

### Yearly summary

Choose a year on the Reports page. The summary shows a matrix of categories by
month plus a total column: expenses and income are kept apart, and savings and
investments appear in a separate block below them.

*Worked example.* You choose 2024 with the **cash** view. A 60.00 food purchase
in March shows as 60.00 in the *Food* row's March column and 60.00 in its total
column. A 1,200.00 salary received monthly shows as 100.00 in each month of the
*Work income* row. A 500.00 transfer to your savings account appears only in
the savings block, never as an expense.

### Cost-center view

Choose a period (by default all dates). The page shows, for the chosen cost
centers, the income, expenses and balance, and below them an overview of every
cost center with the same three figures. The cost center filter narrows only
the figures at the top; the overview keeps listing every cost center so you can
compare them, while the account and category filters, the period and the view
apply to both.

*Worked example.* You rent out a flat, so you have a *Flat A* cost center. With
period *This year*, *Flat A* shows the rent you received as income, the
community fees, repairs, insurance and property tax as expenses, and income
plus expenses as the balance. The overview below lists *Flat A*, *Personal*
and *Household* side by side so you can compare them.

### Income view

The income view lists income per holder, then unattributed income and a total.
Each row splits into labor (work plus benefits), rental, earned (labor plus
rental) and other inflows, which are not earned income. It covers the year
chosen for the yearly summary, placing each movement on its operation date, and
the account, category and cost center filters apply to it; the Cash/Real cost
selector does not. Like the yearly summary it leaves out pending and
unclassified movements, and each currency is shown in its own table.

### CSV export

All three reports have a **Download CSV** button that downloads what is shown,
respecting the chosen filters and view. The cost-center CSV holds the overview,
one row per cost center and currency, so like the overview it lists every cost
center whatever the cost center filter. Amounts are plain decimals with
the currency in its own column and English headers, so the file is independent
of the interface language.

## Recurring charges

The **Recurring charges** page proposes the charges that keep repeating, so you
can see what you pay regularly and when the price went up.

Fiskal groups your expense movements by counterparty (ignoring case,
punctuation and reference numbers) and currency. Within a group it clusters the
charges by amount: charges within the amount tolerance, 10% by default (the smallest is at
most that much below the largest), form one cluster. A cluster is proposed when:

- every gap between its consecutive charges is about a month or every gap is
  about three months, and it has at least 3 charges; or every gap is about a
  year and it has at least 2 charges (these minimums are the defaults).

Only charges are considered: income, refunds, internal transfers and the
movements generated from recurring templates are left out (a template is
already a declared recurring charge). A purchase from the same counterparty at a
different amount forms its own cluster, so it never hides or replaces a
recurring charge.

Each proposal shows the interval, the number of charges, the last charge and
the **last increase**: the first charge of the proposal, with the previous and
the new amount, when an older proposal of the same counterparty at the same
interval ended before it and cost less. **Confirm** moves it to the confirmed
list; **Dismiss** hides it under *Dismissed proposals*, where **Propose again**
brings it back. The decision is stored by counterparty and currency, so
re-importing a statement or adding new movements never loses it. Recording a
decision never changes a movement and is allowed on closed months. A confirmed
charge stays listed while the detector still finds it in your movements.

### Thresholds and notices

**Settings > Recurring charges** holds the detector thresholds: the amount
tolerance (default 10%, 0 to 30), the minimum charges for a monthly or
quarterly proposal (default 3, 2 to 12) and the minimum charges for a yearly
proposal (default 2, 2 to 12). The defaults catch only the evident cases; a
change applies the next time the page is shown and never touches your
decisions.

Two notices appear at the top of the **Recurring charges** page. One counts
the proposals pending review (neither confirmed nor dismissed); **Home** shows
the same count as a small alert with a link to the page. The other appears when
a confirmed charge shows an increase that appeared after you confirmed it; **Got
it** acknowledges it. Confirming a charge acknowledges the increases it already
shows. There are no external notifications.

The detector only catches evident cases. Its limits:

- A price change of more than 10% shows up as an increase only once the new
  amount has itself repeated enough to be proposed; until then the charge is
  listed at its old amount.
- A price change within 10% stays in the same cluster and is not reported as an
  increase.
- One counterparty can hold several proposals (for example a membership and a
  yearly purchase at another amount, or the old and the new price). They share
  one decision, so confirming or dismissing one applies to all of them.
- An extra charge at the same amount but off the cycle (for example a double
  charge, or a pause in the subscription) breaks the regular gaps and hides the
  proposal.

### Possible double charges

Below the recurring charges, the page lists **Possible double charges**: two or
more expenses with the same counterparty (normalized as above) and exactly the
same amount, in the same account and the same calendar month. Check your
receipt to see whether a shop or a petrol station charged you twice. There is
no tolerance on the amount and no fuzzy matching of descriptions, so some
alerts will be false. Internal transfers, income and movements generated from
recurring templates are left out. The alert only proposes: **Dismiss** hides
it under *Dismissed double-charge alerts*, where **Show again** brings it back.
The dismissal is stored by account, counterparty, month and amount, so
re-importing a statement never brings the alert back; it never changes a
movement and is allowed on closed months. If a further identical charge is
added in that month the alert stays dismissed.

## Pre-commit

Install the pre-commit hooks to run the same checks as CI before each commit:

```bash
uv run pre-commit install
```
