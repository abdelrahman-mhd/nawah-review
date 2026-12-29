"""عزل المستأجرين على دفعات الاستيراد (V3.2 §6.2)."""
from django.db import migrations

SETTING = "string_to_array(coalesce(current_setting('app.company_ids', true), ''), ',')::bigint[]"

FORWARD = f"""
ALTER TABLE core_importbatch ENABLE ROW LEVEL SECURITY;
ALTER TABLE core_importbatch FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON core_importbatch;
CREATE POLICY tenant_isolation ON core_importbatch USING (
    company_id = ANY ({SETTING})
) WITH CHECK (
    company_id = ANY ({SETTING})
);
"""

REVERSE = """
DROP POLICY IF EXISTS tenant_isolation ON core_importbatch;
ALTER TABLE core_importbatch NO FORCE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("core", "0008_import_batch")]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
