"""Database-level ledger integrity (V3.2 §4.4).

Two deferred constraint triggers plus immutability triggers:
  * every GL line belongs to a posting that is balanced and non-empty;
  * every posting has at least one GL line whose sums match its header;
  * GL rows can never be updated or deleted.

Provenance: original SQL written for NAWAH. No ERPNext/Frappe code copied.
"""
from django.db import migrations

SQL = r"""
CREATE OR REPLACE FUNCTION nawah_check_posting(p_id bigint) RETURNS void AS $$
DECLARE
    n integer;
    d numeric(18,4);
    c numeric(18,4);
    hd numeric(18,4);
    hc numeric(18,4);
    bad integer;
    companies integer;
BEGIN
    SELECT count(*), coalesce(sum(debit),0), coalesce(sum(credit),0),
           count(DISTINCT company_id)
      INTO n, d, c, companies
      FROM ledger_glentry WHERE posting_id = p_id;

    SELECT total_debit, total_credit INTO hd, hc FROM ledger_posting WHERE id = p_id;

    IF n < 2 THEN
        RAISE EXCEPTION 'LEDGER_UNBALANCED: posting % has % line(s); at least 2 required', p_id, n
            USING ERRCODE = 'check_violation';
    END IF;
    IF companies <> 1 THEN
        RAISE EXCEPTION 'LEDGER_COMPANY_MISMATCH: posting % mixes companies', p_id
            USING ERRCODE = 'check_violation';
    END IF;
    IF d <> c THEN
        RAISE EXCEPTION 'LEDGER_UNBALANCED: posting % debit % <> credit %', p_id, d, c
            USING ERRCODE = 'check_violation';
    END IF;
    IF d <> hd OR c <> hc THEN
        RAISE EXCEPTION 'LEDGER_HEADER_MISMATCH: posting % header %,% vs lines %,%', p_id, hd, hc, d, c
            USING ERRCODE = 'check_violation';
    END IF;
    SELECT count(*) INTO bad FROM ledger_glentry
      WHERE posting_id = p_id AND (debit < 0 OR credit < 0 OR (debit > 0 AND credit > 0));
    IF bad > 0 THEN
        RAISE EXCEPTION 'LEDGER_INVALID_LINE: posting % has % invalid line(s)', p_id, bad
            USING ERRCODE = 'check_violation';
    END IF;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION nawah_gl_deferred_check() RETURNS trigger AS $$
BEGIN
    PERFORM nawah_check_posting(NEW.posting_id);
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION nawah_posting_deferred_check() RETURNS trigger AS $$
BEGIN
    PERFORM nawah_check_posting(NEW.id);
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

CREATE OR REPLACE FUNCTION nawah_block_mutation() RETURNS trigger AS $$
BEGIN
    RAISE EXCEPTION 'LEDGER_APPEND_ONLY: % rows cannot be modified or deleted', TG_TABLE_NAME
        USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS gl_balance_deferred ON ledger_glentry;
CREATE CONSTRAINT TRIGGER gl_balance_deferred
    AFTER INSERT ON ledger_glentry
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION nawah_gl_deferred_check();

DROP TRIGGER IF EXISTS posting_entries_deferred ON ledger_posting;
CREATE CONSTRAINT TRIGGER posting_entries_deferred
    AFTER INSERT ON ledger_posting
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION nawah_posting_deferred_check();

DROP TRIGGER IF EXISTS gl_no_update ON ledger_glentry;
CREATE TRIGGER gl_no_update BEFORE UPDATE ON ledger_glentry
    FOR EACH ROW EXECUTE FUNCTION nawah_block_mutation();

DROP TRIGGER IF EXISTS gl_no_delete ON ledger_glentry;
CREATE TRIGGER gl_no_delete BEFORE DELETE ON ledger_glentry
    FOR EACH ROW EXECUTE FUNCTION nawah_block_mutation();
"""

REVERSE = r"""
DROP TRIGGER IF EXISTS gl_no_delete ON ledger_glentry;
DROP TRIGGER IF EXISTS gl_no_update ON ledger_glentry;
DROP TRIGGER IF EXISTS posting_entries_deferred ON ledger_posting;
DROP TRIGGER IF EXISTS gl_balance_deferred ON ledger_glentry;
DROP FUNCTION IF EXISTS nawah_block_mutation();
DROP FUNCTION IF EXISTS nawah_posting_deferred_check();
DROP FUNCTION IF EXISTS nawah_gl_deferred_check();
DROP FUNCTION IF EXISTS nawah_check_posting(bigint);
"""


class Migration(migrations.Migration):
    dependencies = [("ledger", "0001_initial")]
    operations = [migrations.RunSQL(SQL, REVERSE)]
