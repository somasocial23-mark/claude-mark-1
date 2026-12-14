# Document format

Each document is `clients/<code>/docs/<id>.json`. Examples:
`clients/_example/docs/`. Amounts are plain numbers in the document's
currency, two decimals, exactly as printed. Dates are `YYYY-MM-DD`.

## id

`bill-<YYYY-MM>-<supplier-slug>-<invoice-number-slug>` or
`bank-<YYYY-MM>-<bank>-<last-4-of-account>`. Lowercase, hyphens only.

## Bill (supplier invoice)

```json
{
  "id": "bill-2026-11-sp-services-8812345",
  "type": "bill",
  "source_file": "inbox/sp-nov.pdf",          // path relative to the client folder
  "source_pages": [1, 2],                     // pages of the PDF this invoice uses
  "supplier": {
    "name": "SP Services Ltd",                // as printed; aliases go in suppliers.yaml
    "gst_reg_no": "M2-8001234-5",             // as printed, or "" if none shown
    "bank_account": "DBS 012-345678-9"        // only if printed on the invoice
  },
  "invoice_number": "8812345",
  "invoice_date": "2026-11-03",
  "due_date": "2026-11-24",                   // null if not shown
  "currency": "SGD",
  "lines": [
    {
      "description": "Electricity & water, Tanjong Pagar outlet, Oct 2026",
      "quantity": 1,
      "unit_amount": 412.84,
      "net": 412.84,                          // before GST
      "gst": 37.16,                           // GST on this line, as printed or apportioned
      "account_code": "445",                  // from xero/accounts.json, or "NEEDS_REVIEW"
      "tax_type": "INPUT",                    // TaxType from xero/tax_rates.json
      "confidence": "high",                   // high | medium | low  ("confirmed" = a person agreed)
      "reason": "Known supplier; default account 445",
      "source_page": 1
    }
  ],
  "totals": {"net": 412.84, "gst": 37.16, "total": 450.00},   // as printed on the invoice
  "suggested": [{"account_code": "445", "tax_type": "INPUT"}], // copy of your coding, one per line, never edited later
  "extraction_notes": [],                     // anything odd: "two invoices stapled", "handwritten amount"
  "unreadable_fields": [],                    // e.g. ["due_date", "lines[2].net"]
  "status": "extracted"
}
```

Notes
- Keep one line per printed line unless the invoice has dozens of lines for
  the same account; then group by account and tax type and say so in
  `extraction_notes`. Line nets must add up to `totals.net`, to the cent.
- If GST is only printed as a total, apportion it across lines in proportion
  to net, put any rounding cent on the largest line, and note it.
- Credit notes: not supported yet. Put the PDF aside and tell the person.

## Bank statement

```json
{
  "id": "bank-2026-11-dbs-0123",
  "type": "bank_statement",
  "source_file": "inbox/dbs-nov.pdf",
  "bank": "DBS",
  "account": "Current 012-3",
  "currency": "SGD",
  "period": {"from": "2026-11-01", "to": "2026-11-30"},
  "opening_balance": 25000.00,
  "closing_balance": 25922.85,
  "pages": [
    {"page": 1, "opening_balance": 25000.00, "closing_balance": 26817.65, "lines": [
      {"date": "2026-11-03", "description": "GIRO SP SERVICES LTD", "payee": "SP Services Ltd",
       "reference": "", "money_out": 450.00, "balance": 24550.00}
    ]}
  ],
  "unreadable_fields": [],
  "status": "extracted"
}
```

Every line, in order, exactly one of `money_in` / `money_out`, plus the
printed `balance` when the statement shows one. Page opening and closing
balances as printed (use the balance brought/carried forward). The CLI proves
opening + in - out = closing per line, per page and for the file.
