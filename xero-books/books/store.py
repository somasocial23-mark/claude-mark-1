"""Where things live on disk, and how documents are read and written.

Layout of one client (all client data is git-ignored except _example):

    clients/<code>/
        client.yaml        settings: name, Xero tenant, currency, limits
        suppliers.yaml     knowledge card: one entry per supplier
        rules.md           knowledge card: free-text coding rules
        inbox/             drop new PDFs here (Collect)
        files/             source PDFs once extracted (renamed, never edited)
        docs/<id>.json     one extracted document each (Extract)
        xero/*.json        chart, tax rates, contacts, recent bills (sync)
        corrections.jsonl  coding changes a person made (Learn)
        audit.jsonl        who approved / published what, and when
"""

from __future__ import annotations

import datetime as dt
import getpass
import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

import yaml

PROJECT_DIR = Path(__file__).resolve().parent.parent


def clients_root() -> Path:
    return Path(os.environ.get("BOOKS_HOME", PROJECT_DIR / "clients"))


# Fields that describe the document itself. Everything else (status, issues,
# approval, xero ids) is workflow state. The approval hash covers only these,
# so any change to what will be posted after approval is caught.
BUSINESS_FIELDS = (
    "type", "source_sha256", "supplier", "invoice_number", "invoice_date",
    "due_date", "currency", "lines", "totals", "bank", "account", "period",
    "pages", "opening_balance", "closing_balance",
)

STATUSES = ("extracted", "needs_review", "ready", "approved", "published", "rejected")


@dataclass
class Client:
    code: str
    dir: Path
    config: dict
    suppliers: list
    rules: str

    # --- paths -----------------------------------------------------------
    @property
    def inbox(self) -> Path: return self.dir / "inbox"
    @property
    def files(self) -> Path: return self.dir / "files"
    @property
    def docs(self) -> Path: return self.dir / "docs"
    @property
    def xero_dir(self) -> Path: return self.dir / "xero"

    # --- settings with defaults -------------------------------------------
    def setting(self, key, default=None):
        return self.config.get(key, default)

    @property
    def base_currency(self) -> str:
        return self.setting("base_currency", "SGD")

    # --- synced Xero data ---------------------------------------------------
    def xero_data(self, name: str):
        p = self.xero_dir / f"{name}.json"
        if not p.exists():
            return None
        return json.loads(p.read_text())

    def save_xero_data(self, name: str, data) -> None:
        self.xero_dir.mkdir(parents=True, exist_ok=True)
        (self.xero_dir / f"{name}.json").write_text(json.dumps(data, indent=2, default=str))

    # --- logs -------------------------------------------------------------
    def append_jsonl(self, name: str, record: dict) -> None:
        record = {"at": now_iso(), **record}
        with open(self.dir / name, "a") as f:
            f.write(json.dumps(record, default=str) + "\n")

    def read_jsonl(self, name: str) -> list[dict]:
        p = self.dir / name
        if not p.exists():
            return []
        return [json.loads(l) for l in p.read_text().splitlines() if l.strip()]

    def audit(self, event: str, **kw) -> None:
        self.append_jsonl("audit.jsonl", {"event": event, "user": current_user(), **kw})


def load_client(code: str) -> Client:
    d = clients_root() / code
    if not (d / "client.yaml").exists():
        raise SystemExit(f"No client '{code}' (expected {d/'client.yaml'}). Run: python -m books init-client {code}")
    config = yaml.safe_load((d / "client.yaml").read_text()) or {}
    sup_path = d / "suppliers.yaml"
    suppliers = (yaml.safe_load(sup_path.read_text()) or {}).get("suppliers", []) if sup_path.exists() else []
    rules = (d / "rules.md").read_text() if (d / "rules.md").exists() else ""
    return Client(code=code, dir=d, config=config, suppliers=suppliers or [], rules=rules)


def load_docs(client: Client) -> list[tuple[Path, dict]]:
    out = []
    for p in sorted(client.docs.glob("*.json")):
        out.append((p, json.loads(p.read_text())))
    return out


def save_doc(path: Path, doc: dict) -> None:
    path.write_text(json.dumps(doc, indent=2, ensure_ascii=False, default=str) + "\n")


def business_view(doc: dict) -> dict:
    return {k: doc.get(k) for k in BUSINESS_FIELDS if k in doc}


def doc_hash(doc: dict) -> str:
    canon = json.dumps(business_view(doc), sort_keys=True, ensure_ascii=False, default=str)
    return hashlib.sha256(canon.encode()).hexdigest()


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 16), b""):
            h.update(chunk)
    return h.hexdigest()


def now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def current_user() -> str:
    return os.environ.get("BOOKS_USER") or getpass.getuser()
