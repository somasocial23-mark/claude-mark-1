---
name: review-queue
description: Walk the person through a client's flagged documents one at a time, propose a fix for each, and apply only what they decide. Use for "what needs my review", "go through the flagged bills", or after process-inbox reports needs_review items.
---

# Review the queue with the person

Argument: client code. One client per session.

1. Run `python -m books status <code>`, then `python -m books show <code> <id>`
   for each `needs_review` document.
2. Take them one at a time, biggest amount first. For each:
   - Say in one or two lines what's flagged and why it matters.
   - Look at the source page yourself and propose a specific fix
     ("code line 2 to 469 Rent, INPUT", "this is a duplicate of X: reject it").
   - Wait for the person's decision. Don't batch decisions they haven't made.
3. Apply their decision:
   - Coding change: edit `account_code` / `tax_type` on the line, and set
     `confidence` to `"confirmed"`. Leave `suggested` as it was: the
     difference is how the system learns.
   - They agree with your coding as is: set `confidence` to `"confirmed"`.
   - New supplier they recognise: propose the `suppliers.yaml` entry and add
     it once they say yes. If Xero has no contact for it, they must create one
     in Xero and run `python -m books sync <code>`. Never create contacts.
   - Reject: tell them to run `python -m books reject <code> <id> --reason "..."`.
   - Missing information from the client: collect these for the chase-missing-docs skill.
4. After each change: `python -m books check <code>` and confirm it's now `ready`.
5. Finish with: what's ready, and the exact approve command for them to run:
   `python -m books approve <code> <id> <id> ...`

Never run `approve`, never edit `status`, `issues`, `approval` or `xero` fields.
