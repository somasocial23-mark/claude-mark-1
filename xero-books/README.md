# xero-books

A do-it-yourself version of what bookkeeping engines like tofu sell: Claude
reads your documents, codes them with each client's rules, checks the results,
learns from your corrections, and does the month-end bank reconciliation.
**No paid Xero API needed.** It works from the files Xero lets you export for
free. The API is optional.

## 1. Get it onto your MacBook

The code lives in your GitHub repo `claude-mark-1`, on branch
`claude/eloquent-curie-8gqg9p`. In Terminal on the Mac:

```bash
cd ~                                   # or wherever you keep projects
git clone https://github.com/somasocial23-mark/claude-mark-1.git   # first time only
cd claude-mark-1
git fetch origin && git checkout claude/eloquent-curie-8gqg9p && git pull
cd xero-books
python3 -m pip install -r requirements.txt
python3 -m pytest -q                   # should say: 34 passed
```
(Already have the repo? Skip the clone and just `cd` into it.)

Then open it in Claude: `claude` in that folder (Claude Code in Terminal), or
the Claude desktop app's **Code** tab with the `xero-books` folder selected.
The skills below appear as slash commands.

## 2. Month-end bank reconciliation (no API)

Each month you export two files and Claude does the rest.

1. **Bank statement**: the PDF (Claude reads it and proves it adds up), or
   your bank's CSV download.
2. **Xero**: Accounting > Reports > **Account Transactions** > pick the bank
   account > from the **start of last month** to the end of this month >
   Export > Excel.

Drop both into `clients/<code>/inbox/` and ask Claude: `/month-end-recon <code> November`.
Or run it yourself:

```bash
python3 -m books recon <code> --bank inbox/dbs-nov.csv --xero inbox/account-transactions.xlsx \
    --from 2026-11-01 --to 2026-11-30 --bank-opening 25000 --bank-closing 25897.85
```

You get `clients/<code>/recon/2026-11/recon.md` (the reconciliation statement
plus to-do list) and `worksheet.csv` (every line, matched or not):

| | SGD |
|---|---:|
| Balance per bank statement | 25,897.85 |
| Less: payments in Xero not yet in bank | -1,688.00 |
| **Adjusted bank balance** | **24,209.85** |
| Balance per Xero | 24,234.85 |
| Add/less: bank lines not yet in Xero (service charge) | -25.00 |
| **Adjusted Xero balance** | **24,209.85** |
| Difference | 0.00 |

What it does: checks the bank statement adds up; matches bank lines to Xero
by amount and date (within 5 days), including one deposit = several Xero
receipts (e.g. a NETS batch) and the reverse; builds the statement; lists what
to enter in Xero; flags old uncleared items, possible duplicates, and a bank
line and Xero line that look like the same transaction with different amounts
(a typo that would otherwise quietly "balance").

What it doesn't do: click **Reconcile** inside Xero. Xero only allows that in
its own screen (or via the API). The to-do list tells you exactly what to
create or match there.

Try it now on the fake sample data:
```bash
python3 -m books recon _example --bank clients/_example/samples/dbs-current-nov-2026.csv \
    --xero clients/_example/samples/xero-account-transactions-dbs-oct-nov-2026.xlsx \
    --from 2026-11-01 --to 2026-11-30 --bank-opening 25000 --bank-closing 25897.85
```

## 3. Bills (no API)

```bash
python3 -m books init-client cafe --name "Cafe Group Pte Ltd"
python3 -m books import-xero cafe --chart chart.csv --contacts contacts.csv
```
Exports: Accounting > Chart of accounts > **Export**; Contacts > **Export**.
Check `clients/cafe/xero/tax_rates.json` once: GST rates are guessed from the
tax rate names (Standard-Rated = 9%).

Then, in Claude:
1. `/process-inbox cafe`: extracts and codes every PDF in `inbox/`, runs the
   checks, and tells you what's ready and what needs you.
2. `/review-queue cafe`: go through flagged items together.
3. In your own terminal: `python3 -m books approve cafe all-ready` (you sign; Claude can't).
4. `python3 -m books export-bills cafe` gives a CSV for Xero > Bills to pay > Import.
5. `/learn-from-corrections cafe`: next month starts from what you fixed.
6. Optional: `/chase-missing-docs cafe` drafts the WhatsApp and email to the client.

The checks: maths to the cent, GST at the right rate, only accounts and tax
rates that exist in your Xero, GST registration number present, supplier bank
details or GST number changed, duplicates, stale or future dates, round amounts
and amounts just under your approval limit.

## 4. Optional: the Xero API

If you ever want bills posted straight into Xero as drafts with the PDF
attached, and duplicates checked live: create an app at
developer.xero.com (Mobile or desktop app, redirect
`http://localhost:8723/callback`), `export XERO_CLIENT_ID=...`, then
`books login`, `books connect <code>`, `books sync <code>`, and
`books publish <code>`. Everything else works the same.
Xero charges for some API tiers; check your plan before you rely on it.

## Safety

- **Claude prepares, you sign.** `.claude/settings.json` blocks Claude from
  `approve`, `login`, `python -c`, curl/wget and the web, and makes it ask
  before `publish`, `sync` and `reject`. A poisoned PDF can't make it send data
  out or approve its own work.
- **Approval is hashed**: any change after you sign is caught and refused.
  That's tamper-evident, not tamper-proof, so don't run Claude with
  permissions bypassed in this folder.
- **Client data stays out of git**: `clients/*` is ignored except the fake
  `_example`. Use Claude on a business plan with training off, get client
  consent where PDPA requires it, and keep one client per Claude session.
- `audit.jsonl` per client logs who approved, exported, published and
  reconciled what, and when.

## Not built (yet)

Email/WhatsApp collection (use a forwarding rule or a synced folder into
`inbox/`), credit notes, multi-currency, tracking categories, receivables
reconciliation.

## Files

```
books/          checks.py (rules)  recon.py (bank rec)  xero_files.py (read exports)
                publish.py (approve, export, publish)  xero.py (optional API)  cli.py
.claude/        skills: process-inbox, review-queue, learn-from-corrections,
                chase-missing-docs, month-end-recon; plus permissions
CLAUDE.md       how Claude must behave in this folder
SCHEMA.md       the document JSON format
clients/        one folder per client (git-ignored); _example is fake data
tests/          34 tests
```
