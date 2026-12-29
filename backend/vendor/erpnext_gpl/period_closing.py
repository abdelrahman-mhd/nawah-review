# ---------------------------------------------------------------------------
# Source : https://github.com/frappe/erpnext @ 208e9fd2b8e773413d5ff00c86dc39283496d8f7
# Paths  : erpnext/accounts/doctype/period_closing_voucher/period_closing_voucher.py
#          (get_pcv_gl_entries, get_gle_for_pl_account, get_gle_for_closing_account)
# License: GPL-3.0 (see /LICENSE)
# Changes: the P&L reversal + net-to-closing-account algorithm is kept; the
#          Frappe document, dimension grouping, account-currency handling and
#          background queueing are dropped. It now takes plain
#          (account_id, balance) pairs and returns GL line dicts.
# ---------------------------------------------------------------------------
"""Period closing entries: zero out every P&L account into retained earnings."""
from decimal import Decimal


def closing_lines(balances, closing_account_id):
    """Build the closing posting.

    `balances` is an iterable of (account_id, balance) where balance is
    debit - credit for that P&L account up to the period end. Each non-zero
    balance is reversed; the net (loss when positive, profit when negative)
    goes to the closing account, exactly as ERPNext's closing voucher does.
    """
    lines = []
    net = Decimal("0")
    for account_id, balance in balances:
        balance = Decimal(balance or 0)
        if balance == 0:
            continue
        net += balance
        if balance > 0:
            lines.append({"account_id": account_id, "debit": Decimal("0"), "credit": balance})
        else:
            lines.append({"account_id": account_id, "debit": -balance, "credit": Decimal("0")})
    if net > 0:
        lines.append({"account_id": closing_account_id, "debit": net, "credit": Decimal("0")})
    elif net < 0:
        lines.append({"account_id": closing_account_id, "debit": Decimal("0"), "credit": -net})
    return lines
