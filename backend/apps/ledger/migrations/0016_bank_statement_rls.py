"""Row Level Security for bank statements and their lines (V3.2 §6.2).

Same fail-closed policy as the other ledger tables: no app.company_ids, no rows.
Statement lines carry no company column, so their policy walks to the statement.

Provenance: original SQL written for NAWAH.
"""
from django.db import migrations

SETTING = "string_to_array(coalesce(current_setting('app.company_ids', true), ''), ',')::bigint[]"

FORWARD = f"""
ALTER TABLE ledger_bankstatement ENABLE ROW LEVEL SECURITY;
ALTER TABLE ledger_bankstatement FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON ledger_bankstatement;
CREATE POLICY tenant_isolation ON ledger_bankstatement USING (
    company_id = ANY ({SETTING})
) WITH CHECK (
    company_id = ANY ({SETTING})
);

ALTER TABLE ledger_bankstatementline ENABLE ROW LEVEL SECURITY;
ALTER TABLE ledger_bankstatementline FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON ledger_bankstatementline;
CREATE POLICY tenant_isolation ON ledger_bankstatementline USING (
    EXISTS (SELECT 1 FROM ledger_bankstatement s WHERE s.id = statement_id
            AND s.company_id = ANY ({SETTING}))
) WITH CHECK (
    EXISTS (SELECT 1 FROM ledger_bankstatement s WHERE s.id = statement_id
            AND s.company_id = ANY ({SETTING}))
);
"""

REVERSE = """
DROP POLICY IF EXISTS tenant_isolation ON ledger_bankstatementline;
ALTER TABLE ledger_bankstatementline NO FORCE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS tenant_isolation ON ledger_bankstatement;
ALTER TABLE ledger_bankstatement NO FORCE ROW LEVEL SECURITY;
"""


class Migration(migrations.Migration):
    dependencies = [("ledger", "0015_bank_reconciliation")]

    operations = [migrations.RunSQL(FORWARD, REVERSE)]
