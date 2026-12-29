"""عزل المستأجرين على جدول الموازنات (V3.2 §6.2) — نفس سياسة بقية جداول الدفتر."""
from django.db import migrations

SETTING = "string_to_array(coalesce(current_setting('app.company_ids', true), ''), ',')::bigint[]"

FORWARD = f"""
ALTER TABLE ledger_budget ENABLE ROW LEVEL SECURITY;
ALTER TABLE ledger_budget FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON ledger_budget;
CREATE POLICY tenant_isolation ON ledger_budget USING (
    company_id = ANY ({SETTING})
) WITH CHECK (
    company_id = ANY ({SETTING})
);
"""

REVERSE = """
DROP POLICY IF EXISTS tenant_isolation ON ledger_budget;
ALTER TABLE ledger_budget NO FORCE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("ledger", "0023_budget")]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
