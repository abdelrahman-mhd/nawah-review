# ---------------------------------------------------------------------------
# Source : https://github.com/frappe/erpnext @ 208e9fd2b8e773413d5ff00c86dc39283496d8f7
# Paths  : erpnext/accounts/doctype/gl_entry/gl_entry.py (validate_frozen_account,
#          validate_balance_type)
#          erpnext/accounts/doctype/journal_entry/journal_entry.py (map_reverse_journal_entry guard)
# License: GPL-3.0 (see /LICENSE)
# Changes: rewritten as pure functions over NAWAH's Django models instead of
#          frappe.get_cached_value / frappe.throw; messages translated to Arabic;
#          ERPNext's "freeze_account" Yes/No and "balance_must_be" Debit/Credit
#          map to NAWAH's Account.is_frozen and Account.balance_must_be fields.
# ---------------------------------------------------------------------------
"""Account posting rules taken from ERPNext's GL Entry / Journal Entry checks."""
from decimal import Decimal

from django.db.models import Sum


class AccountRuleError(Exception):
    """Raised with a machine code; the caller maps it to a PostingError."""

    def __init__(self, code: str, message: str):
        self.code = code
        self.message = message
        super().__init__(f"{code}: {message}")


def check_group_account(account) -> None:
    """ERPNext refuses postings to group (parent) accounts."""
    if getattr(account, "is_group", False):
        raise AccountRuleError(
            "ACCOUNT_GROUP",
            f"الحساب «{account.code} — {account.name_ar}» حساب تجميعي ولا يقبل القيود.",
        )


def check_frozen_account(account) -> None:
    """Adapted from validate_frozen_account (ERPNext gl_entry.py:393)."""
    if getattr(account, "is_frozen", False):
        raise AccountRuleError(
            "ACCOUNT_FROZEN",
            f"الحساب «{account.code} — {account.name_ar}» مجمّد ولا يقبل قيودًا جديدة.",
        )


def check_balance_must_be(account, effect: Decimal) -> None:
    """Adapted from validate_balance_type (ERPNext gl_entry.py:303).

    `effect` is the signed movement of this posting on the account
    (debit - credit). The rule only applies when the account declares a
    required balance side.
    """
    required = (getattr(account, "balance_must_be", "") or "").strip().lower()
    if not required:
        return
    from apps.ledger.models import GLEntry

    current = GLEntry.objects.filter(account=account).aggregate(
        debit=Sum("debit"), credit=Sum("credit")
    )
    balance = (current["debit"] or Decimal("0")) - (current["credit"] or Decimal("0")) + effect
    if required == "debit" and balance < 0:
        raise AccountRuleError(
            "BALANCE_MUST_BE",
            f"رصيد الحساب «{account.code} — {account.name_ar}» يجب أن يبقى مدينًا.",
        )
    if required == "credit" and balance > 0:
        raise AccountRuleError(
            "BALANCE_MUST_BE",
            f"رصيد الحساب «{account.code} — {account.name_ar}» يجب أن يبقى دائمًا دائنًا.",
        )


def check_reversible(is_reversal: bool) -> None:
    """Adapted from the guard in map_reverse_journal_entry (journal_entry.py:1963).

    ERPNext refuses to reverse a document that is itself a reversal; the same
    rule keeps NAWAH's reversal chain one level deep.
    """
    if is_reversal:
        raise AccountRuleError(
            "ALREADY_REVERSED",
            "هذا المستند نفسه قيد عكسي؛ لا يمكن عكسه مرة أخرى. اعكس القيد الأصلي بدلًا من ذلك.",
        )
