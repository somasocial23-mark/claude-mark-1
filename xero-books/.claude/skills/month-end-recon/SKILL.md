---
name: month-end-recon
description: Do a client's month-end bank reconciliation from files (bank statement PDF or CSV + Xero's Account Transactions export), with no Xero API. Explains every difference and gives an exact to-do list for Xero. Use for "do the bank rec", "month-end recon", "reconcile November".
---

# Month-end bank reconciliation (no API)

Argument: client code, and the month (ask if not given). One client per session.

## 1. Get the two sides

**Bank side**, either:
- the PDF statement in `clients/<code>/inbox/`: extract it as a `bank_statement`
  document first (process-inbox skill, step 2), then run
  `python -m books check <code>`. The balance proof must pass. Use the document id.
- or the bank's CSV download: use its file path. If the CSV has no balance
  column, ask the person for the statement's opening and closing balance
  (from the PDF or online banking) and pass `--bank-opening` / `--bank-closing`.

**Xero side**: ask the person to export, if it's not already in `inbox/`:
> Xero > Accounting > Reports > **Account Transactions** > choose the bank
> account > date range from the **start of the previous month** to the end of
> this month (so last month's uncleared items show) > Update > Export > Excel.

## 2. Run it

```
python -m books recon <code> --bank <doc-id or bank.csv> --xero <export.xlsx> --from YYYY-MM-01 --to YYYY-MM-DD [--bank-opening X --bank-closing Y] [--xero-opening Z]
```
If it says the Xero opening balance wasn't found, ask the person for the bank
account's balance in Xero on the day before the export starts.

## 3. Explain, don't fudge

Read `clients/<code>/recon/<YYYY-MM>/recon.md` and tell the person:
- **Reconciled or not**, and the difference.
- **To do in Xero**: each bank line that isn't in Xero, and what it most
  likely is (bank charge -> bank fees, NETS fee, interest, a customer payment
  to match to an invoice, a supplier payment to match to a bill). Suggest the
  account from `xero/accounts.json` and `rules.md`, marked as a suggestion.
- **Outstanding**: which items are ordinary timing (paid at month end, cleared
  early next month) and which need a look (older than 30 days, flagged as
  possible duplicates or wrong amounts).
- If it doesn't reconcile: work through the notes, most likely cause first
  (an amount typed wrong in Xero, a transaction in the wrong bank account, a
  missing bank line, a wrong opening balance). Use the worksheet
  (`worksheet.csv`) to point at exact lines.

Never change numbers, invent transactions or call it reconciled to make it
balance. The person makes the fixes in Xero, re-exports, and you run it again
until the difference is 0.00.

## 4. Wrap up

Give a 3-line summary they can file with the month's working papers: period,
closing balances on both sides, reconciled (yes/no), items carried forward.
