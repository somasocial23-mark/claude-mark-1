"""Approve (a person signs) and publish (to Xero as DRAFT, or to CSV).

Guardrails:
  * approve only works on a document whose checks pass, and records a hash of
    exactly what was approved. If anything changes after approval (a person,
    Claude, or a poisoned PDF steering an agent), publish refuses.
  * publish re-runs every check, then asks Xero live whether the bill exists.
  * Bills go in as DRAFT (or SUBMITTED = awaiting approval). Never AUTHORISED.
  * Only fields from the checked JSON are sent. Nothing from free text is
    turned into an instruction.
"""

from __future__ import annotations

import csv
import io
from decimal import Decimal
from pathlib import Path

from books import store
from books.checks import D, Context, bank_totals, check_doc, parse_date, status_from


def build_bill_payload(doc: dict, contact_id: str, status: str = "DRAFT") -> dict:
    if status not in ("DRAFT", "SUBMITTED"):
        raise ValueError("status must be DRAFT or SUBMITTED")
    items = []
    for l in doc["lines"]:
        q = D(l.get("quantity", 1)) or Decimal(1)
        unit = D(l.get("unit_amount")) if l.get("unit_amount") is not None else (D(l["net"]) / q).quantize(Decimal("0.0001"))
        items.append({
            "Description": l.get("description") or "",
            "Quantity": float(q),
            "UnitAmount": float(unit),
            "AccountCode": l["account_code"],
            "TaxType": l["tax_type"],
            "TaxAmount": float(D(l.get("gst")) or 0),   # match the invoice to the cent
            "LineAmount": float(D(l["net"])),
        })
    inv = {
        "Type": "ACCPAY",
        "Contact": {"ContactID": contact_id},
        "InvoiceNumber": doc["invoice_number"],          # shown as the bill's Reference in Xero
        "Date": doc["invoice_date"],
        "LineAmountTypes": "Exclusive",
        "CurrencyCode": doc.get("currency") or "SGD",
        "Status": status,
        "LineItems": items,
    }
    if doc.get("due_date"):
        inv["DueDate"] = doc["due_date"]
    return inv


def run_checks(client, live_xero=None) -> list[tuple[Path, dict]]:
    """Re-check every open document and save status + issues."""
    docs = store.load_docs(client)
    all_docs = [d for _, d in docs]
    ctx = Context.for_client(client, other_docs=all_docs)
    for path, doc in docs:
        if doc.get("status") in ("published", "rejected"):
            continue
        _adopt_source_file(client, doc)
        issues = check_doc(doc, ctx)
        doc["issues"] = issues
        if doc.get("status") == "approved":
            if store.doc_hash(doc) != (doc.get("approval") or {}).get("hash"):
                doc["status"] = "needs_review"
                doc.pop("approval", None)
                doc["issues"].append({"level": "error", "code": "changed_after_approval",
                                      "message": "Document changed after it was approved. Approve again."})
        else:
            doc["status"] = status_from(issues)
        store.save_doc(path, doc)
    return docs


def _adopt_source_file(client, doc):
    """Move the source from inbox/ to files/ once it has a document, and hash it."""
    src = doc.get("source_file")
    if not src:
        return
    p = client.dir / src
    if p.parent.name == "inbox" and p.exists():
        sha = store.file_sha256(p)
        dest = client.files / f"{sha[:8]}-{p.name}"
        client.files.mkdir(exist_ok=True)
        p.rename(dest)
        doc["source_file"] = str(dest.relative_to(client.dir))
        doc["source_sha256"] = sha


def approve(client, doc_id: str, path: Path, doc: dict) -> list[dict]:
    """Mark approved. Returns the coding corrections a person made (for Learn)."""
    if doc.get("status") != "ready":
        raise SystemExit(f"{doc_id}: status is '{doc.get('status')}', only 'ready' documents can be approved. Run check first.")
    corrections = []
    for i, (line, sug) in enumerate(zip(doc.get("lines") or [], doc.get("suggested") or [])):
        changed = {k: {"from": sug.get(k), "to": line.get(k)}
                   for k in ("account_code", "tax_type") if sug.get(k) != line.get(k)}
        if changed:
            corrections.append({"client": client.code, "doc": doc_id,
                                "supplier": (doc.get("supplier") or {}).get("name"),
                                "line": i, "description": line.get("description"),
                                "changes": changed, "learned": False})
    doc["status"] = "approved"
    doc["approval"] = {"by": store.current_user(), "at": store.now_iso(), "hash": store.doc_hash(doc)}
    store.save_doc(path, doc)
    for c in corrections:
        client.append_jsonl("corrections.jsonl", c)
    client.audit("approve", doc=doc_id, hash=doc["approval"]["hash"],
                 total=(doc.get("totals") or {}).get("total"))
    return corrections


def publish_bill(client, xero, path: Path, doc: dict, status="DRAFT", dry_run=False) -> dict:
    doc_id = doc["id"]
    if doc.get("type") != "bill":
        raise SystemExit(f"{doc_id}: only bills are published to Xero. Use export-bank for statements.")
    if doc.get("status") != "approved":
        raise SystemExit(f"{doc_id}: not approved")
    if store.doc_hash(doc) != (doc.get("approval") or {}).get("hash"):
        raise SystemExit(f"{doc_id}: changed after approval. Refusing. Re-check and approve again.")
    ctx = Context.for_client(client, other_docs=[d for _, d in store.load_docs(client)])
    blocking = [i for i in check_doc(doc, ctx) if i["level"] in ("error", "review")]
    if blocking:
        raise SystemExit(f"{doc_id}: checks no longer pass: {blocking}")
    contact = ctx.xero_contact(doc["supplier"]["name"])
    payload = build_bill_payload(doc, contact["ContactID"], status=status)
    if dry_run:
        return payload
    existing = xero.find_bills(contact["ContactID"], doc["invoice_number"])
    if existing:
        raise SystemExit(f"{doc_id}: Xero already has {doc['invoice_number']} for this supplier "
                         f"({existing[0].get('Status')}). Not posting.")
    inv = xero.create_bill(payload, idempotency_key=f"xero-books-{doc['approval']['hash'][:40]}")
    attached = False
    src = client.dir / doc.get("source_file", "")
    if doc.get("source_file") and src.exists():
        xero.attach(inv["InvoiceID"], src)
        attached = True
    doc["status"] = "published"
    doc["xero"] = {"invoice_id": inv["InvoiceID"], "status": inv.get("Status"),
                   "published_at": store.now_iso(), "attachment": attached}
    store.save_doc(path, doc)
    client.audit("publish", doc=doc_id, invoice_id=inv["InvoiceID"], xero_status=inv.get("Status"))
    return inv


# ---------------------------------------------------------------------------
# CSV fallbacks (no API needed): Xero bill import and bank statement import
# ---------------------------------------------------------------------------

BILL_COLUMNS = ["*ContactName", "EmailAddress", "POAddressLine1", "POAddressLine2", "POAddressLine3",
                "POAddressLine4", "POCity", "PORegion", "POPostalCode", "POCountry", "*InvoiceNumber",
                "*InvoiceDate", "*DueDate", "Total", "InventoryItemCode", "*Description", "*Quantity",
                "*UnitAmount", "*AccountCode", "*TaxType", "TaxAmount", "TrackingName1", "TrackingOption1",
                "TrackingName2", "TrackingOption2", "Currency"]


def bills_csv(client, docs: list[dict]) -> str:
    """Xero 'Import bills' template. TaxType uses the tax rate's display name."""
    rates = {t["TaxType"]: t for t in client.xero_data("tax_rates") or []}
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=BILL_COLUMNS)
    w.writeheader()
    for doc in docs:
        due = doc.get("due_date") or doc["invoice_date"]
        for l in doc["lines"]:
            q = D(l.get("quantity", 1)) or Decimal(1)
            w.writerow({
                "*ContactName": doc["supplier"]["name"],
                "*InvoiceNumber": doc["invoice_number"],
                "*InvoiceDate": _dmy(doc["invoice_date"]), "*DueDate": _dmy(due),
                "*Description": l.get("description", ""), "*Quantity": q,
                "*UnitAmount": D(l.get("unit_amount")) if l.get("unit_amount") is not None else (D(l["net"]) / q),
                "*AccountCode": l["account_code"],
                "*TaxType": (rates.get(l["tax_type"]) or {}).get("Name", l["tax_type"]),
                "TaxAmount": D(l.get("gst")) or Decimal(0),
                "Currency": doc.get("currency") or client.base_currency,
            })
    return buf.getvalue()


def bank_csv(doc: dict) -> str:
    """Xero bank statement import: Date, Amount, Payee, Description, Reference.
    Money out is negative."""
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Date", "Amount", "Payee", "Description", "Reference"])
    for page in doc["pages"]:
        for l in page.get("lines") or []:
            amt = (D(l.get("money_in")) or Decimal(0)) - (D(l.get("money_out")) or Decimal(0))
            w.writerow([_dmy(l["date"]), f"{amt:.2f}", l.get("payee", ""), l.get("description", ""),
                        l.get("reference", "")])
    return buf.getvalue()


def _dmy(iso: str) -> str:
    d = parse_date(iso)
    return d.strftime("%d/%m/%Y") if d else iso
