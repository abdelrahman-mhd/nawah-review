"""عزل المستأجرين على جدول مراكز التكلفة (الخطة §٢٫٨، V3.2 §6.2).

نفس سياسة بقية جداول الدفتر: بلا app.company_ids لا صفوف. هجرة مستقلة لأن
ALTER TABLE بعد إدخال صفوف في نفس المعاملة مرفوض في PostgreSQL.
"""
from django.db import migrations

SETTING = "string_to_array(coalesce(current_setting('app.company_ids', true), ''), ',')::bigint[]"

FORWARD = f"""
ALTER TABLE ledger_costcenter ENABLE ROW LEVEL SECURITY;
ALTER TABLE ledger_costcenter FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON ledger_costcenter;
CREATE POLICY tenant_isolation ON ledger_costcenter USING (
    company_id = ANY ({SETTING})
) WITH CHECK (
    company_id = ANY ({SETTING})
);
"""

REVERSE = """
DROP POLICY IF EXISTS tenant_isolation ON ledger_costcenter;
ALTER TABLE ledger_costcenter NO FORCE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("ledger", "0021_cost_center_wiring")]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
