# User guide

Spanish version: [Guía de uso](usage.es.md).

Everything stays on your computer. Fiskal has no account and sends nothing
anywhere.

1. [Before you start](#1-before-you-start)
2. [Install and start](#2-install-and-start)
3. [Create an account](#3-create-an-account)
4. [Cost centers and categories](#4-cost-centers-and-categories)
5. [Monthly routine](#5-monthly-routine)
6. [Reports](#6-reports)
7. [Recurring charges and double charges](#7-recurring-charges-and-double-charges)
8. [Manual entries, templates, cash](#8-manual-entries-templates-cash)
9. [Settings and backup](#9-settings-and-backup)
10. [Questions](#10-questions)
11. [Problems](#11-problems)

## 1. Before you start

You need a statement file from your bank. Fiskal reads two formats:

- **Openbank**: the movements export of the web portal (`.xls`, `.html` or
  `.htm`). Do not open it and save it again; that breaks it. The export holds
  at most 1000 movements, so export shorter periods for a busy account.
- **Revolut**: the CSV that Revolut's website produces when you choose
  **Excel** for a period. On Revolut, open the account statement, pick the
  period and choose the **Excel** download; do not open and re-save the CSV.
  Fiskal reads the Spanish export.

- **Movement**: one line of a statement.
- **Pending**: not reviewed yet. **Validated**: reviewed and accepted.
- **Cost center**: who or what it belongs to (you, the household, a flat).
- **Category**: what kind it is (rent, groceries).

## 2. Install and start

1. Install git, Python 3.12+ and uv, then download and install Fiskal. Follow
   [Installation](installation.md).
2. In a terminal, in the `fiskal` folder, run:

   ```bash
   uv run streamlit run src/fiskal/ui/launcher.py
   ```

3. Your browser opens on Fiskal. If not, open the address yourself:
   normally `http://localhost:8501`. If that port is busy, Streamlit uses the
   next free one (8502 and up) and still opens the browser.

Keep the terminal open while you work. To stop, press `Ctrl+C` in it.

The sidebar has a **Language** selector (English or Spanish). It is
remembered.

**Your profile** is one file with all your data. Fiskal creates it on first
start, in your home folder at `.local/share/Fiskal/default/fiskal.db`. See
[Local profile directory](profile-directory.md).

## 3. Create an account

1. Open **Import**, then **Accounts and holders**.
2. Type the **Account name**. **Currency** is `EUR`; change it if needed.
3. Optional: **Last four digits**, and **Holders** (add one first with **Add
   holder**).
4. Press **Create account**.

## 4. Cost centers and categories

Every movement has one cost center and one category. Fiskal comes with the cost
centers **Personal** and **Household** and a list of categories. That is enough
to start.

To add a cost center, for example a rented flat:

1. **Settings** → **Cost centers** → **+ Create cost center**.
2. Type a **Name** and press **Create cost center**.

Categories work the same way under **Categories**. Pick **Kind** (*Expense* or
*Income*). An income category also needs an **Income source**.

Examples:

- Dentist, 60.00: *Personal* + *Healthcare*.
- Shared electricity bill: *Household* + *Utilities*.
- Rent you receive for a flat: *Flat A* + *Rental income*.

An item still used by movements, rules, templates or account defaults cannot be
deleted. Change movements in **Transactions** (imported ones validated by hand,
and paired ones, are locked there), rules in **Settings** → **Rules** and
templates in **Settings** → **Templates** (they can be edited, not removed).
Account defaults cannot be changed in the app yet.

An item assigned by an active rule or by an active account's default cannot be
deactivated either.

## 5. Monthly routine

### Home quick summary

**Home** shows a quick summary above the links: a pie of your expenses (net of
refunds) split by **Category** or **Cost center**, and a **Balance** chart of
income minus expenses per month, with bars green when income exceeds expenses
and red otherwise. Choose **Year to date** (January through today) or
**Last month** (only the previous month); both charts follow the selected
period. Categories or cost centers whose refunds exceed their expenses are
listed under the pie instead of drawn. The figures follow the same rules as
Reports: only validated movements, refunds net against their category, and
savings, investments and internal transfers are left out.

### Import a statement

1. Open **Import**.
2. Choose the **Account**.
3. Choose the **Bank** (Openbank or Revolut).
4. Add the file in **Bank file**.
5. Press **Import statement**.

The **Import summary** shows what was added. Read **Warnings** if any appear.
**Still pending** is what you must review next. Importing a file twice is safe;
nothing is duplicated. For Revolut, rows in a currency other than EUR reject
the file, and the account must be in EUR too; rows that are not completed, whose
product is not the usual one, or whose type is not recognized are skipped and
reported as warnings.

A Revolut top-up counts as income until you import the account that paid for it
and confirm the pair in **Validate**; then it is an internal transfer. A top-up
with a fee may not be proposed as a pair, because the fee changes its amount and
it no longer matches the card charge.

A Revolut card refund is imported with the refund type, and Fiskal keeps that
bank-provided kind: reclassifying, unpairing or reverting restores it instead
of turning it back into income. A rule you create or a manual validation can
still change the type on purpose; your history no longer does. **Validate**
preselects the refund type too, both for one movement and for a group.

Your history only learns between movements of the same direction: money in from
money in, money out from money out. So a refund never changes how the next
purchase from that shop is proposed, and the first refund from a shop has no
proposed category.

To undo: **Revert an import** → choose it. You see how many movements will be
deleted, how many are already validated and how many are paired as internal
transfers. Tick the confirmation, then press **Revert import**. Rules you
created stay; a paired movement kept in another import goes back to **Validate**.
A closed month blocks the revert until you reopen it.

### Validate

Open **Validate**.

**Internal transfer proposals** (money moved between your own accounts) come
first. Press **Confirm pair** if both movements are yours, or **Reject**.

Then each pending movement shows a proposed **Type**, **Category** and **Cost
center**:

1. Fix any wrong field. Choose a category if none is set.
2. Press **Validate**.

Next 25 movements appear as you go. A short confirmation pops up in the corner
of the screen and disappears by itself; errors and warnings stay on the page.

**Save time with a rule.** Tick **Create rule from this correction** and check
the **Rule pattern** (a short text, like a shop name). Fiskal validates the
other pending movements that contain it, and future imports too.

A rule only matches movements of its own direction: an expense rule matches
money out, an income or refund rule matches money in, and a savings rule
matches either. A rule made from a refund never classifies later purchases
from the same shop, and the reverse. If the type you choose does not match the
movement's direction, Fiskal validates the movement but does not create the
rule, and tells you so.

**Many at once.** Set **View** to **By concept (guided)**. Movements with the
same description are grouped. Choose type, category and cost center, then press
**Classify the group**. If a warning says the amounts differ widely, untick
**Also create a rule for this description**. Mistake? **Recently validated
groups** → **Return group to pending**.

### Check your movements

**Transactions** lists everything. Type in **Search** to find a movement. Open
**Advanced search** for the other filters (**Period**, **Account**,
**Category**, **Status**); a note above it shows how many are active. The
totals above the table cover the whole result. Only the 500 latest rows are
listed.

- Status **Validated by rule** shows what your rules accepted. To correct one,
  use **Send back to the queue**.
- To add a note: **Edit a movement** → choose it → **Note** → save. Bank
  amounts and dates never change.
- Validated by mistake? In **Edit a movement**, change the type, category or
  cost center, tick the box that confirms the change and save. Only that
  movement changes. In a closed month, reopen the month first.

### Close the month

1. Open **Month close**. It opens on the oldest month still open; choose
   another **Month** if needed.
2. Press **Close month**. It needs no pending movements.

A closed month rejects imports. To change it: **Reopen month**. **History**
records every close and reopen.

## 6. Reports

Open **Reports**: **Yearly summary**, **Cost-center view** and **Income
view**. The account, category and cost center filters apply to all three.

**View** has two choices:

- **Cash**: each movement on its payment date.
- **Real cost**: costs set to cover several months are spread evenly. A yearly
  120.00 insurance shows 10.00 a month.

Pending, unclassified and internal-transfer movements, and expenses in a cash
account (section 8), are left out; the page says how many. Each view has its
own **Download … (CSV)** button that saves its table for a spreadsheet.

## 7. Recurring charges and double charges

Open **Recurring charges**.

Fiskal **proposes** expenses that repeat (monthly, quarterly, yearly) with a
similar amount. Each proposal shows the last charge and the last increase. Open
**Charge dates** under a proposal to see the date of every charge (and its amount
when the amounts differ), so you can find them in **Transactions**.

- **Yes, recurring**: you agree it is a recurring charge. You get a notice if
  the price rises later (**Got it** clears it).
- **Not recurring**: it is not a recurring charge, so it is hidden. **Propose
  again** brings it back.

Neither button changes, validates or deletes any movement. Confirming or
dismissing a charge applies to that one entry only: two charges of the same
counterparty whose descriptions differ by a long number (six digits or more),
such as a loan or contract number, are decided separately. Dates and shorter
numbers in the description are ignored. The decision survives re-imports and
price increases. A charge whose description carries a long number that changes
every time is not found as recurring.

**Home** shows how many proposals wait for review. A monthly charge needs at
least three charges to be found. To change that, see **Settings** →
**Recurring charges**.

**Possible double charges** lists expenses with the same description and exact
amount, in the same account, at most 3 days apart; each alert shows both
movements. A monthly payment a month apart is not flagged. Check your receipt.
Some alerts are false. **Dismiss** hides one; **Show again** brings it back.

## 8. Manual entries, templates, cash

**Cash account.** Use it to record cash you spend, so you can see what the
money you withdrew went on. It never receives a statement and is left out of
balances and balance checks. Create an account (section 3) and tick **Cash
account (no bank import)**, then add the spending as manual entries.

Cash is counted once. The bank's cash withdrawal is the expense (category
*Miscellaneous*); if you do not want it to count as spending, set its **Type**
to *Savings / investment*. Expenses in the cash account are only for you to see
and filter: reports do not add them up, and say how many they left out. Income
in the cash account counts as income.

**Manual entry** (one movement not in any statement):

1. **Transactions** → **New manual entry**.
2. Fill in **Account**, **Date**, **Description**, **Amount**. Expenses are
   negative (`-2.50`); income is positive.
3. Choose **Type**, **Category**, **Cost center**.
4. Press **Create entry**.

On a possible-duplicate warning, tick **I understand and want to save anyway**,
then press **Apply anyway**. To change or delete an entry: **Edit a movement**.

**Template** (the same movement every month, not in the bank):

1. **Settings** → **Templates** → **+ Create template**.
2. Fill in the fields, **Day of month** and **Start month**.
3. Press **Create template**.

Months from the start month to today are created, and one more each month.
Never use a template for something in your bank statement.

## 9. Settings and backup

**Settings** has six sections: **Cost centers**, **Categories**, **Rules**,
**Templates**, **Recurring charges**, **Backup**. In **Rules** you can edit,
deactivate or delete rules; new ones come from **Validate**.

**Back up your data:**

1. **Settings** → **Backup**.
2. Press **Download backup**.
3. Your browser usually saves it in **Downloads** without asking; the page
   shows the file name. Move it somewhere safe, such as an external drive.

Do it after each monthly routine. The file holds all your financial data; keep
it private. Fiskal cannot restore a backup yet; keep the file anyway.

## 10. Questions

**Is my data sent anywhere?** No.

**Can I import a file twice?** Yes. Nothing is duplicated.

**Can I use another bank?** Fiskal reads Openbank and Revolut exports. More
banks will come later.

**Can I edit an imported amount or date?** No. You can edit the note, type,
category and cost center.

**I validated wrongly.** A rule's movement: **Send back to the queue**. A group:
**Return group to pending**. Any single movement: **Edit a movement**, change its
classification and confirm.

**Why will my month not close?** It has pending movements.

**Why is a movement missing in a report?** Reports skip pending, unclassified
and transfer movements.

**Why is my own category name not in Spanish?** Names you type are never
translated.

## 11. Problems

| Problem | What to do |
|---|---|
| `uv: command not found` | Install uv: [Installation](installation.md). |
| Browser shows nothing | Open `http://localhost:8501`. If that port was busy when you started Fiskal, try `8502` and up. If you closed the tab and cannot find it, press `Ctrl+C` in the terminal and start Fiskal again. |
| Upload refused or import error | Use the original bank file (Openbank `.xls`/`.html` or Revolut `.csv`). Do not re-save it. |
| Revolut import skipped rows | The import summary's **Warnings** list them (not completed, unusual product or unrecognized type). Only completed EUR rows are imported. |
| "adds movements to the closed months" | **Month close** → **Reopen month**, import, then close again. |
| "Create an account above…" | Create an account first (section 3). |
| "Choose a category before confirming." | Pick a category, then **Validate**. |
| Amount error on **Create entry** | Expenses are negative (`-30.00`), income positive. |
| Everything is in English | Change **Language** in the sidebar. |
| Page looks stuck | Reload the browser tab. Saved data is safe. |

Something not here? Report it at <https://github.com/Ibizus/fiskal/issues>
without real statements or screenshots of your finances.

See also the [usability test](usability-test.md) and the
[glossary](../GLOSSARY.md).
