import copy
import datetime as dt
import json
import shutil
from decimal import Decimal
from pathlib import Path

import pytest

from books import recon, store
from books import xero_files as xf
from books.checks import Context, check_bill, status_from

EXAMPLE = Path(__file__).resolve().parent.parent / "clients" / "_example"
SAMPLES = EXAMPLE / "samples"
XERO = SAMPLES / "xero-account-transactions-dbs-oct-nov-2026.xlsx"
BANK_CSV = SAMPLES / "dbs-current-nov-2026.csv"
NOV = (dt.date(2026, 11, 1), dt.date(2026, 11, 30))


def bank_csv_side():
    b = xf.read_bank_csv(BANK_CSV)
    b["opening"], b["closing"] = Decimal("25000.00"), Decimal("25897.85")
    return b


def test_reads_xero_account_transactions():
    x = xf.read_account_transactions(XERO)
    assert x["opening"] == Decimal("25000.00")
    assert x["closing"] == Decimal("24234.85")
    assert len(x["rows"]) == 8
    assert x["rows"][0]["amount"] == Decimal("-380.00")      # credit to bank = money out
    assert x["rows"][2]["amount"] == Decimal("1800.25")      # debit to bank = money in


def test_reads_bank_csv_newest_first():
    b = xf.read_bank_csv(BANK_CSV)
    assert len(b["lines"]) == 6
    assert b["lines"][0]["amount"] == Decimal("-25.00")
    assert "SERVICE CHARGE" in b["lines"][0]["description"]


def test_full_reconciliation_balances():
    r = recon.reconcile(bank_csv_side(), xf.read_account_transactions(XERO), *NOV)
    s = r["statement"]
    assert r["reconciled"] and s["difference"] == 0
    assert s["unpresented_payments"] == Decimal("-1688.00")
    assert [l["amount"] for l in r["bank_only"]] == [Decimal("-25.00")]
    assert any(m["kind"] == "1:n" and len(m["xero"]) == 2 for m in r["matches"])
    assert any("32 days" in n["message"] for n in r["notes"])   # stale cheque flagged


def test_recon_from_extracted_pdf_statement():
    doc = json.loads((EXAMPLE / "docs" / "bank-2026-11-dbs-0123.json").read_text())
    r = recon.reconcile(xf.bank_lines_from_doc(doc), xf.read_account_transactions(XERO), *NOV)
    assert r["reconciled"]


def test_wrong_amount_in_xero_shows_difference():
    x = xf.read_account_transactions(XERO)
    x["rows"][6]["amount"] = Decimal("4150.20")          # typo in Xero (4105.20)
    x["closing"] = None
    r = recon.reconcile(bank_csv_side(), x, *NOV)
    assert not r["reconciled"]
    # The typo leaves one unmatched line on each side, so nothing is hidden
    assert Decimal("4105.20") in [l["amount"] for l in r["bank_only"]]
    assert Decimal("4150.20") in [l["amount"] for l in r["outstanding"]]


def test_missing_bank_line_breaks_bank_proof():
    b = bank_csv_side()
    b["lines"] = b["lines"][1:]                             # drop the service charge
    r = recon.reconcile(b, xf.read_account_transactions(XERO), *NOV)
    assert not r["reconciled"]
    assert any("doesn't add up" in n["message"] for n in r["notes"])


def test_missing_xero_opening_is_reported():
    x = xf.read_account_transactions(XERO)
    x["opening"] = None
    r = recon.reconcile(bank_csv_side(), x, *NOV)
    assert not r["reconciled"] and r["statement"]["difference"] is None
    r = recon.reconcile(bank_csv_side(), x, *NOV, xero_opening=Decimal("25000"))
    assert r["reconciled"]


def test_many_bank_lines_to_one_xero():
    d = dt.date(2026, 11, 5)
    bank = [{"date": d, "amount": Decimal("100.00"), "description": "a", "reference": ""},
            {"date": d, "amount": Decimal("50.00"), "description": "b", "reference": ""}]
    xero = [{"date": d, "amount": Decimal("150.00"), "description": "c", "reference": ""}]
    m, ub, ux = recon.match(bank, xero)
    assert m[0]["kind"] == "n:1" and not ub and not ux


def test_amount_parsing():
    assert xf.amount("(1,234.50)") == Decimal("-1234.50")
    assert xf.amount("1,000.00 CR") == Decimal("1000.00")
    assert xf.amount("-") is None
    assert xf.date("03 Nov 2026") == dt.date(2026, 11, 3)
    assert xf.date("03/11/2026") == dt.date(2026, 11, 3)


# --- no-API setup: chart and contacts from Xero's CSV exports -----------------

def test_import_chart_and_contacts_then_bills_check(tmp_path, monkeypatch):
    accounts, taxes = xf.read_chart_csv(SAMPLES / "xero-chart-of-accounts.csv")
    assert {a["Code"]: a["Type"] for a in accounts}["090"] == "BANK"
    rates = {t["Name"]: t["EffectiveRate"] for t in taxes}
    assert rates["Standard-Rated Purchases"] == 9.0 and rates["No GST"] == 0.0
    contacts = xf.read_contacts_csv(SAMPLES / "xero-contacts.csv")
    assert contacts[0]["ContactID"] == "file:SP Services Ltd"

    # A bill coded with tax rate names (file mode) passes the same checks
    shutil.copytree(EXAMPLE, tmp_path / "demo")
    monkeypatch.setenv("BOOKS_HOME", str(tmp_path))
    client = store.load_client("demo")
    client.save_xero_data("accounts", accounts)
    client.save_xero_data("tax_rates", taxes)
    client.save_xero_data("contacts", contacts)
    client.save_xero_data("bills", [])
    doc = json.loads((client.docs / "bill-2026-11-sp-services-8812345.json").read_text())
    doc["lines"][0]["tax_type"] = "Standard-Rated Purchases"
    ctx = Context.for_client(client, other_docs=[], today=dt.date(2026, 12, 14))
    assert status_from(check_bill(doc, ctx)) == "ready"
