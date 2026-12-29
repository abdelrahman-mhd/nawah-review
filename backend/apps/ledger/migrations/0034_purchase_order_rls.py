"""عزل المستأجرين على طلبات الشراء وسطورها (V3.2 §6.2)."""
from django.db import migrations

SETTING = "string_to_array(coalesce(current_setting('app.company_ids', true), ''), ',')::bigint[]"

FORWARD = f"""
ALTER TABLE ledger_purchaseorder ENABLE ROW LEVEL SECURITY;
ALTER TABLE ledger_purchaseorder FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON ledger_purchaseorder;
CREATE POLICY tenant_isolation ON ledger_purchaseorder USING (
    company_id = ANY ({SETTING})
) WITH CHECK (
    company_id = ANY ({SETTING})
);

ALTER TABLE ledger_purchaseorderline ENABLE ROW LEVEL SECURITY;
ALTER TABLE ledger_purchaseorderline FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON ledger_purchaseorderline;
CREATE POLICY tenant_isolation ON ledger_purchaseorderline USING (
    EXISTS (SELECT 1 FROM ledger_purchaseorder o WHERE o.id = order_id
            AND o.company_id = ANY ({SETTING}))
) WITH CHECK (
    EXISTS (SELECT 1 FROM ledger_purchaseorder o WHERE o.id = order_id
            AND o.company_id = ANY ({SETTING}))
);
"""

REVERSE = """
DROP POLICY IF EXISTS tenant_isolation ON ledger_purchaseorderline;
ALTER TABLE ledger_purchaseorderline NO FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON ledger_purchaseorder;
ALTER TABLE ledger_purchaseorder NO FORCE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("ledger", "0033_purchase_order")]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
