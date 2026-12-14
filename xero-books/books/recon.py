"""Month-end bank reconciliation from files: no Xero API needed.

Inputs
    bank side:  a bank statement (Claude-extracted PDF document, or bank CSV)
    Xero side:  the Account Transactions report for that bank account
                (export from a month or two before, so older uncleared items show)

What it does
    1. Proves the bank statement adds up (opening + lines = closing).
    2. Matches bank lines to Xero lines: same amount, close dates, then
       one bank line = 2-3 Xero lines (e.g. a NETS batch), and the reverse.
    3. Builds the reconciliation statement:

         Bank closing balance (statement)
       + Xero receipts not yet in the bank      (deposits in transit)
       - Xero payments not yet in the bank      (unpresented payments)
       = Adjusted bank balance
         Xero closing balance
       + / - bank lines not yet in Xero         (to enter in Xero)
       = Adjusted Xero balance                  -> must equal, to the cent

    4. Lists exactly what to do in Xero, and what looks wrong.
"""

from __future__ import annotations

import datetime as dt
import itertools
import re
from decimal import Decimal

ZERO = Decimal(0)


def _tokens(*texts) -> set[str]:
    words = set()
    for t in texts:
        for w in re.findall(r"[a-z0-9]{3,}", str(t or "").lower()):
            if not w.isdigit() or len(w) >= 4:
                words.add(w)
    return words - {"payment", "giro", "transfer", "fast", "the", "and", "pte", "ltd", "sgd", "bill", "inv"}


def _similar(a: dict, b: dict) -> int:
    return len(_tokens(a.get("description"), a.get("reference")) & _tokens(b.get("description"), b.get("reference")))


def match(bank: list[dict], xero: list[dict], window_days: int = 5, group_window: int = 3):
    """Returns (matches, unmatched_bank_idx, unmatched_xero_idx).
    Each match: {"bank": [i...], "xero": [j...], "kind": "1:1"|"1:n"|"n:1", "days": int}."""
    free_b, free_x = set(range(len(bank))), set(range(len(xero)))
    matches = []

    # Pass 1: one-to-one, same amount, closest date, then most words in common.
    cands = []
    for i, b in enumerate(bank):
        for j, x in enumerate(xero):
            if b["amount"] == x["amount"]:
                days = abs((b["date"] - x["date"]).days)
                if days <= window_days:
                    cands.append((days, -_similar(b, x), i, j))
    for days, _, i, j in sorted(cands):
        if i in free_b and j in free_x:
            free_b.discard(i); free_x.discard(j)
            matches.append({"bank": [i], "xero": [j], "kind": "1:1", "days": days})

    # Pass 2: one bank line = 2 or 3 Xero lines (batched deposits / payment runs), and the reverse.
    def groups(one_side, many_side, free_one, free_many, kind):
        for i in sorted(free_one, key=lambda k: one_side[k]["date"]):
            if i not in free_one:
                continue
            o = one_side[i]
            pool = [j for j in free_many
                    if abs((many_side[j]["date"] - o["date"]).days) <= group_window
                    and (many_side[j]["amount"] > 0) == (o["amount"] > 0)]
            if len(pool) > 14:  # keep it fast and avoid coincidental sums
                pool = sorted(pool, key=lambda j: abs((many_side[j]["date"] - o["date"]).days))[:14]
            found = None
            for n in (2, 3):
                for combo in itertools.combinations(sorted(pool), n):
                    if sum((many_side[j]["amount"] for j in combo), ZERO) == o["amount"]:
                        found = combo
                        break
                if found:
                    break
            if found:
                free_one.discard(i)
                for j in found:
                    free_many.discard(j)
                days = max(abs((many_side[j]["date"] - o["date"]).days) for j in found)
                if kind == "1:n":
                    matches.append({"bank": [i], "xero": list(found), "kind": "1:n", "days": days})
                else:
                    matches.append({"bank": list(found), "xero": [i], "kind": "n:1", "days": days})

    groups(bank, xero, free_b, free_x, "1:n")
    groups(xero, bank, free_x, free_b, "n:1")
    return matches, sorted(free_b), sorted(free_x)


def reconcile(bank_side: dict, xero_side: dict, period_from: dt.date, period_to: dt.date,
              xero_opening: Decimal | None = None, window_days: int = 5) -> dict:
    """bank_side: {"lines", "opening", "closing"}; xero_side: {"rows", "opening", "closing"}."""
    notes: list[dict] = []
    note = lambda level, msg: notes.append({"level": level, "message": msg})

    lines = list(bank_side["lines"])
    if len(lines) > 1 and lines[0]["date"] and lines[-1]["date"] and lines[0]["date"] > lines[-1]["date"]:
        lines.reverse()  # many bank CSVs list newest first
    bank = [l for l in lines if l["date"] and period_from <= l["date"] <= period_to]
    skipped_bank = len(lines) - len(bank)
    if skipped_bank:
        note("info", f"{skipped_bank} bank line(s) outside {period_from}..{period_to} ignored")

    # Bank proof.
    b_open, b_close = bank_side.get("opening"), bank_side.get("closing")
    if b_open is None and bank and bank[0].get("balance") is not None:
        b_open = bank[0]["balance"] - bank[0]["amount"]
    if b_close is None and bank and bank[-1].get("balance") is not None:
        b_close = bank[-1]["balance"]
    if b_open is not None and b_close is not None:
        movement = sum((l["amount"] for l in bank), ZERO)
        if b_open + movement != b_close:
            note("error", f"Bank statement doesn't add up: opening {b_open} + lines {movement} != closing {b_close}. "
                          "A line is missing or misread. Fix before trusting the match.")
    else:
        note("error", "Bank opening/closing balance unknown. Give --bank-opening and --bank-closing.")

    # Xero side: everything up to period end counts toward the book balance.
    all_x = xero_side["rows"]
    xero = [r for r in all_x if r["date"] <= period_to]
    after = len(all_x) - len(xero)
    if after:
        note("info", f"{after} Xero line(s) after {period_to} ignored")
    x_open = xero_opening if xero_opening is not None else xero_side.get("opening")
    x_close = None
    if x_open is not None:
        x_close = x_open + sum((r["amount"] for r in xero), ZERO)
        if xero_side.get("closing") is not None and xero_side["closing"] != x_close and not after:
            note("warn", f"Xero report's closing balance {xero_side['closing']} != opening + lines {x_close}")
    else:
        note("error", "Xero opening balance not found in the export. Give --xero-opening "
                      "(the bank account balance in Xero the day before the export's first date).")

    # Only Xero lines that could clear in this statement are candidates:
    # anything up to the period end (older uncleared items clear now too).
    matches, ub, ux = match(bank, xero, window_days=window_days)

    outstanding = [xero[j] for j in ux]
    bank_only = [bank[i] for i in ub]
    dit = sum((r["amount"] for r in outstanding if r["amount"] > 0), ZERO)
    unpresented = sum((r["amount"] for r in outstanding if r["amount"] < 0), ZERO)
    bank_only_total = sum((l["amount"] for l in bank_only), ZERO)

    adj_bank = None if b_close is None else b_close + dit + unpresented
    adj_book = None if x_close is None else x_close + bank_only_total
    difference = None if None in (adj_bank, adj_book) else adj_bank - adj_book

    # Things a person should look at.
    for r in outstanding:
        age = (period_to - r["date"]).days
        if age > 30:
            note("warn", f"Xero {r['date']} {r['amount']} '{r['description']}' still not in the bank after {age} days: "
                         "stale cheque, wrong bank account, or a duplicate?")
    for m in matches:
        if m["kind"] == "1:1" and m["days"] > 3:
            b = bank[m["bank"][0]]
            note("info", f"Matched across {m['days']} days: {b['date']} {b['amount']} '{b['description']}'")
    # A bank line and a Xero line that look like the same transaction but with
    # different amounts: on paper they cancel out, in reality one is wrong.
    for b in bank_only:
        for x in outstanding:
            if (b["amount"] > 0) != (x["amount"] > 0) or abs((b["date"] - x["date"]).days) > window_days:
                continue
            diff = abs(b["amount"] - x["amount"])
            typo = diff * 100 % 900 == 0 and diff > 0    # transposed digits differ by a multiple of 9
            if _similar(b, x) or typo:
                note("error", f"Likely the same transaction with different amounts: bank {b['date']} {b['amount']} "
                              f"'{b['description']}' vs Xero {x['date']} {x['amount']} '{x['description']}'. "
                              "Correct the wrong one in Xero.")
    seen = {}
    for r in xero:
        k = (r["date"], r["amount"], r["reference"] or r["description"])
        if k in seen:
            note("warn", f"Possible duplicate in Xero: {r['date']} {r['amount']} '{r['description']}'")
        seen[k] = True
    if difference not in (None, ZERO):
        note("error", f"Doesn't reconcile: difference {difference}. Usually a wrong amount in Xero, "
                      "a line posted to another bank account, or a wrong opening balance.")

    return {
        "period": {"from": period_from, "to": period_to},
        "bank": {"opening": b_open, "closing": b_close, "lines": len(bank)},
        "xero": {"opening": x_open, "closing": x_close, "lines": len(xero)},
        "matches": [{**m, "bank_lines": [bank[i] for i in m["bank"]], "xero_lines": [xero[j] for j in m["xero"]]}
                    for m in matches],
        "bank_only": bank_only,
        "outstanding": outstanding,
        "statement": {"bank_closing": b_close, "deposits_in_transit": dit, "unpresented_payments": unpresented,
                      "adjusted_bank": adj_bank, "xero_closing": x_close, "bank_only_total": bank_only_total,
                      "adjusted_xero": adj_book, "difference": difference},
        "reconciled": difference == ZERO and not any(n["level"] == "error" for n in notes),
        "notes": notes,
    }


# ---------------------------------------------------------------------------
# Output
# ---------------------------------------------------------------------------

def _m(v) -> str:
    return "?" if v is None else f"{v:,.2f}"


def _line(l) -> str:
    ref = f" ({l['reference']})" if l.get("reference") else ""
    return f"| {l['date']:%d %b} | {_m(l['amount'])} | {l.get('description', '')}{ref} |"


def to_markdown(r: dict, client_name: str = "") -> str:
    s = r["statement"]
    p = r["period"]
    status = "RECONCILED" if r["reconciled"] else "NOT RECONCILED"
    out = [f"# Bank reconciliation {client_name} {p['from']:%d %b %Y} to {p['to']:%d %b %Y}", "",
           f"**{status}**. Difference: {_m(s['difference'])}", "",
           f"Bank lines: {r['bank']['lines']}, Xero lines: {r['xero']['lines']}, matched groups: {len(r['matches'])}", "",
           "## Reconciliation statement", "",
           "| | SGD |", "|---|---:|",
           f"| Balance per bank statement | {_m(s['bank_closing'])} |",
           f"| Add: receipts in Xero not yet in bank | {_m(s['deposits_in_transit'])} |",
           f"| Less: payments in Xero not yet in bank | {_m(s['unpresented_payments'])} |",
           f"| **Adjusted bank balance** | **{_m(s['adjusted_bank'])}** |",
           f"| Balance per Xero | {_m(s['xero_closing'])} |",
           f"| Add/less: bank lines not yet in Xero | {_m(s['bank_only_total'])} |",
           f"| **Adjusted Xero balance** | **{_m(s['adjusted_xero'])}** |",
           f"| Difference | {_m(s['difference'])} |", ""]
    if r["bank_only"]:
        out += ["## To do in Xero: in the bank, not in Xero", "",
                "Create (spend/receive money, or match to a bill/invoice) and reconcile:", "",
                "| Date | Amount | Bank description |", "|---|---:|---|"] + [_line(l) for l in r["bank_only"]] + [""]
    if r["outstanding"]:
        out += ["## In Xero, not yet in the bank (outstanding)", "",
                "Normal if it's timing (cleared early next month). Check anything old.", "",
                "| Date | Amount | Xero description |", "|---|---:|---|"] + [_line(l) for l in r["outstanding"]] + [""]
    if r["notes"]:
        out += ["## Notes", ""] + [f"- **{n['level'].upper()}** {n['message']}" for n in r["notes"]] + [""]
    out += ["## Matched", "", "| Bank | Amount | Xero | Kind |", "|---|---:|---|---|"]
    for m in r["matches"]:
        b = "; ".join(f"{l['date']:%d %b} {l.get('description', '')[:40]}" for l in m["bank_lines"])
        x = "; ".join(f"{l['date']:%d %b} {l.get('description', '')[:40]}" for l in m["xero_lines"])
        amt = sum((l["amount"] for l in m["bank_lines"]), ZERO)
        out.append(f"| {b} | {_m(amt)} | {x} | {m['kind']} |")
    return "\n".join(out) + "\n"


def to_rows(r: dict) -> list[list]:
    """Flat worksheet for CSV/Excel: every bank and Xero line with its status."""
    rows = [["status", "side", "date", "amount", "description", "reference", "group"]]
    for g, m in enumerate(r["matches"], 1):
        for l in m["bank_lines"]:
            rows.append(["matched", "bank", l["date"], l["amount"], l["description"], l.get("reference", ""), g])
        for l in m["xero_lines"]:
            rows.append(["matched", "xero", l["date"], l["amount"], l["description"], l.get("reference", ""), g])
    for l in r["bank_only"]:
        rows.append(["enter in Xero", "bank", l["date"], l["amount"], l["description"], l.get("reference", ""), ""])
    for l in r["outstanding"]:
        rows.append(["outstanding", "xero", l["date"], l["amount"], l["description"], l.get("reference", ""), ""])
    return rows
