"""عزل المستأجرين على مستندات استلام البضاعة وسطورها (V3.2 §6.2)."""
from django.db import migrations

SETTING = "string_to_array(coalesce(current_setting('app.company_ids', true), ''), ',')::bigint[]"

FORWARD = f"""
ALTER TABLE stock_stockreceipt ENABLE ROW LEVEL SECURITY;
ALTER TABLE stock_stockreceipt FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON stock_stockreceipt;
CREATE POLICY tenant_isolation ON stock_stockreceipt USING (
    company_id = ANY ({SETTING})
) WITH CHECK (
    company_id = ANY ({SETTING})
);

ALTER TABLE stock_stockreceiptline ENABLE ROW LEVEL SECURITY;
ALTER TABLE stock_stockreceiptline FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON stock_stockreceiptline;
CREATE POLICY tenant_isolation ON stock_stockreceiptline USING (
    EXISTS (SELECT 1 FROM stock_stockreceipt r WHERE r.id = receipt_id
            AND r.company_id = ANY ({SETTING}))
) WITH CHECK (
    EXISTS (SELECT 1 FROM stock_stockreceipt r WHERE r.id = receipt_id
            AND r.company_id = ANY ({SETTING}))
);
"""

REVERSE = """
DROP POLICY IF EXISTS tenant_isolation ON stock_stockreceiptline;
ALTER TABLE stock_stockreceiptline NO FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON stock_stockreceipt;
ALTER TABLE stock_stockreceipt NO FORCE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("stock", "0002_stockreceipt_stockreceiptline_and_more")]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
