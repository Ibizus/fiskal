# Usability test

A short test to find where a new user gets stuck with the
[user guide](usage.md) ([Spanish](usage.es.md)). Friction is noted, not fixed,
during the test. Use synthetic data only; never real statements.

## Facilitator set-up

Run from the `fiskal` folder. Use a temporary profile so the test never touches
real data:

```bash
mkdir -p /tmp/fiskal-test
uv run python tests/support/openbank_synthetic.py /tmp/fiskal-test/statement.xls --movements 60 --start-date 2024-01-02
```

Make the second file, with a monthly subscription, a price-changing monthly
charge and one double charge:

```bash
cat > /tmp/fiskal-test/make_recurring.py <<'PY'
from datetime import date
from pathlib import Path
from tests.support.openbank_synthetic import GenerationOptions, Movement, build_statement_html

rows = []
for m in (1, 2, 3, 4):
    rows.append((date(2024, m, 5), f"DirectDebit Demo Stream: REF {m:08d}", -1299))
    rows.append((date(2024, m, 20), f"Payment Example Store: REF {10 + m:08d}", -4000 - m * 137))
rows.append((date(2024, 4, 10), "Purchase Demo Shop: REF 00000091", -2350))
rows.append((date(2024, 4, 10), "Purchase Demo Shop: REF 00000092", -2350))
rows.append((date(2024, 4, 1), "Deposit Fictional Payroll: REF 00000093", 150000))
rows.sort(key=lambda r: r[0])
balance, movements = 100000, []
for day, text, cents in rows:
    balance += cents
    movements.append(Movement(day, day, text.ljust(100), cents, balance))
options = GenerationOptions(len(rows), rows[0][0], "1" * 20, 100000, 1)
html = build_statement_html(options, movements[::-1])
Path("/tmp/fiskal-test/recurring.xls").write_bytes(html.encode("iso-8859-1"))
PY
PYTHONPATH=. uv run python /tmp/fiskal-test/make_recurring.py
```

Start the app on the temporary profile:

```bash
FISKAL_DB_URL=sqlite:////tmp/fiskal-test/profile.db uv run streamlit run src/fiskal/ui/launcher.py
```

Give the user only the user guide and the two files. Delete `/tmp/fiskal-test`
afterwards.

**Rules for the session**

- Read each task aloud. Do not explain the app.
- Ask the user to think aloud.
- Do not help. After 3 minutes stuck, give one hint and mark it "helped".
- Note exact words, wrong clicks and long pauses.

## Tasks

| # | Task | Done when |
|---|---|---|
| 1 | Start Fiskal and switch the language to Spanish, then back to English. | Interface changes and changes back. |
| 2 | Create an account named "Everyday" in EUR. | Confirmation pops up. |
| 3 | Import `statement.xls` into "Everyday". | Import summary shown. |
| 4 | Say how many movements were added and how many are still pending. | Correct numbers from the summary. |
| 5 | Import the same file again. Say what happened. | Understands nothing was duplicated. |
| 6 | Validate 5 movements in **Validate**. | 5 fewer pending on Home. |
| 7 | Create a rule from one validated movement. | Rule saved; says how many others it validated. |
| 8 | Classify the rest with **By concept (guided)**. | Pending reaches 0 (or only singles left; validate them). |
| 9 | In **Transactions**, find all expenses of one category and give the total. | Correct total. |
| 10 | Close January 2024. | Month shows as closed. |
| 11 | Import `recurring.xls`. If it fails, find out why and fix it. | Understands January is closed, reopens it and imports. |
| 12 | Open **Recurring charges**. Mark the monthly subscription as recurring. | Subscription is in the confirmed list. |
| 13 | Find the possible double charge and dismiss it. | Alert moved to dismissed. |
| 14 | In **Reports**, open the yearly summary for 2024 and download it as CSV. | File saved. |
| 15 | Add a manual cash entry: coffee, `-2.50`, on a new cash account. | Entry in Transactions, marked Manual. |
| 16 | Create a monthly template: "Sports classes", `-30.00`, day 5, from January 2024. | Months appear in Transactions, marked Template. |
| 17 | Download a backup. | File saved; user says where. |
| 18 | Undo the last import (**Revert an import**). | Reverted, or understands why it is refused (closed month). |

Tasks build on each other. If the user is blocked, note it, then repeat the
set-up and continue from the next task.

## Observation sheet

Copy this table per session.

Date: ____ Tester: ____ Facilitator: ____ Guide used: English / Spanish

| # | Alone / Helped / Failed | Minutes | Where stuck or what they said | Wrong clicks | Guide helped? | Severity (1 minor – 3 blocker) |
|---|---|---|---|---|---|---|
| 1 | | | | | | |
| 2 | | | | | | |
| 3 | | | | | | |
| 4 | | | | | | |
| 5 | | | | | | |
| 6 | | | | | | |
| 7 | | | | | | |
| 8 | | | | | | |
| 9 | | | | | | |
| 10 | | | | | | |
| 11 | | | | | | |
| 12 | | | | | | |
| 13 | | | | | | |
| 14 | | | | | | |
| 15 | | | | | | |
| 16 | | | | | | |
| 17 | | | | | | |
| 18 | | | | | | |

**After the session**

- What was the most confusing word or screen?
- What would you not trust Fiskal to do?
- Would you use it monthly? Why or why not?
- Any step in the guide that was wrong, missing or too long?
