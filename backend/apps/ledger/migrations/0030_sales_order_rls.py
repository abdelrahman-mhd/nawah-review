"""عزل المستأجرين على طلبات العملاء وسطورها (V3.2 §6.2)."""
from django.db import migrations

SETTING = "string_to_array(coalesce(current_setting('app.company_ids', true), ''), ',')::bigint[]"

FORWARD = f"""
ALTER TABLE ledger_salesorder ENABLE ROW LEVEL SECURITY;
ALTER TABLE ledger_salesorder FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON ledger_salesorder;
CREATE POLICY tenant_isolation ON ledger_salesorder USING (
    company_id = ANY ({SETTING})
) WITH CHECK (
    company_id = ANY ({SETTING})
);

ALTER TABLE ledger_salesorderline ENABLE ROW LEVEL SECURITY;
ALTER TABLE ledger_salesorderline FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON ledger_salesorderline;
CREATE POLICY tenant_isolation ON ledger_salesorderline USING (
    EXISTS (SELECT 1 FROM ledger_salesorder o WHERE o.id = order_id
            AND o.company_id = ANY ({SETTING}))
) WITH CHECK (
    EXISTS (SELECT 1 FROM ledger_salesorder o WHERE o.id = order_id
            AND o.company_id = ANY ({SETTING}))
);
"""

REVERSE = """
DROP POLICY IF EXISTS tenant_isolation ON ledger_salesorderline;
ALTER TABLE ledger_salesorderline NO FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON ledger_salesorder;
ALTER TABLE ledger_salesorder NO FORCE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("ledger", "0029_sales_order")]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
