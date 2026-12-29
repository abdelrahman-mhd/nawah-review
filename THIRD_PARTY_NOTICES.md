# Third-party notices

This project is being built to run on top of open-source components. Every
component below is used through its own license; nothing here relicenses it.

| Component | Version / commit | License | How it is used |
| --- | --- | --- | --- |
| Django | 5.0.6 | BSD-3-Clause | web framework (dependency, not vendored) |
| PostgreSQL | 16 | PostgreSQL License | database (dependency) |
| Frappe | `bbf0eab21ae92782fca79434a4aea45627759115` (2026-12-23) | MIT | design reference; code may be adapted |
| ERPNext | `208e9fd2b8e773413d5ff00c86dc39283496d8f7` (2026-12-24) | GPL-3.0 | 2 modules adapted in `backend/vendor/erpnext_gpl/` (see below) |

## Provenance header format for transferred files

```python
# ---------------------------------------------------------------------------
# Source : erpnext @ 208e9fd2b8e773413d5ff00c86dc39283496d8f7
# Path   : erpnext/accounts/doctype/journal_entry/journal_entry.py
# License: GPL-3.0 (see backend/vendor/erpnext_gpl/LICENSE)
# Changes: <what was removed, renamed or adapted for NAWAH>
# ---------------------------------------------------------------------------
```

Files without that header contain no ERPNext or Frappe code.

## Transferred so far

| NAWAH file | ERPNext source path | What was adapted |
| --- | --- | --- |
| `backend/vendor/erpnext_gpl/account_rules.py` | `erpnext/accounts/doctype/gl_entry/gl_entry.py` (`validate_balance_type`, `validate_frozen_account`), `erpnext/accounts/doctype/journal_entry/journal_entry.py` (`map_reverse_journal_entry` guard) | pure functions over Django models instead of `frappe.get_cached_value`/`frappe.throw`; Arabic messages; `freeze_account`/`balance_must_be` mapped to NAWAH account fields |
| `backend/vendor/erpnext_gpl/period_closing.py` | `erpnext/accounts/doctype/period_closing_voucher/period_closing_voucher.py` (`get_pcv_gl_entries`, `get_gle_for_pl_account`, `get_gle_for_closing_account`) | keeps the P&L reversal + net-to-retained-earnings algorithm; drops the Frappe document, dimension grouping, account-currency handling and background queueing; takes plain (account_id, balance) pairs |
