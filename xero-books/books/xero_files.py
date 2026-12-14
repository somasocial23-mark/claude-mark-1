"""Read the files Xero (and your bank) let you export for free, so nothing
here needs the paid Xero API.

    Chart of accounts   Accounting > Chart of accounts > Export          (CSV)
    Contacts            Contacts > All contacts > Export                (CSV)
    Account Transactions report for the bank account                    (Excel or CSV)
        Accounting > Reports > Account Transactions > pick the bank account
    Bank statement      your bank's CSV download, or the PDF via Claude (process-inbox)

Exports differ a little between Xero regions and versions, so the readers
look for the header row by name instead of assuming a fixed layout.
"""

from __future__ import annotations

import csv
import datetime as dt
import re
from decimal import Decimal, InvalidOperation
from pathlib import Path

CENT = Decimal("0.01")
_DATE_FORMATS = ("%d %b %Y", "%d %B %Y", "%d/%m/%Y", "%Y-%m-%d", "%d-%b-%Y", "%d-%b-%y",
                 "%d/%m/%y", "%d %b %y", "%d.%m.%Y", "%Y/%m/%d")


# ---------------------------------------------------------------------------
# Low-level helpers
# ---------------------------------------------------------------------------

def read_table(path) -> list[list]:
    """Rows of cells from .xlsx or .csv (first sheet). Cells keep native types for xlsx."""
    path = Path(path)
    if path.suffix.lower() in (".xlsx", ".xlsm"):
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = wb.worksheets[0]
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        wb.close()
        return rows
    raw = path.read_bytes()
    for enc in ("utf-8-sig", "cp1252"):
        try:
            text = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    return [row for row in csv.reader(text.splitlines())]


def norm_header(h) -> str:
    return re.sub(r"[^a-z0-9]", "", str(h or "").lower())


def find_header(rows, must_have: list[set[str]]) -> tuple[int, dict]:
    """Index of the first row that has, for each set, at least one of its names.
    Returns (row_index, {normalised_name: column_index})."""
    for i, row in enumerate(rows[:60]):
        cols = {norm_header(c): j for j, c in enumerate(row) if c not in (None, "")}
        if all(any(n in cols for n in names) for names in must_have):
            return i, cols
    wanted = " / ".join("|".join(sorted(s)) for s in must_have)
    raise ValueError(f"Couldn't find a header row with: {wanted}")


def col(cols: dict, *names):
    for n in names:
        if n in cols:
            return cols[n]
    return None


def amount(v) -> Decimal | None:
    if v is None:
        return None
    if isinstance(v, (int, float, Decimal)):
        return Decimal(str(v)).quantize(CENT)
    s = str(v).strip().replace(",", "").replace("$", "").replace("SGD", "").strip()
    if s in ("", "-", "—"):
        return None
    neg = s.startswith("(") and s.endswith(")")
    s = s.strip("()")
    if s.upper().endswith(("CR", "DR")):
        s = s[:-2].strip()
    try:
        d = Decimal(s).quantize(CENT)
    except InvalidOperation:
        return None
    return -d if neg else d


def date(v) -> dt.date | None:
    if v is None or v == "":
        return None
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    s = str(v).strip()
    for f in _DATE_FORMATS:
        try:
            return dt.datetime.strptime(s, f).date()
        except ValueError:
            continue
    return None


def _cell(row, j):
    return row[j] if j is not None and j < len(row) else None


def _text(row, j) -> str:
    v = _cell(row, j)
    return "" if v is None else str(v).strip()


# ---------------------------------------------------------------------------
# Xero: Account Transactions report for one bank account
# ---------------------------------------------------------------------------

def read_account_transactions(path) -> dict:
    """Bank account ledger from Xero. Debit to a bank account = money in.

    Returns {"opening": Decimal|None, "closing": Decimal|None, "rows": [...]},
    each row {"date", "amount", "description", "reference", "source"}.
    """
    rows = read_table(path)
    h, cols = find_header(rows, [{"date"}, {"debit", "credit", "amount", "net", "spent", "received"}])
    c_date = col(cols, "date")
    c_desc = col(cols, "description", "details", "payee", "contact")
    c_ref = col(cols, "reference", "ref")
    c_src = col(cols, "source", "transactiontype", "type")
    c_dr = col(cols, "debit", "received", "receive")
    c_cr = col(cols, "credit", "spent", "spend")
    c_amt = col(cols, "amount", "net")
    c_bal = col(cols, "runningbalance", "balance")
    out = {"opening": None, "closing": None, "rows": []}
    for row in rows[h + 1:]:
        label = " ".join(str(c) for c in row if isinstance(c, str)).lower()
        bal = amount(_cell(row, c_bal))
        if "opening balance" in label:
            out["opening"] = bal if bal is not None else _signed(row, c_dr, c_cr, c_amt)
            continue
        if "closing balance" in label:
            out["closing"] = bal if bal is not None else _signed(row, c_dr, c_cr, c_amt)
            continue
        d = date(_cell(row, c_date))
        if not d:   # section headings, totals, blank lines
            continue
        amt = _signed(row, c_dr, c_cr, c_amt)
        if amt is None:
            continue
        out["rows"].append({"date": d, "amount": amt, "description": _text(row, c_desc),
                            "reference": _text(row, c_ref), "source": _text(row, c_src),
                            "balance": bal})
    return out


def _signed(row, c_dr, c_cr, c_amt):
    if c_dr is not None or c_cr is not None:
        dr, cr = amount(_cell(row, c_dr)), amount(_cell(row, c_cr))
        if dr is None and cr is None:
            return None
        return (dr or Decimal(0)) - (cr or Decimal(0))
    return amount(_cell(row, c_amt))


# ---------------------------------------------------------------------------
# Bank: CSV download (DBS, OCBC, UOB ... all slightly different)
# ---------------------------------------------------------------------------

def read_bank_csv(path) -> dict:
    """Returns {"lines": [{"date","amount","description","reference","balance"}]}.
    Money in positive, money out negative."""
    rows = read_table(path)
    h, cols = find_header(rows, [{"date", "transactiondate", "valuedate", "postingdate"},
                                 {"amount", "debit", "credit", "withdrawals", "deposits", "withdrawal",
                                  "deposit", "moneyin", "moneyout", "debitamount", "creditamount"}])
    c_date = col(cols, "transactiondate", "date", "postingdate", "valuedate")
    c_desc = [j for n, j in cols.items() if n.startswith(("description", "transactiondescription", "particulars",
                                                            "details", "clientreference", "additionalreference",
                                                            "transactionref", "narrative"))]
    c_ref = col(cols, "reference", "ref", "chequenumber", "referencenumber")
    c_in = col(cols, "deposits", "deposit", "moneyin", "credit", "creditamount", "credits")
    c_out = col(cols, "withdrawals", "withdrawal", "moneyout", "debit", "debitamount", "debits")
    c_amt = col(cols, "amount")
    c_bal = col(cols, "balance", "runningbalance", "ledgerbalance")
    lines = []
    for row in rows[h + 1:]:
        d = date(_cell(row, c_date))
        if not d:
            continue
        if c_in is not None or c_out is not None:
            i, o = amount(_cell(row, c_in)), amount(_cell(row, c_out))
            if i is None and o is None:
                continue
            amt = (i or Decimal(0)) - abs(o or Decimal(0))
        else:
            amt = amount(_cell(row, c_amt))
            if amt is None:
                continue
        desc = " ".join(_text(row, j) for j in c_desc if _text(row, j))
        lines.append({"date": d, "amount": amt, "description": desc,
                      "reference": _text(row, c_ref), "balance": amount(_cell(row, c_bal))})
    return {"lines": lines}


def bank_lines_from_doc(doc: dict) -> dict:
    """Bank statement document extracted by Claude (already balance-proved)."""
    lines = []
    for p in doc.get("pages") or []:
        for l in p.get("lines") or []:
            amt = (amount(l.get("money_in")) or Decimal(0)) - (amount(l.get("money_out")) or Decimal(0))
            lines.append({"date": date(l.get("date")), "amount": amt,
                          "description": " ".join(x for x in (l.get("payee"), l.get("description")) if x),
                          "reference": l.get("reference") or "", "balance": amount(l.get("balance"))})
    period = doc.get("period") or {}
    return {"lines": lines, "opening": amount(doc.get("opening_balance")),
            "closing": amount(doc.get("closing_balance")),
            "from": date(period.get("from")), "to": date(period.get("to"))}


# ---------------------------------------------------------------------------
# Xero: chart of accounts and contacts (replaces `books sync` without the API)
# ---------------------------------------------------------------------------

_TYPE_MAP = {"bank": "BANK", "currentasset": "CURRENT", "fixedasset": "FIXED", "noncurrentasset": "NONCURRENT",
             "inventory": "INVENTORY", "prepayment": "PREPAYMENT", "currentliability": "CURRLIAB",
             "liability": "LIABILITY", "noncurrentliability": "TERMLIAB", "equity": "EQUITY",
             "expense": "EXPENSE", "overhead": "OVERHEADS", "overheads": "OVERHEADS",
             "directcosts": "DIRECTCOSTS", "depreciation": "DEPRECIATN", "revenue": "REVENUE",
             "sales": "SALES", "otherincome": "OTHERINCOME"}


def read_chart_csv(path) -> tuple[list, list]:
    """Returns (accounts, tax_rates). In file mode a tax type is identified by
    its Xero display name (that's also what Xero's import CSVs expect)."""
    rows = read_table(path)
    h, cols = find_header(rows, [{"code"}, {"name"}, {"type"}])
    c_code, c_name, c_type = col(cols, "code"), col(cols, "name"), col(cols, "type")
    c_tax = col(cols, "taxcode", "taxrate", "tax", "taxtype")
    accounts, taxes = [], {}
    for row in rows[h + 1:]:
        code = _text(row, c_code)
        if not code:
            continue
        tax = _text(row, c_tax) or "No GST"
        accounts.append({"Code": code, "Name": _text(row, c_name),
                         "Type": _TYPE_MAP.get(norm_header(_text(row, c_type)), _text(row, c_type).upper()),
                         "Status": "ACTIVE", "TaxType": tax})
        taxes.setdefault(tax, guess_tax_rate(tax))
    return accounts, list(taxes.values())


def guess_tax_rate(name: str) -> dict:
    """First guess at a Singapore GST rate from the tax rate's name. Check the
    resulting xero/tax_rates.json once; your edits are kept on re-import."""
    n = name.lower()
    m = re.search(r"(\d+(?:\.\d+)?)\s*%", n)
    if m:
        rate = float(m.group(1))
    elif "standard" in n and "zero" not in n:
        rate = 9.0
    else:
        rate = 0.0
    return {"TaxType": name, "Name": name, "EffectiveRate": rate, "Status": "ACTIVE", "guessed": True}


def read_contacts_csv(path) -> list:
    rows = read_table(path)
    h, cols = find_header(rows, [{"contactname", "name"}])
    c_name = col(cols, "contactname", "name")
    c_tax = col(cols, "taxnumber", "gstnumber", "gstregistrationnumber", "taxid")
    out = []
    for row in rows[h + 1:]:
        name = _text(row, c_name)
        if name:
            out.append({"ContactID": f"file:{name}", "Name": name, "ContactStatus": "ACTIVE",
                        "IsSupplier": True, "TaxNumber": _text(row, c_tax)})
    return out
