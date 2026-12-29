"""عزل المستأجرين على عروض الأسعار وسطورها (V3.2 §6.2)."""
from django.db import migrations

SETTING = "string_to_array(coalesce(current_setting('app.company_ids', true), ''), ',')::bigint[]"

FORWARD = f"""
ALTER TABLE ledger_salesquote ENABLE ROW LEVEL SECURITY;
ALTER TABLE ledger_salesquote FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON ledger_salesquote;
CREATE POLICY tenant_isolation ON ledger_salesquote USING (
    company_id = ANY ({SETTING})
) WITH CHECK (
    company_id = ANY ({SETTING})
);

ALTER TABLE ledger_salesquoteline ENABLE ROW LEVEL SECURITY;
ALTER TABLE ledger_salesquoteline FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON ledger_salesquoteline;
CREATE POLICY tenant_isolation ON ledger_salesquoteline USING (
    EXISTS (SELECT 1 FROM ledger_salesquote q WHERE q.id = quote_id
            AND q.company_id = ANY ({SETTING}))
) WITH CHECK (
    EXISTS (SELECT 1 FROM ledger_salesquote q WHERE q.id = quote_id
            AND q.company_id = ANY ({SETTING}))
);
"""

REVERSE = """
DROP POLICY IF EXISTS tenant_isolation ON ledger_salesquoteline;
ALTER TABLE ledger_salesquoteline NO FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON ledger_salesquote;
ALTER TABLE ledger_salesquote NO FORCE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("ledger", "0031_sales_quote")]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
