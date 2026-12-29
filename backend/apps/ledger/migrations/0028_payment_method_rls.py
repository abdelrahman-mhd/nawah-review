"""عزل المستأجرين على جدول طرق الدفع (V3.2 §6.2)."""
from django.db import migrations

SETTING = "string_to_array(coalesce(current_setting('app.company_ids', true), ''), ',')::bigint[]"

FORWARD = f"""
ALTER TABLE ledger_paymentmethod ENABLE ROW LEVEL SECURITY;
ALTER TABLE ledger_paymentmethod FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON ledger_paymentmethod;
CREATE POLICY tenant_isolation ON ledger_paymentmethod USING (
    company_id = ANY ({SETTING})
) WITH CHECK (
    company_id = ANY ({SETTING})
);
"""

REVERSE = """
DROP POLICY IF EXISTS tenant_isolation ON ledger_paymentmethod;
ALTER TABLE ledger_paymentmethod NO FORCE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("ledger", "0027_payment_method")]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
