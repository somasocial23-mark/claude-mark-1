"""xero-books: a small bookkeeping engine that Claude Code drives.

Collect -> Extract -> Learn -> Check -> Publish

Claude does the reading (extract) and the suggesting (coding, learning).
This package does everything that must be deterministic: the checks, the
approval gate, the audit log and the calls to Xero. Nothing is posted to
Xero without a person running `approve`, and bills only go in as DRAFT.
"""

__version__ = "0.1.0"
