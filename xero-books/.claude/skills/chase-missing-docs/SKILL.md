---
name: chase-missing-docs
description: Turn a client's open review questions into a short WhatsApp message and an email asking the business owner for what's missing, in plain words. Use for "chase the client", "what do we need from them", "write to the client".
---

# Chase missing documents

Argument: client code, and (ask if not given) the owner's first name and a
reply-by date.

1. Run `python -m books status <code>` and `python -m books show` on every
   `needs_review` document. Collect only the items that need something from
   the client (a receipt, a delivery note, what a payment was for). Items that
   only need the bookkeeper's decision don't go in the message.
2. Write two drafts, for a business owner who isn't an accountant:
   - **WhatsApp**: friendly, short, a numbered list. For each item: what we
     need, which bill or payment (supplier, date, amount), and an example of
     what would do ("a photo of the delivery note is fine").
   - **Email**: the same items, a little more context, the reply-by date.
3. Group similar items. Don't say anything is wrong unless the checks say so.
   Don't include anything that isn't in the documents. No account codes or jargon.
4. Show the drafts. Don't send anything; the person sends them.
