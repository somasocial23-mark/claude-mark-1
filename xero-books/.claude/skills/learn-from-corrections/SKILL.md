---
name: learn-from-corrections
description: Turn the coding corrections a person made at approval into proposed updates to the client's knowledge card (suppliers.yaml, rules.md), so next month starts from them. Use after an approval round, or when asked to "learn", "remember this for next time", or "update the rules".
---

# Learn from corrections

Argument: client code.

1. Run `python -m books corrections <code>`. Each entry shows a supplier, a
   line description and how the coding changed from your suggestion.
   If there are none, say so and stop.
2. Find the pattern behind each correction. Prefer the narrowest rule that
   explains it:
   - Same supplier always recoded the same way -> change that supplier's
     `default_account` / `default_tax_type` in `suppliers.yaml`.
   - Depends on what's on the line -> add to that supplier's `notes`
     ("'Misc charge' = crate deposit -> 469").
   - Applies across suppliers -> a line in `rules.md`.
   - A one-off -> no rule; say so.
3. Show the person the exact diff for each file and why. Apply only what they
   approve. For `rules.md`, also add a dated line under `## Changelog`.
4. Once applied (or declined), run `python -m books corrections <code> --mark-learned`.
5. Suggest committing the knowledge card so its history is kept
   (`git add clients/<code>/suppliers.yaml clients/<code>/rules.md` only if
   they keep client folders in a private repo; by default client folders are
   git-ignored, so the history lives wherever they back the folder up).
