"""python -m books <command> ...   (run from the xero-books/ folder)

Setup        init-client, import-xero (no API)  |  login, connect, sync (API)
Collect      ingest
Check        check, status, show
Sign         approve, reject              (a person runs these, not Claude)
Publish      publish, export-bills, export-bank
Learn        corrections
Month end    recon                        (bank reconciliation from files, no API)
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import shutil
import sys
from pathlib import Path

import yaml

from books import publish as pub
from books import store
from books.checks import D, bank_totals

TEMPLATE_DIR = store.PROJECT_DIR / "clients" / "_example"


def _client(a):
    return store.load_client(a.client)


def _find(client, ids):
    docs = {d["id"]: (p, d) for p, d in store.load_docs(client)}
    if ids == ["all-ready"]:
        return [v for v in docs.values() if v[1].get("status") == "ready"]
    if ids == ["all-approved"]:
        return [v for v in docs.values() if v[1].get("status") == "approved"]
    missing = [i for i in ids if i not in docs]
    if missing:
        raise SystemExit(f"Unknown document(s): {', '.join(missing)}")
    return [docs[i] for i in ids]


def _confirm(prompt, yes):
    if yes:
        return True
    if not sys.stdin.isatty():
        raise SystemExit("Needs a person at the keyboard (or --yes).")
    return input(f"{prompt} [y/N] ").strip().lower() == "y"


# --- setup -------------------------------------------------------------------

def cmd_init_client(a):
    d = store.clients_root() / a.client
    if d.exists():
        raise SystemExit(f"{d} already exists")
    for sub in ("inbox", "files", "docs", "xero"):
        (d / sub).mkdir(parents=True)
    (d / "client.yaml").write_text(yaml.safe_dump({
        "name": a.name or a.client, "xero_tenant_id": None, "base_currency": "SGD",
        "gst_registered": True, "approval_limit": None, "round_amount_threshold": 5000,
        "stale_days": 60, "publish_status": "DRAFT"}, sort_keys=False))
    (d / "suppliers.yaml").write_text("# Knowledge card: one entry per supplier. Claude proposes changes; you confirm.\nsuppliers: []\n")
    shutil.copy(TEMPLATE_DIR / "rules.md", d / "rules.md")
    print(f"Created {d}. Next: python -m books connect {a.client}")


def cmd_login(a):
    from books import xero
    xero.login(open_browser=not a.no_browser)
    print("Logged in. Token saved outside the repo.")


def cmd_connect(a):
    from books import xero
    client = _client(a)
    orgs = xero.connections()
    if not orgs:
        raise SystemExit("No Xero organisations authorised. Run login again and tick the organisation.")
    for i, o in enumerate(orgs):
        print(f"  [{i}] {o.get('tenantName')}  ({o.get('tenantId')})")
    pick = a.index if a.index is not None else int(input("Which organisation is this client? ") or 0)
    cfg = yaml.safe_load((client.dir / "client.yaml").read_text())
    cfg["xero_tenant_id"] = orgs[pick]["tenantId"]
    cfg["xero_tenant_name"] = orgs[pick].get("tenantName")
    (client.dir / "client.yaml").write_text(yaml.safe_dump(cfg, sort_keys=False))
    print(f"{a.client} -> {orgs[pick].get('tenantName')}. Next: python -m books sync {a.client}")


def cmd_sync(a):
    from books import xero
    client = _client(a)
    x = xero.XeroClient(client.setting("xero_tenant_id"))
    since = dt.date.today() - dt.timedelta(days=a.days)
    client.save_xero_data("accounts", xero.slim_accounts(x.accounts()))
    client.save_xero_data("tax_rates", xero.slim_tax_rates(x.tax_rates()))
    client.save_xero_data("contacts", xero.slim_contacts(x.contacts()))
    client.save_xero_data("bills", xero.slim_bills(x.bills_since(since)))
    client.save_xero_data("synced", {"at": store.now_iso(), "bills_since": since.isoformat()})
    for n in ("accounts", "tax_rates", "contacts", "bills"):
        print(f"  {n:10} {len(client.xero_data(n))}")


# --- collect -----------------------------------------------------------------

def cmd_ingest(a):
    """Copy files into the inbox, skipping anything already seen (by content)."""
    client = _client(a)
    seen = {d.get("source_sha256") for _, d in store.load_docs(client)}
    seen |= {store.file_sha256(p) for p in client.inbox.glob("*") if p.is_file()}
    for f in map(Path, a.files):
        sha = store.file_sha256(f)
        if sha in seen:
            print(f"  skip (already have it): {f.name}")
            continue
        shutil.copy2(f, client.inbox / f.name)
        seen.add(sha)
        print(f"  + {f.name}")


# --- check -------------------------------------------------------------------

def cmd_check(a):
    client = _client(a)
    pub.run_checks(client)
    cmd_status(a)


def _summary(doc):
    if doc.get("type") == "bank_statement":
        t = bank_totals(doc)
        return f"{doc.get('bank', '')} {doc.get('account', '')}".strip(), f"{t['lines']} lines"
    return (doc.get("supplier") or {}).get("name", "?"), f"{doc.get('currency', '')} {D((doc.get('totals') or {}).get('total'))}"


def cmd_status(a):
    client = _client(a)
    docs = store.load_docs(client)
    inbox = [p.name for p in client.inbox.glob("*") if p.is_file()]
    if inbox:
        print(f"Inbox, not yet extracted: {len(inbox)}  ({', '.join(inbox[:5])}{' ...' if len(inbox) > 5 else ''})")
    if not docs:
        print("No documents yet.")
        return
    print(f"{'id':34} {'type':6} {'who':28} {'amount':>14}  {'status':12} E/R/W")
    for _, d in docs:
        who, amt = _summary(d)
        lv = [i["level"] for i in d.get("issues") or []]
        print(f"{d['id'][:34]:34} {d.get('type', '')[:6]:6} {who[:28]:28} {amt:>14}  "
              f"{d.get('status', ''):12} {lv.count('error')}/{lv.count('review')}/{lv.count('warn')}")
    counts = {}
    for _, d in docs:
        counts[d.get("status")] = counts.get(d.get("status"), 0) + 1
    print("  " + ", ".join(f"{k}: {v}" for k, v in sorted(counts.items(), key=lambda kv: str(kv[0]))))


def _print_doc(d):
    who, amt = _summary(d)
    print(f"\n== {d['id']}  [{d.get('status')}]  {who}  {amt}")
    if d.get("type") == "bill":
        print(f"   invoice {d.get('invoice_number')}  date {d.get('invoice_date')}  due {d.get('due_date')}  "
              f"GST no {(d.get('supplier') or {}).get('gst_reg_no')}")
        for i, l in enumerate(d.get("lines") or []):
            print(f"   {i}: {l.get('description', '')[:40]:40} net {l.get('net'):>10}  gst {l.get('gst'):>8}  "
                  f"-> {l.get('account_code')} / {l.get('tax_type')}  ({l.get('confidence')})")
    elif d.get("type") == "bank_statement":
        t = bank_totals(d)
        print(f"   opening {d.get('opening_balance')}  in {t['money_in']}  out {t['money_out']}  closing {d.get('closing_balance')}")
    for i in d.get("issues") or []:
        where = f" [line {i['where']}]" if "where" in i else ""
        print(f"   {i['level'].upper():6} {i['code']}{where}: {i['message']}")
    print(f"   source: {d.get('source_file')}")


def cmd_show(a):
    for _, d in _find(_client(a), a.ids):
        _print_doc(d)


# --- sign ----------------------------------------------------------------------

def cmd_approve(a):
    client = _client(a)
    pub.run_checks(client)
    for path, doc in _find(client, a.ids):
        _print_doc(doc)
        if doc.get("status") != "ready":
            print("   -> not ready, skipped")
            continue
        if not _confirm(f"Approve {doc['id']}?", a.yes):
            print("   -> skipped")
            continue
        corr = pub.approve(client, doc["id"], path, doc)
        print(f"   -> approved by {store.current_user()}" + (f"; {len(corr)} correction(s) logged for learning" if corr else ""))


def cmd_reject(a):
    client = _client(a)
    for path, doc in _find(client, a.ids):
        doc["status"] = "rejected"
        doc["rejected"] = {"by": store.current_user(), "at": store.now_iso(), "reason": a.reason}
        store.save_doc(path, doc)
        client.audit("reject", doc=doc["id"], reason=a.reason)
        print(f"rejected {doc['id']}")


# --- publish -------------------------------------------------------------------

def cmd_publish(a):
    client = _client(a)
    targets = _find(client, a.ids or ["all-approved"])
    targets = [(p, d) for p, d in targets if d.get("type") == "bill"]
    if not targets:
        print("Nothing approved to publish.")
        return
    status = a.status or client.setting("publish_status", "DRAFT")
    if a.dry_run:
        for p, d in targets:
            print(json.dumps(pub.publish_bill(client, None, p, d, status=status, dry_run=True), indent=2))
        return
    from books import xero
    x = xero.XeroClient(client.setting("xero_tenant_id"))
    total = sum((D((d.get("totals") or {}).get("total")) for _, d in targets), D(0))
    if not _confirm(f"Post {len(targets)} bill(s), total {total}, to "
                    f"{client.setting('xero_tenant_name') or 'Xero'} as {status}?", a.yes):
        return
    for p, d in targets:
        inv = pub.publish_bill(client, x, p, d, status=status)
        print(f"  {d['id']} -> Xero {inv.get('InvoiceID')} ({inv.get('Status')})")


def cmd_export_bills(a):
    client = _client(a)
    docs = [d for _, d in _find(client, a.ids or ["all-approved"]) if d.get("type") == "bill"]
    if not docs:
        raise SystemExit("No approved bills to export.")
    out = Path(a.out or f"{a.client}-bills-{dt.date.today()}.csv")
    out.write_text(pub.bills_csv(client, docs))
    client.audit("export_bills", docs=[d["id"] for d in docs], file=str(out))
    print(f"Wrote {out} ({len(docs)} bills). Import in Xero: Business > Bills to pay > Import.")


def cmd_export_bank(a):
    client = _client(a)
    pub.run_checks(client)
    (path, doc), = _find(client, [a.id])
    if doc.get("type") != "bank_statement":
        raise SystemExit("Not a bank statement")
    errors = [i for i in doc.get("issues") or [] if i["level"] == "error"]
    if errors:
        _print_doc(doc)
        raise SystemExit("Balance proof fails. Fix the extraction before exporting.")
    out = Path(a.out or f"{a.client}-{doc['id']}.csv")
    out.write_text(pub.bank_csv(doc))
    t = bank_totals(doc)
    client.audit("export_bank", doc=doc["id"], file=str(out))
    print(f"Wrote {out}: {t['lines']} lines, in {t['money_in']}, out {t['money_out']}. "
          f"Check these against the statement, then import in Xero: Bank account > Import a statement.")


# --- learn ---------------------------------------------------------------------

def cmd_corrections(a):
    client = _client(a)
    rows = client.read_jsonl("corrections.jsonl")
    if a.mark_learned:
        p = client.dir / "corrections.jsonl"
        p.write_text("".join(json.dumps({**r, "learned": True}) + "\n" for r in rows))
        print(f"Marked {len(rows)} correction(s) as learned.")
        return
    pending = [r for r in rows if not r.get("learned")]
    print(json.dumps(pending, indent=2) if pending else "No corrections waiting to be learned.")


# --- no-API mode: Xero's free exports ----------------------------------------------

def cmd_import_xero(a):
    """Load chart of accounts / contacts from Xero's CSV exports instead of the API."""
    from books import xero_files as xf
    client = _client(a)
    if not (a.chart or a.contacts):
        raise SystemExit("Give --chart and/or --contacts (CSV files exported from Xero).")
    if a.chart:
        accounts, taxes = xf.read_chart_csv(a.chart)
        # keep any tax rate you've already corrected by hand
        old = {t["TaxType"]: t for t in client.xero_data("tax_rates") or []}
        taxes = [old[t["TaxType"]] if t["TaxType"] in old and not old[t["TaxType"]].get("guessed") else t for t in taxes]
        client.save_xero_data("accounts", accounts)
        client.save_xero_data("tax_rates", taxes)
        print(f"  accounts   {len(accounts)}")
        print(f"  tax rates  {len(taxes)}  (rates are guessed from the names: check xero/tax_rates.json,"
              f" fix any wrong EffectiveRate and set \"guessed\": false)")
        for t in taxes:
            print(f"      {t['EffectiveRate']:>5}%  {t['Name']}{'  (guessed)' if t.get('guessed') else ''}")
    if a.contacts:
        contacts = xf.read_contacts_csv(a.contacts)
        client.save_xero_data("contacts", contacts)
        print(f"  contacts   {len(contacts)}")
    if not client.xero_data("bills"):
        client.save_xero_data("bills", [])
    client.save_xero_data("synced", {"at": store.now_iso(), "source": "files"})
    client.audit("import_xero", chart=a.chart, contacts=a.contacts)


def cmd_recon(a):
    from books import recon, xero_files as xf
    client = _client(a)
    # bank side: a Claude-extracted statement document, or the bank's CSV
    if (client.docs / f"{a.bank}.json").exists():
        pub.run_checks(client)
        (_, doc), = _find(client, [a.bank])
        if any(i["level"] == "error" for i in doc.get("issues") or []):
            _print_doc(doc)
            raise SystemExit("The statement's balance proof fails. Fix the extraction first.")
        bank_side = xf.bank_lines_from_doc(doc)
    else:
        bank_side = xf.read_bank_csv(a.bank)
    if a.bank_opening is not None:
        bank_side["opening"] = D(a.bank_opening)
    if a.bank_closing is not None:
        bank_side["closing"] = D(a.bank_closing)
    xero_side = xf.read_account_transactions(a.xero)

    dates = [l["date"] for l in bank_side["lines"] if l["date"]]
    p_from = xf.date(a.date_from) if a.date_from else bank_side.get("from") or (min(dates) if dates else None)
    p_to = xf.date(a.date_to) if a.date_to else bank_side.get("to") or (max(dates) if dates else None)
    if not (p_from and p_to):
        raise SystemExit("Couldn't tell the period. Give --from and --to (YYYY-MM-DD).")

    r = recon.reconcile(bank_side, xero_side, p_from, p_to,
                        xero_opening=D(a.xero_opening) if a.xero_opening is not None else None,
                        window_days=a.window)
    out = client.dir / "recon" / f"{p_to:%Y-%m}"
    out.mkdir(parents=True, exist_ok=True)
    md = recon.to_markdown(r, client.setting("name", client.code))
    (out / "recon.md").write_text(md)
    import csv as _csv
    with open(out / "worksheet.csv", "w", newline="") as f:
        _csv.writer(f).writerows(recon.to_rows(r))
    client.audit("recon", period=f"{p_from}..{p_to}", reconciled=r["reconciled"],
                 difference=r["statement"]["difference"], bank_file=a.bank, xero_file=a.xero)
    print(md.split("## Matched")[0].rstrip())
    print(f"\nSaved: {out/'recon.md'} and {out/'worksheet.csv'}")


# -----------------------------------------------------------------------------

def main(argv=None):
    p = argparse.ArgumentParser(prog="books", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    def c(name, fn, client=True, **kw):
        sp = sub.add_parser(name, **kw)
        if client:
            sp.add_argument("client")
        sp.set_defaults(fn=fn)
        return sp

    sp = c("init-client", cmd_init_client, help="create a client folder"); sp.add_argument("--name")
    sp = c("login", cmd_login, client=False, help="connect to Xero (browser)"); sp.add_argument("--no-browser", action="store_true")
    sp = c("connect", cmd_connect, help="pick the Xero organisation for a client"); sp.add_argument("--index", type=int)
    sp = c("sync", cmd_sync, help="pull chart, tax rates, contacts, recent bills"); sp.add_argument("--days", type=int, default=120)
    sp = c("ingest", cmd_ingest, help="copy files into the inbox (dedupes)"); sp.add_argument("files", nargs="+")
    c("check", cmd_check, help="run all checks and show the queue")
    c("status", cmd_status, help="show the queue")
    sp = c("show", cmd_show, help="show documents with issues"); sp.add_argument("ids", nargs="+")
    sp = c("approve", cmd_approve, help="PERSON ONLY: sign off ready documents"); sp.add_argument("ids", nargs="+"); sp.add_argument("--yes", action="store_true")
    sp = c("reject", cmd_reject, help="reject documents"); sp.add_argument("ids", nargs="+"); sp.add_argument("--reason", required=True)
    sp = c("publish", cmd_publish, help="post approved bills to Xero as DRAFT")
    sp.add_argument("ids", nargs="*"); sp.add_argument("--dry-run", action="store_true"); sp.add_argument("--yes", action="store_true")
    sp.add_argument("--status", choices=["DRAFT", "SUBMITTED"])
    sp = c("export-bills", cmd_export_bills, help="approved bills -> Xero import CSV"); sp.add_argument("ids", nargs="*"); sp.add_argument("--out")
    sp = c("export-bank", cmd_export_bank, help="bank statement -> Xero import CSV"); sp.add_argument("id"); sp.add_argument("--out")
    sp = c("corrections", cmd_corrections, help="coding corrections waiting to be learned"); sp.add_argument("--mark-learned", action="store_true")
    sp = c("import-xero", cmd_import_xero, help="no API: load chart/contacts from Xero CSV exports")
    sp.add_argument("--chart"); sp.add_argument("--contacts")
    sp = c("recon", cmd_recon, help="month-end bank reconciliation from files (no API)")
    sp.add_argument("--bank", required=True, help="bank statement document id, or the bank's CSV")
    sp.add_argument("--xero", required=True, help="Xero Account Transactions export (xlsx/csv) for the bank account")
    sp.add_argument("--from", dest="date_from"); sp.add_argument("--to", dest="date_to")
    sp.add_argument("--xero-opening", help="Xero bank balance before the export's first date, if the export has no opening row")
    sp.add_argument("--bank-opening"); sp.add_argument("--bank-closing")
    sp.add_argument("--window", type=int, default=5, help="days a payment may take to clear (default 5)")

    a = p.parse_args(argv)
    try:
        a.fn(a)
    except Exception as e:  # keep tracebacks out of the way for day-to-day use
        from books.xero import XeroError
        if isinstance(e, XeroError):
            raise SystemExit(f"Xero: {e}")
        raise
    return 0
