"""Row Level Security + audit immutability (V3.2 §6.2, §11.2).

RLS policies fail closed: with no app.company_ids set, no rows are visible.
Table owners bypass RLS unless FORCE is set, and superusers always bypass it,
so production must connect with a dedicated non-superuser role (documented in
docs/deployment.md). Tests verify the policies through such a role.

Provenance: original SQL written for NAWAH.
"""
from django.db import migrations

TABLES = [
    "ledger_posting",
    "ledger_glentry",
    "ledger_journalentry",
    "accounts_account",
    "core_fiscalyear",
    "core_accountingperiod",
    "core_numbersequence",
    "core_outboxevent",
    "core_auditlog",
]

SQL = "\n".join(
    [
        # audit log is append-only
        """
CREATE OR REPLACE FUNCTION nawah_audit_append_only() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'AUDIT_APPEND_ONLY: audit rows cannot be modified or deleted'
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;
""",
        "DROP TRIGGER IF EXISTS audit_no_update ON core_auditlog;",
        """CREATE TRIGGER audit_no_update BEFORE UPDATE ON core_auditlog
           FOR EACH ROW EXECUTE FUNCTION nawah_audit_append_only();""",
        "DROP TRIGGER IF EXISTS audit_no_delete ON core_auditlog;",
        """CREATE TRIGGER audit_no_delete BEFORE DELETE ON core_auditlog
           FOR EACH ROW EXECUTE FUNCTION nawah_audit_append_only();""",
    ]
    + [
        f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;"
        f" ALTER TABLE {table} FORCE ROW LEVEL SECURITY;"
        f" DROP POLICY IF EXISTS tenant_isolation ON {table};"
        f""" CREATE POLICY tenant_isolation ON {table} USING (
              company_id = ANY (
                string_to_array(coalesce(current_setting('app.company_ids', true), ''), ',')::bigint[]
              )
            ) WITH CHECK (
              company_id = ANY (
                string_to_array(coalesce(current_setting('app.company_ids', true), ''), ',')::bigint[]
              )
            );"""
        for table in TABLES
    ]
)

REVERSE = "\n".join(
    [f"DROP POLICY IF EXISTS tenant_isolation ON {t}; ALTER TABLE {t} NO FORCE ROW LEVEL SECURITY;"
     f" ALTER TABLE {t} DISABLE ROW LEVEL SECURITY;" for t in TABLES]
    + ["DROP TRIGGER IF EXISTS audit_no_delete ON core_auditlog;",
       "DROP TRIGGER IF EXISTS audit_no_update ON core_auditlog;",
       "DROP FUNCTION IF EXISTS nawah_audit_append_only();"]
)


class Migration(migrations.Migration):
    dependencies = [("core", "0001_initial"), ("ledger", "0001_initial"), ("accounts", "0001_initial")]
    operations = [migrations.RunSQL(SQL, REVERSE)]
