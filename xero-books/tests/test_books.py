import copy
import csv
import datetime as dt
import io
import json
import shutil
from pathlib import Path

import pytest

from books import publish as pub
from books import store
from books.checks import Context, check_bank_statement, check_bill, status_from

EXAMPLE = Path(__file__).resolve().parent.parent / "clients" / "_example"
TODAY = dt.date(2026, 12, 14)


@pytest.fixture
def client(tmp_path, monkeypatch):
    shutil.copytree(EXAMPLE, tmp_path / "demo")
    monkeypatch.setenv("BOOKS_HOME", str(tmp_path))
    monkeypatch.setenv("BOOKS_USER", "tester")
    return store.load_client("demo")


def doc(client, doc_id):
    return json.loads((client.docs / f"{doc_id}.json").read_text())


def ctx(client, **kw):
    return Context.for_client(client, other_docs=[d for _, d in store.load_docs(client)], today=TODAY, **kw)


SP = "bill-2026-11-sp-services-8812345"
FD = "bill-2026-11-fresh-direct-fd-20931"
KB = "bill-2026-11-kopi-beans-kb-1088"
BANK = "bank-2026-11-dbs-0123"


def codes(issues):
    return {i["code"] for i in issues}


# --- bills -----------------------------------------------------------------

def test_clean_bill_is_ready(client):
    issues = check_bill(doc(client, SP), ctx(client))
    assert issues == []
    assert status_from(issues) == "ready"


def test_low_confidence_needs_review_until_confirmed(client):
    d = doc(client, FD)
    assert status_from(check_bill(d, ctx(client))) == "needs_review"
    d["lines"][1]["confidence"] = "confirmed"
    assert status_from(check_bill(d, ctx(client))) == "ready"


def test_duplicate_in_xero_blocks(client):
    assert "duplicate_in_xero" in codes(check_bill(doc(client, KB), ctx(client)))


def test_arithmetic_to_the_cent(client):
    d = doc(client, SP)
    d["totals"]["total"] = 450.01
    assert "total_mismatch" in codes(check_bill(d, ctx(client)))


def test_gst_rate_must_match_tax_type(client):
    d = doc(client, SP)
    d["lines"][0]["gst"] = 33.03          # 8%, old rate
    d["totals"]["gst"] = 33.03
    d["totals"]["total"] = 445.87
    assert "gst_rate_mismatch" in codes(check_bill(d, ctx(client)))


def test_invented_account_and_tax_type_blocked(client):
    d = doc(client, SP)
    d["lines"][0]["account_code"] = "999"
    d["lines"][0]["tax_type"] = "MADEUP"
    c = codes(check_bill(d, ctx(client)))
    assert {"unknown_account", "unknown_tax_type"} <= c


def test_bank_account_cannot_be_an_expense(client):
    d = doc(client, SP)
    d["lines"][0]["account_code"] = "090"
    assert "bank_account_coded" in codes(check_bill(d, ctx(client)))


def test_needs_review_escape_hatch(client):
    d = doc(client, SP)
    d["lines"][0]["account_code"] = "NEEDS_REVIEW"
    issues = check_bill(d, ctx(client))
    assert "needs_review" in codes(issues) and status_from(issues) == "needs_review"


def test_supplier_identity_changes_blocked(client):
    d = doc(client, FD)
    d["supplier"]["bank_account"] = "OCBC 999-111111-0"
    d["supplier"]["gst_reg_no"] = "201599999Z"
    c = codes(check_bill(d, ctx(client)))
    assert {"bank_details_changed", "gst_reg_no_changed"} <= c


def test_gst_without_registration_number(client):
    d = doc(client, SP)
    d["supplier"]["gst_reg_no"] = ""
    assert "no_gst_reg_no" in codes(check_bill(d, ctx(client)))


def test_unknown_supplier_never_auto_created(client):
    d = doc(client, SP)
    d["supplier"] = {"name": "Brand New Vendor Pte Ltd", "gst_reg_no": "202011111A"}
    c = codes(check_bill(d, ctx(client)))
    assert {"new_supplier", "no_xero_contact"} <= c


def test_local_duplicate_and_dates(client):
    d = copy.deepcopy(doc(client, SP))
    d["id"] = "another-copy"
    c = codes(check_bill(d, ctx(client)))
    assert "duplicate_doc" in c
    d["invoice_date"] = "2027-01-01"
    assert "future_date" in codes(check_bill(d, ctx(client)))


def test_red_flags(client):
    d = doc(client, KB)
    d["invoice_number"] = "KB-2000"
    d["lines"][0].update(quantity=1, unit_amount=9600, net=9600, gst=864)
    d["totals"] = {"net": 9600, "gst": 864, "total": 10464}
    client.config["approval_limit"] = 10500
    c = codes(check_bill(d, ctx(client)))
    assert "just_under_limit" in c


def test_not_synced_blocks(client):
    shutil.rmtree(client.xero_dir)
    assert "not_synced" in codes(check_bill(doc(client, SP), ctx(client)))


# --- bank statements ----------------------------------------------------------

def test_bank_statement_proves(client):
    assert check_bank_statement(doc(client, BANK), ctx(client)) == []


def test_bank_statement_proof_fails(client):
    d = doc(client, BANK)
    d["pages"][0]["lines"][1]["money_in"] = 3201.50   # misread digit
    c = codes(check_bank_statement(d, ctx(client)))
    assert "running_balance" in c


def test_bank_page_continuity(client):
    d = doc(client, BANK)
    d["pages"][1]["opening_balance"] = 26000
    assert "page_break" in codes(check_bank_statement(d, ctx(client)))


def test_bank_csv(client):
    rows = list(csv.reader(io.StringIO(pub.bank_csv(doc(client, BANK)))))
    assert rows[0] == ["Date", "Amount", "Payee", "Description", "Reference"]
    assert rows[1][:2] == ["03/11/2026", "-450.00"]
    assert len(rows) == 6


# --- approval and publishing --------------------------------------------------

def test_approve_requires_ready_and_logs_corrections(client):
    pub.run_checks(client)
    path = client.docs / f"{FD}.json"
    d = json.loads(path.read_text())
    with pytest.raises(SystemExit):
        pub.approve(client, FD, path, d)
    # a person reviews: the misc charge was a crate deposit -> recode, confirm
    client.config  # noqa
    d["lines"][1].update(account_code="469", confidence="confirmed")
    store.save_doc(path, d)
    pub.run_checks(client)
    d = json.loads(path.read_text())
    assert d["status"] == "ready"
    corr = pub.approve(client, FD, path, d)
    assert corr[0]["changes"]["account_code"] == {"from": "310", "to": "469"}
    assert client.read_jsonl("corrections.jsonl")[0]["learned"] is False
    assert client.read_jsonl("audit.jsonl")[0]["event"] == "approve"


def test_change_after_approval_is_caught(client):
    pub.run_checks(client)
    path = client.docs / f"{SP}.json"
    d = json.loads(path.read_text())
    pub.approve(client, SP, path, d)
    d = json.loads(path.read_text())
    d["lines"][0]["account_code"] = "469"          # tampering after sign-off
    store.save_doc(path, d)
    with pytest.raises(SystemExit, match="changed after approval"):
        pub.publish_bill(client, FakeXero(), path, d)
    pub.run_checks(client)
    assert json.loads(path.read_text())["status"] == "needs_review"


class FakeXero:
    def __init__(self, existing=()):
        self.created, self.attached, self.existing = [], [], list(existing)

    def find_bills(self, contact_id, number):
        return self.existing

    def create_bill(self, payload, idempotency_key):
        assert payload["Status"] == "DRAFT" and payload["Type"] == "ACCPAY"
        self.created.append((payload, idempotency_key))
        return {"InvoiceID": "new-invoice-id", "Status": "DRAFT"}

    def attach(self, invoice_id, path):
        self.attached.append((invoice_id, path.name))


def test_publish_draft_with_attachment(client):
    (client.files / "0f3a9c21-sp-services-nov.pdf").write_bytes(b"%PDF-1.4 fake")
    pub.run_checks(client)
    path = client.docs / f"{SP}.json"
    pub.approve(client, SP, path, json.loads(path.read_text()))
    x = FakeXero()
    d = json.loads(path.read_text())
    pub.publish_bill(client, x, path, d)
    payload, key = x.created[0]
    assert payload["Contact"]["ContactID"] == "11111111-1111-1111-1111-111111111111"
    assert payload["LineItems"][0]["TaxAmount"] == 37.16
    assert key.startswith("xero-books-")
    assert x.attached == [("new-invoice-id", "0f3a9c21-sp-services-nov.pdf")]
    d = json.loads(path.read_text())
    assert d["status"] == "published" and d["xero"]["invoice_id"] == "new-invoice-id"


def test_publish_refuses_if_xero_already_has_it(client):
    pub.run_checks(client)
    path = client.docs / f"{SP}.json"
    pub.approve(client, SP, path, json.loads(path.read_text()))
    with pytest.raises(SystemExit, match="already has"):
        pub.publish_bill(client, FakeXero(existing=[{"Status": "DRAFT"}]), path, json.loads(path.read_text()))


def test_payload_never_authorised(client):
    with pytest.raises(ValueError):
        pub.build_bill_payload(doc(client, SP), "x", status="AUTHORISED")


def test_inbox_file_adopted_and_hashed(client):
    (client.inbox / "new.pdf").write_bytes(b"%PDF-1.4 hello")
    d = doc(client, SP)
    d["source_file"] = "inbox/new.pdf"
    store.save_doc(client.docs / f"{SP}.json", d)
    pub.run_checks(client)
    d = doc(client, SP)
    assert d["source_file"].startswith("files/") and len(d["source_sha256"]) == 64
    assert not (client.inbox / "new.pdf").exists()
