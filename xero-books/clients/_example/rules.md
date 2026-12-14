# Coding rules for this client

Claude reads this before coding anything. Write rules the way you'd brief a
sharp new hire. Claude proposes additions from your corrections; you confirm.

- Use only accounts in the synced chart (xero/accounts.json). Never invent one.
- Grab rides = 493 Travel (INPUT if the receipt shows GST, else NONE).
- Director's Netflix or other personal subscriptions = 880 Drawings, NONE.
- Food, drink and packaging for the outlets = 310 Cost of Goods Sold.
- If the description can't show what was bought or why, use NEEDS_REVIEW and say what you'd need.

## Changelog
- 2026-12-01 Initial rules.
