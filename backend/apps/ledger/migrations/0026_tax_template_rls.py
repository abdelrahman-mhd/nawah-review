"""عزل المستأجرين على جدول قوالب الضريبة (V3.2 §6.2)."""
from django.db import migrations

SETTING = "string_to_array(coalesce(current_setting('app.company_ids', true), ''), ',')::bigint[]"

FORWARD = f"""
ALTER TABLE ledger_taxtemplate ENABLE ROW LEVEL SECURITY;
ALTER TABLE ledger_taxtemplate FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON ledger_taxtemplate;
CREATE POLICY tenant_isolation ON ledger_taxtemplate USING (
    company_id = ANY ({SETTING})
) WITH CHECK (
    company_id = ANY ({SETTING})
);
"""

REVERSE = """
DROP POLICY IF EXISTS tenant_isolation ON ledger_taxtemplate;
ALTER TABLE ledger_taxtemplate NO FORCE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("ledger", "0025_tax_template")]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
