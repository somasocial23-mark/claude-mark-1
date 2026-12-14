"""Deterministic checks. Claude suggests; these decide whether a document is
fit for a person to approve.

Three levels:
    error   -> blocks approval. Fix the document (or the knowledge card).
    review  -> a person must look (low-confidence coding, NEEDS_REVIEW).
               Cleared by setting the line's confidence to "confirmed".
    warn    -> shown at approval time, does not block.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

CENT = Decimal("0.01")
NEEDS_REVIEW = "NEEDS_REVIEW"
DEAD_BILL_STATUSES = {"DELETED", "VOIDED"}

# Singapore GST registration numbers are either a UEN (e.g. 201912345K,
# T09LL1234A) or an "M"-style number (e.g. M2-1234567-8, MR-8500123-4).
_GST_RE = re.compile(
    r"^(\d{8}[A-Z]|\d{9}[A-Z]|[TSR]\d{2}[A-Z]{2}\d{4}[A-Z]|M[0-9A-Z]-?\d{7}-?[0-9A-Z])$"
)


def D(v) -> Decimal | None:
    if v is None or v == "":
        return None
    try:
        return Decimal(str(v).replace(",", "")).quantize(CENT)
    except InvalidOperation:
        return None


def parse_date(v) -> dt.date | None:
    if not v:
        return None
    try:
        return dt.date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


@dataclass
class Context:
    """Everything the checks know about the client and Xero."""
    base_currency: str = "SGD"
    stale_days: int = 60
    approval_limit: Decimal | None = None
    round_amount_threshold: Decimal = Decimal("5000")
    suppliers: list = field(default_factory=list)       # suppliers.yaml entries
    accounts: dict | None = None                         # code -> Xero account
    tax_rates: dict | None = None                        # TaxType -> Xero tax rate
    contacts: dict | None = None                         # ContactID -> Xero contact
    xero_bills: list = field(default_factory=list)       # recent ACCPAY bills
    other_docs: list = field(default_factory=list)       # other local docs
    today: dt.date = field(default_factory=dt.date.today)

    @classmethod
    def for_client(cls, client, other_docs=(), today=None) -> "Context":
        def by(key, rows):
            return None if rows is None else {r[key]: r for r in rows}
        limit = client.setting("approval_limit")
        return cls(
            base_currency=client.base_currency,
            stale_days=int(client.setting("stale_days", 60)),
            approval_limit=D(limit) if limit else None,
            round_amount_threshold=D(client.setting("round_amount_threshold", 5000)),
            suppliers=client.suppliers,
            accounts=by("Code", client.xero_data("accounts")),
            tax_rates=by("TaxType", client.xero_data("tax_rates")),
            contacts=by("ContactID", client.xero_data("contacts")),
            xero_bills=client.xero_data("bills") or [],
            other_docs=list(other_docs),
            today=today or dt.date.today(),
        )

    # --- supplier knowledge ---------------------------------------------
    def supplier_entry(self, name: str | None) -> dict | None:
        if not name:
            return None
        n = _norm(name)
        for s in self.suppliers:
            names = [s.get("name", "")] + list(s.get("aliases", []) or [])
            if any(_norm(x) == n for x in names if x):
                return s
        return None

    def xero_contact(self, name: str | None) -> dict | None:
        """Resolve a supplier to an existing Xero contact. Never creates one."""
        if self.contacts is None or not name:
            return None
        entry = self.supplier_entry(name)
        if entry and entry.get("xero_contact_id") in self.contacts:
            return self.contacts[entry["xero_contact_id"]]
        candidates = [name] + ([entry["name"]] + list(entry.get("aliases", []) or []) if entry else [])
        wanted = {_norm(c) for c in candidates if c}
        for c in self.contacts.values():
            if _norm(c.get("Name")) in wanted and c.get("ContactStatus", "ACTIVE") == "ACTIVE":
                return c
        return None


def _norm(s) -> str:
    return re.sub(r"[^a-z0-9]", "", str(s or "").lower())


def _issue(level, code, message, where=None):
    i = {"level": level, "code": code, "message": message}
    if where is not None:
        i["where"] = where
    return i


# ---------------------------------------------------------------------------
# Bills (accounts payable)
# ---------------------------------------------------------------------------

def check_bill(doc: dict, ctx: Context) -> list[dict]:
    issues: list[dict] = []
    add = lambda *a, **k: issues.append(_issue(*a, **k))

    sup = doc.get("supplier") or {}
    name = sup.get("name")
    totals = doc.get("totals") or {}
    lines = doc.get("lines") or []

    # 1. Required fields, and nothing silently filled.
    for f, v in (("supplier.name", name), ("invoice_number", doc.get("invoice_number")),
                 ("invoice_date", doc.get("invoice_date")), ("totals.total", totals.get("total"))):
        if v in (None, "", "UNREADABLE"):
            add("error", "missing_field", f"{f} is missing or unreadable")
    for f in doc.get("unreadable_fields") or []:
        add("error", "unreadable", f"Extractor could not read: {f}")
    if not lines:
        add("error", "no_lines", "Bill has no lines")

    # 2. Arithmetic, to the cent.
    net, gst, total = D(totals.get("net")), D(totals.get("gst")), D(totals.get("total"))
    line_net = sum((D(l.get("net")) or Decimal(0) for l in lines), Decimal(0))
    line_gst = sum((D(l.get("gst")) or Decimal(0) for l in lines), Decimal(0))
    if net is not None and line_net != net:
        add("error", "lines_net_mismatch", f"Lines net {line_net} != bill net {net}")
    if gst is not None and line_gst != gst:
        add("error", "lines_gst_mismatch", f"Lines GST {line_gst} != bill GST {gst}")
    if None not in (net, gst, total) and net + gst != total:
        add("error", "total_mismatch", f"Net {net} + GST {gst} != total {total}")
    for i, l in enumerate(lines):
        q, u, n = D(l.get("quantity", 1)), D(l.get("unit_amount")), D(l.get("net"))
        if n is None:
            add("error", "line_net_missing", "Line has no net amount", where=i)
        elif u is not None and q is not None and (q * u).quantize(CENT) != n:
            add("error", "line_qty_mismatch", f"{q} x {u} != {n}", where=i)

    # 3. Dates.
    inv_date, due = parse_date(doc.get("invoice_date")), parse_date(doc.get("due_date"))
    if doc.get("invoice_date") and not inv_date:
        add("error", "bad_date", f"invoice_date '{doc.get('invoice_date')}' is not YYYY-MM-DD")
    if inv_date:
        if inv_date > ctx.today:
            add("error", "future_date", f"Invoice dated in the future ({inv_date})")
        elif (ctx.today - inv_date).days > ctx.stale_days:
            add("warn", "stale", f"Invoice is {(ctx.today - inv_date).days} days old")
    if inv_date and due and due < inv_date:
        add("error", "due_before_date", "Due date is before the invoice date")

    # 4. Currency.
    cur = doc.get("currency") or ctx.base_currency
    if cur != ctx.base_currency:
        add("warn", "foreign_currency", f"Bill is in {cur}, not {ctx.base_currency}")

    # 5. Supplier: known, matched to Xero, identity unchanged.
    entry = ctx.supplier_entry(name)
    if name and not entry:
        add("review", "new_supplier", f"'{name}' is not in suppliers.yaml yet. Confirm and add it.")
    if ctx.contacts is None:
        add("error", "not_synced", "No Xero contacts loaded. Run: python -m books import-xero <client> --contacts <export.csv> (or sync, with the API)")
    elif name and not ctx.xero_contact(name):
        add("error", "no_xero_contact",
            f"No Xero contact matches '{name}'. Create it in Xero (or add xero_contact_id / an alias in suppliers.yaml), then sync.")
    gst_no = (sup.get("gst_reg_no") or "").replace(" ", "").upper()
    if gst is not None and gst > 0:
        if not gst_no:
            add("error", "no_gst_reg_no", "GST charged but no GST registration number on the invoice")
        elif not _GST_RE.match(gst_no):
            add("warn", "odd_gst_reg_no", f"GST registration number '{gst_no}' has an unusual format")
    if entry:
        known = (entry.get("gst_reg_no") or "").replace(" ", "").upper()
        if known and gst_no and known != gst_no:
            add("error", "gst_reg_no_changed", f"GST reg no {gst_no} differs from the known {known}")
        known_bank = _norm(entry.get("bank_account"))
        doc_bank = _norm(sup.get("bank_account"))
        if known_bank and doc_bank and known_bank != doc_bank:
            add("error", "bank_details_changed",
                "Supplier bank details differ from the knowledge card. Verify by phone before paying.")

    # 6. Coding: only accounts and tax types that exist; escape hatch respected.
    for i, l in enumerate(lines):
        acc, tax = l.get("account_code"), l.get("tax_type")
        conf = (l.get("confidence") or "").lower()
        if acc == NEEDS_REVIEW or tax == NEEDS_REVIEW:
            add("review", "needs_review", l.get("reason") or "Extractor was unsure", where=i)
            continue
        if conf in ("low", "medium"):
            add("review", "low_confidence", f"{conf} confidence: {l.get('reason', '')}".strip(), where=i)
        if ctx.accounts is None:
            add("error", "not_synced", "No chart of accounts loaded (import-xero --chart, or sync)", where=i)
        elif acc not in ctx.accounts:
            add("error", "unknown_account", f"Account '{acc}' is not in the chart", where=i)
        elif ctx.accounts[acc].get("Status", "ACTIVE") != "ACTIVE":
            add("error", "archived_account", f"Account '{acc}' is archived", where=i)
        elif ctx.accounts[acc].get("Type") == "BANK":
            add("error", "bank_account_coded", f"Account '{acc}' is a bank account", where=i)
        if ctx.tax_rates is None:
            continue
        rate = ctx.tax_rates.get(tax)
        if not rate:
            add("error", "unknown_tax_type", f"Tax type '{tax}' is not set up in Xero", where=i)
            continue
        pct = D(rate.get("EffectiveRate", 0)) or Decimal(0)
        ln, lg = D(l.get("net")), D(l.get("gst")) or Decimal(0)
        if ln is not None:
            expected = (ln * pct / 100).quantize(CENT)
            if abs(expected - lg) > Decimal("0.02"):
                add("error", "gst_rate_mismatch",
                    f"GST {lg} doesn't match {rate.get('Name', tax)} at {pct}% (expected {expected})", where=i)

    # 7. Duplicates: in Xero, and among documents already extracted.
    inv_no = _norm(doc.get("invoice_number"))
    contact = ctx.xero_contact(name) if ctx.contacts is not None else None
    for b in ctx.xero_bills:
        if b.get("Status") in DEAD_BILL_STATUSES:
            continue
        same_sup = (contact and b.get("ContactID") == contact.get("ContactID")) or _norm(b.get("ContactName")) == _norm(name)
        if not same_sup:
            continue
        if inv_no and _norm(b.get("InvoiceNumber")) == inv_no:
            add("error", "duplicate_in_xero", f"Already in Xero: bill {b.get('InvoiceNumber')} ({b.get('Status')})")
        elif total is not None and D(b.get("Total")) == total and _within(parse_date(b.get("Date")), inv_date, 30):
            add("warn", "same_amount_in_xero", f"Same supplier and amount in Xero within 30 days: {b.get('InvoiceNumber')}")
    for o in ctx.other_docs:
        if o is doc or o.get("id") == doc.get("id") or o.get("type") != "bill" or o.get("status") == "rejected":
            continue
        if _norm((o.get("supplier") or {}).get("name")) != _norm(name):
            continue
        if inv_no and _norm(o.get("invoice_number")) == inv_no:
            add("error", "duplicate_doc", f"Same invoice already extracted as {o.get('id')}")
        elif o.get("source_sha256") and o.get("source_sha256") == doc.get("source_sha256"):
            add("error", "duplicate_file", f"Same file already extracted as {o.get('id')}")
        elif total is not None and D((o.get("totals") or {}).get("total")) == total and \
                _within(parse_date(o.get("invoice_date")), inv_date, 30):
            add("warn", "same_amount_doc", f"Same supplier and amount within 30 days: {o.get('id')}")

    # 8. Red flags worth a second look (never a conclusion).
    if total is not None:
        if total >= ctx.round_amount_threshold and total % 100 == 0:
            add("warn", "round_amount", f"Round amount {total}")
        if ctx.approval_limit and ctx.approval_limit * Decimal("0.95") <= total < ctx.approval_limit:
            add("warn", "just_under_limit", f"{total} is just under the approval limit {ctx.approval_limit}")
    return issues


def _within(a, b, days) -> bool:
    return bool(a and b and abs((a - b).days) <= days)


# ---------------------------------------------------------------------------
# Bank statements
# ---------------------------------------------------------------------------

def check_bank_statement(doc: dict, ctx: Context) -> list[dict]:
    """Prove it: opening + in - out = closing, per line, per page and overall."""
    issues: list[dict] = []
    add = lambda *a, **k: issues.append(_issue(*a, **k))
    pages = doc.get("pages") or []
    if not pages:
        return [_issue("error", "no_pages", "Statement has no pages")]
    prev_close = None
    for pi, page in enumerate(pages):
        pno = page.get("page", pi + 1)
        bal = D(page.get("opening_balance"))
        if bal is None:
            add("error", "no_opening", f"Page {pno}: opening balance missing")
            continue
        if prev_close is not None and bal != prev_close:
            add("error", "page_break", f"Page {pno} opens at {bal} but previous page closed at {prev_close}")
        for li, line in enumerate(page.get("lines") or []):
            where = f"p{pno}:l{li + 1}"
            m_in, m_out = D(line.get("money_in")) or Decimal(0), D(line.get("money_out")) or Decimal(0)
            if not parse_date(line.get("date")):
                add("error", "bad_date", f"{where}: date '{line.get('date')}' unreadable", where=where)
            if "UNREADABLE" in str(line.values()):
                add("error", "unreadable", f"{where}: unreadable field", where=where)
            if (m_in and m_out) or (not m_in and not m_out):
                add("error", "in_out", f"{where}: needs exactly one of money_in / money_out", where=where)
            bal = bal + m_in - m_out
            stated = D(line.get("balance"))
            if stated is not None and stated != bal:
                add("error", "running_balance", f"{where}: running balance {bal} != stated {stated}", where=where)
                bal = stated  # resync so one error doesn't cascade
        close = D(page.get("closing_balance"))
        if close is None:
            add("error", "no_closing", f"Page {pno}: closing balance missing")
        elif close != bal:
            add("error", "page_proof", f"Page {pno}: computed closing {bal} != stated {close}")
        prev_close = close if close is not None else bal
    if D(doc.get("opening_balance")) is not None and D(doc.get("opening_balance")) != D(pages[0].get("opening_balance")):
        add("error", "file_opening", "Statement opening balance != first page opening balance")
    if D(doc.get("closing_balance")) is not None and D(doc.get("closing_balance")) != prev_close:
        add("error", "file_proof", f"Statement closing {doc.get('closing_balance')} != computed {prev_close}")
    if (doc.get("currency") or ctx.base_currency) != ctx.base_currency:
        add("warn", "foreign_currency", f"Statement is in {doc.get('currency')}")
    return issues


def bank_totals(doc: dict) -> dict:
    lines = [l for p in doc.get("pages") or [] for l in p.get("lines") or []]
    return {
        "lines": len(lines),
        "money_in": sum((D(l.get("money_in")) or Decimal(0) for l in lines), Decimal(0)),
        "money_out": sum((D(l.get("money_out")) or Decimal(0) for l in lines), Decimal(0)),
    }


# ---------------------------------------------------------------------------

def check_doc(doc: dict, ctx: Context) -> list[dict]:
    t = doc.get("type")
    if t == "bill":
        return check_bill(doc, ctx)
    if t == "bank_statement":
        return check_bank_statement(doc, ctx)
    return [_issue("error", "unknown_type", f"Unknown document type '{t}'")]


def status_from(issues: list[dict]) -> str:
    levels = {i["level"] for i in issues}
    return "needs_review" if levels & {"error", "review"} else "ready"
