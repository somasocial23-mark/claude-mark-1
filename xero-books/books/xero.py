"""Xero: OAuth 2.0 login (auth code + PKCE) and the handful of API calls we need.

Set up once at https://developer.xero.com/app/manage :
  * New app, integration type "Mobile or desktop app" (PKCE, no secret) or
    "Web app" (then also set XERO_CLIENT_SECRET).
  * Redirect URI: http://localhost:8723/callback
  * export XERO_CLIENT_ID=...

Tokens are stored outside the repo in ~/.config/xero-books/token.json (0600).
"""

from __future__ import annotations

import base64
import datetime as dt
import hashlib
import http.server
import json
import os
import secrets
import threading
import time
import urllib.parse
import webbrowser
from pathlib import Path

import requests

AUTH_URL = "https://login.xero.com/identity/connect/authorize"
TOKEN_URL = "https://identity.xero.com/connect/token"
CONNECTIONS_URL = "https://api.xero.com/connections"
API = "https://api.xero.com/api.xro/2.0"
REDIRECT_PORT = int(os.environ.get("XERO_REDIRECT_PORT", "8723"))
REDIRECT_URI = f"http://localhost:{REDIRECT_PORT}/callback"

# Least privilege: read settings + contacts, write bills + attachments.
# If Xero says invalid_scope (newer apps use granular scopes), set XERO_SCOPES,
# e.g. "offline_access accounting.invoices accounting.contacts.read
#       accounting.settings.read accounting.attachments".
DEFAULT_SCOPES = ("offline_access accounting.transactions accounting.contacts.read "
                  "accounting.settings.read accounting.attachments")


class XeroError(RuntimeError):
    pass


# ---------------------------------------------------------------------------
# Tokens
# ---------------------------------------------------------------------------

class TokenStore:
    def __init__(self, path: Path | None = None):
        self.path = path or Path(os.environ.get(
            "XERO_TOKEN_FILE", Path.home() / ".config" / "xero-books" / "token.json"))

    def load(self) -> dict | None:
        return json.loads(self.path.read_text()) if self.path.exists() else None

    def save(self, tok: dict) -> None:
        tok = dict(tok)
        tok["expires_at"] = time.time() + int(tok.get("expires_in", 1800)) - 60
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(tok, indent=2))
        os.chmod(self.path, 0o600)


def _client_id() -> str:
    cid = os.environ.get("XERO_CLIENT_ID")
    if not cid:
        raise XeroError("Set XERO_CLIENT_ID (from your app at developer.xero.com).")
    return cid


def _token_request(data: dict) -> dict:
    data = dict(data, client_id=_client_id())
    auth = None
    if os.environ.get("XERO_CLIENT_SECRET"):
        auth = (_client_id(), os.environ["XERO_CLIENT_SECRET"])
        data.pop("client_id")
    r = requests.post(TOKEN_URL, data=data, auth=auth, timeout=30)
    if r.status_code != 200:
        raise XeroError(f"Token request failed ({r.status_code}): {r.text[:300]}")
    return r.json()


def login(store: TokenStore | None = None, open_browser: bool = True) -> dict:
    """Interactive browser login. Run by a person, once; refresh is automatic after."""
    store = store or TokenStore()
    verifier = secrets.token_urlsafe(64)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    state = secrets.token_urlsafe(16)
    url = AUTH_URL + "?" + urllib.parse.urlencode({
        "response_type": "code", "client_id": _client_id(), "redirect_uri": REDIRECT_URI,
        "scope": os.environ.get("XERO_SCOPES", DEFAULT_SCOPES), "state": state,
        "code_challenge": challenge, "code_challenge_method": "S256",
    })
    got: dict = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            got.update({k: v[0] for k, v in q.items()})
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(b"xero-books: login received. You can close this tab.")

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("localhost", REDIRECT_PORT), Handler)
    t = threading.Thread(target=srv.handle_request, daemon=True)
    t.start()
    print("Open this URL to connect Xero (it should open by itself):\n\n" + url + "\n")
    if open_browser:
        webbrowser.open(url)
    t.join(timeout=300)
    srv.server_close()
    if got.get("state") != state:
        raise XeroError("Login failed: state mismatch or no callback within 5 minutes.")
    if "error" in got:
        raise XeroError(f"Xero returned an error: {got['error']}")
    tok = _token_request({"grant_type": "authorization_code", "code": got["code"],
                          "redirect_uri": REDIRECT_URI, "code_verifier": verifier})
    store.save(tok)
    return tok


def access_token(store: TokenStore | None = None, force_refresh: bool = False) -> str:
    store = store or TokenStore()
    tok = store.load()
    if not tok:
        raise XeroError("Not logged in. Run: python -m books login")
    if force_refresh or time.time() >= tok.get("expires_at", 0):
        # Xero refresh tokens rotate: always save the new one.
        tok = _token_request({"grant_type": "refresh_token", "refresh_token": tok["refresh_token"]})
        store.save(tok)
    return tok["access_token"]


def connections(store: TokenStore | None = None) -> list[dict]:
    r = requests.get(CONNECTIONS_URL, headers={"Authorization": f"Bearer {access_token(store)}"}, timeout=30)
    r.raise_for_status()
    return r.json()


# ---------------------------------------------------------------------------
# API client
# ---------------------------------------------------------------------------

class XeroClient:
    def __init__(self, tenant_id: str, store: TokenStore | None = None, session=None):
        if not tenant_id:
            raise XeroError("Client has no xero_tenant_id. Run: python -m books connect <client>")
        self.tenant_id = tenant_id
        self.store = store or TokenStore()
        self.http = session or requests.Session()

    def request(self, method, path, *, params=None, json_body=None, data=None,
                content_type=None, idempotency_key=None):
        url = path if path.startswith("http") else f"{API}/{path.lstrip('/')}"
        refreshed = False
        for attempt in range(5):
            headers = {"Authorization": f"Bearer {access_token(self.store, force_refresh=refreshed)}",
                       "Xero-tenant-id": self.tenant_id, "Accept": "application/json"}
            if content_type:
                headers["Content-Type"] = content_type
            if idempotency_key:
                headers["Idempotency-Key"] = idempotency_key
            r = self.http.request(method, url, params=params, json=json_body, data=data,
                                  headers=headers, timeout=60)
            if r.status_code == 401 and not refreshed:
                refreshed = True
                continue
            if r.status_code == 429:  # rate limit: 60 calls/minute per tenant
                time.sleep(int(r.headers.get("Retry-After", "5")))
                continue
            if r.status_code >= 400:
                raise XeroError(f"{method} {path} -> {r.status_code}: {r.text[:800]}")
            return r.json() if r.content else {}
        raise XeroError(f"{method} {path}: gave up after retries")

    def _paged(self, path, key, params=None):
        out, page = [], 1
        while True:
            batch = self.request("GET", path, params={**(params or {}), "page": page}).get(key, [])
            out += batch
            if len(batch) < 100:
                return out
            page += 1

    # --- reads ------------------------------------------------------------
    def accounts(self):
        return self.request("GET", "Accounts").get("Accounts", [])

    def tax_rates(self):
        return self.request("GET", "TaxRates").get("TaxRates", [])

    def contacts(self):
        return self._paged("Contacts", "Contacts", {"summaryOnly": "true"})

    def bills_since(self, since: dt.date):
        where = f'Type=="ACCPAY" AND Date>=DateTime({since.year},{since.month},{since.day})'
        return self._paged("Invoices", "Invoices", {"where": where, "summaryOnly": "true"})

    def find_bills(self, contact_id: str, invoice_number: str):
        return self.request("GET", "Invoices", params={
            "ContactIDs": contact_id, "InvoiceNumbers": invoice_number,
            "Statuses": "DRAFT,SUBMITTED,AUTHORISED,PAID"}).get("Invoices", [])

    # --- writes (bills only, never authorised) ------------------------------
    def create_bill(self, invoice: dict, idempotency_key: str) -> dict:
        if invoice.get("Type") != "ACCPAY" or invoice.get("Status") not in ("DRAFT", "SUBMITTED"):
            raise XeroError("Refusing to create anything but a DRAFT or SUBMITTED bill.")
        res = self.request("POST", "Invoices", params={"summarizeErrors": "false"},
                           json_body={"Invoices": [invoice]}, idempotency_key=idempotency_key)
        inv = (res.get("Invoices") or [{}])[0]
        if inv.get("HasErrors") or inv.get("ValidationErrors"):
            raise XeroError(f"Xero rejected the bill: {inv.get('ValidationErrors')}")
        return inv

    def attach(self, invoice_id: str, path: Path) -> None:
        name = urllib.parse.quote(path.name)
        mime = "application/pdf" if path.suffix.lower() == ".pdf" else "application/octet-stream"
        self.request("PUT", f"Invoices/{invoice_id}/Attachments/{name}",
                     data=path.read_bytes(), content_type=mime)


# ---------------------------------------------------------------------------
# Summaries we keep locally (small, so they're easy to diff and inspect)
# ---------------------------------------------------------------------------

def slim_accounts(rows):
    return [{k: a.get(k) for k in ("Code", "Name", "Type", "Status", "TaxType", "Class")}
            for a in rows if a.get("Code")]


def slim_tax_rates(rows):
    return [{k: t.get(k) for k in ("TaxType", "Name", "EffectiveRate", "Status")}
            for t in rows if t.get("Status", "ACTIVE") == "ACTIVE"]


def slim_contacts(rows):
    return [{k: c.get(k) for k in ("ContactID", "Name", "ContactStatus", "IsSupplier", "TaxNumber")}
            for c in rows]


def slim_bills(rows):
    out = []
    for b in rows:
        out.append({"InvoiceID": b.get("InvoiceID"), "InvoiceNumber": b.get("InvoiceNumber"),
                    "ContactID": (b.get("Contact") or {}).get("ContactID"),
                    "ContactName": (b.get("Contact") or {}).get("Name"),
                    "Date": _xero_date(b.get("DateString") or b.get("Date")),
                    "Total": b.get("Total"), "Status": b.get("Status")})
    return out


def _xero_date(v):
    """Xero returns '2026-11-03T00:00:00' or '/Date(1762128000000+0000)/'."""
    if not v:
        return None
    v = str(v)
    if v.startswith("/Date("):
        ms = int(v[6:].split("+")[0].split(")")[0])
        return dt.datetime.fromtimestamp(ms / 1000, dt.timezone.utc).date().isoformat()
    return v[:10]
