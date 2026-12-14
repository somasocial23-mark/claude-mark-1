# xero-books

A do-it-yourself version of what bookkeeping engines like tofu sell: Claude
reads your documents, codes them with each client's rules, checks the results,
learns from your corrections, and posts to Xero after you approve.

| tofu promise | here |
|---|---|
| **Collect** (email, WhatsApp, Drive, upload) | Drop files into `clients/<code>/inbox/` (point a synced Drive/Dropbox folder or an email-to-folder rule at it), or `books ingest`. Dedupes by file content. |
| **Extract** | Claude Code reads each PDF and writes one JSON per invoice or statement (`process-inbox` skill). |
| **Learn** (knowledge cards, corrections teach it) | `suppliers.yaml` + `rules.md` per client. Every coding change you make before approving is logged; the `learn-from-corrections` skill turns them into rule updates you confirm. |
| **Check** (confidence, validation, duplicates) | `books check`: maths to the cent, GST at the Xero tax rate, accounts and tax types must exist, GST reg no present, supplier bank details or GST number changed, duplicates against Xero and locally, stale or future dates, round amounts, just-under-limit amounts, bank statement balance proof per line and page. |
| **Publish after a person approves** | `books approve` (you only; Claude is blocked) records a hash of what you approved. `books publish` re-checks, asks Xero live whether the bill already exists, then posts it as a **DRAFT** bill with the PDF attached. Changed after approval means refused. |
| "What needs my review?" in Claude | Ask Claude in this folder; it runs `books status` / `show`. |

Bank statements become a Xero import CSV (`books export-bank`) only after the
balance proof passes. Xero's bank-feed API is restricted to approved partners,
so the import is a manual upload. Reconcile in Xero as usual.

## Setup (once, about 15 minutes)

You need: Python 3.10+, Claude Code, and a Xero login that can add apps.

```bash
cd xero-books
python -m pip install -r requirements.txt
python -m pytest -q                 # 24 tests, no Xero needed
```

**1. Create a Xero app** at https://developer.xero.com/app/manage
- Integration type: **Mobile or desktop app** (PKCE, no secret to store).
  A "Web app" also works; then also `export XERO_CLIENT_SECRET=...`.
- Redirect URI: `http://localhost:8723/callback`
- Copy the client id: `export XERO_CLIENT_ID=...` (put it in your shell profile).

**2. Log in and set up a client**
```bash
python -m books login                    # browser opens; tick your organisation(s)
python -m books init-client cafe --name "Cafe Group Pte Ltd"
python -m books connect cafe             # pick which Xero organisation is this client
python -m books sync cafe                # chart, tax rates, suppliers, last 120 days of bills
```
If login fails with `invalid_scope`, your app uses Xero's newer granular
scopes. Set e.g. `export XERO_SCOPES="offline_access accounting.invoices accounting.contacts.read accounting.settings.read accounting.attachments"`
and log in again. Tokens are kept in `~/.config/xero-books/token.json`
(outside the repo, readable only by you; Claude is denied access).

**3. Fill the knowledge card**: `clients/cafe/suppliers.yaml` and
`rules.md`. Start with your top 10 suppliers. `clients/_example/` shows the shape.

**4. Try it on a month you've already closed first.** Compare with your own
result before you use it on live books.

## The monthly loop

```bash
cd xero-books && claude
```
Then, in Claude Code:

1. `/process-inbox cafe`: Claude extracts and codes everything, runs the
   checks and tells you what's ready and what needs you.
2. `/review-queue cafe`: go through the flagged items together. You decide;
   Claude edits.
3. In your own terminal: `python -m books approve cafe all-ready`. You see
   each bill and confirm it.
4. In Claude: "publish the approved bills". Claude runs
   `python -m books publish cafe`; Claude Code asks you first. Bills land in
   Xero as drafts, ready for your usual approval there.
5. `/learn-from-corrections cafe`: next month starts from what you fixed.
6. Optional: `/chase-missing-docs cafe` drafts the WhatsApp and email to the client.

No API access? `python -m books export-bills cafe` writes a Xero bill-import
CSV of the approved bills instead (Business > Bills to pay > Import). Check
the column layout against your org's template the first time.

## Safety model, and its limits

- **Claude prepares, you sign.** `.claude/settings.json` denies Claude
  `books approve`, `books login`, `python -c`, curl/wget and web access, and
  makes it ask before `publish`, `sync` and `reject`. Together that breaks the
  "lethal trifecta": an agent reading untrusted PDFs has no way to send data
  out and no way to approve its own work.
- **The approval hash** makes any change after sign-off visible, and publish
  refuses it. It's tamper-evident, not tamper-proof: anything that can run
  arbitrary code as you could forge an approval. The permission rules are what
  stop Claude from doing that, so don't run Claude with permissions bypassed in this folder.
- **Xero side:** least-privilege scopes; only DRAFT or SUBMITTED bills, never
  AUTHORISED; never creates contacts; idempotency key per approval so a retry
  can't double-post; live duplicate check before every post.
- **Client data:** `clients/*` is git-ignored except the fake `_example`.
  Use Claude on a business plan (Team/Enterprise) with training off, get client
  consent where PDPA requires it, and keep one client per Claude session.
  `audit.jsonl` logs who approved, published and exported what, and when.

## Not built (yet)

- Email/WhatsApp ingestion. Use a forwarding rule or a synced folder into `inbox/`.
- Credit notes, multi-currency revaluation, tracking categories, receipts/spend money.
- Bank line coding and reconciliation (use Xero's bank rules).
- Chat questions about live Xero data ("unpaid bills from X"). For that, add
  Xero's official MCP server to Claude (read-only use recommended) alongside this.

## Files

```
books/        the CLI: checks.py (rules), publish.py (approve, publish, CSV), xero.py (OAuth + API)
.claude/      skills (process-inbox, review-queue, learn-from-corrections, chase-missing-docs) and permissions
CLAUDE.md     how Claude must behave in this folder
SCHEMA.md     the document JSON format
clients/      one folder per client (git-ignored); _example is fake data to try things on
tests/        pytest suite
```
