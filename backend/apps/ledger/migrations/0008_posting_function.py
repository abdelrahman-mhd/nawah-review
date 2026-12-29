"""SECURITY DEFINER posting gateway (V3.2 §4.2, phase 0 exit criterion).

Postings are written by one database function, so the application role can be
denied direct INSERT on the ledger tables and every write still goes through
the balance check. The Python gateway calls this function.
"""
from django.db import migrations

SQL = r"""
CREATE OR REPLACE FUNCTION nawah_append_posting(
    p_company_id bigint,
    p_voucher_type text,
    p_voucher_id text,
    p_revision integer,
    p_posting_date date,
    p_currency text,
    p_lines jsonb,
    p_created_by bigint
) RETURNS bigint AS $$
DECLARE
    v_posting_id bigint;
    v_total_debit numeric(18,4) := 0;
    v_total_credit numeric(18,4) := 0;
    v_line jsonb;
    v_index integer := 0;
BEGIN
    IF p_lines IS NULL OR jsonb_array_length(p_lines) < 2 THEN
        RAISE EXCEPTION 'LEDGER_UNBALANCED: a posting needs at least two lines'
            USING ERRCODE = 'check_violation';
    END IF;

    SELECT coalesce(sum((l->>'debit')::numeric), 0), coalesce(sum((l->>'credit')::numeric), 0)
      INTO v_total_debit, v_total_credit
      FROM jsonb_array_elements(p_lines) AS l;

    IF v_total_debit <> v_total_credit THEN
        RAISE EXCEPTION 'LEDGER_UNBALANCED: debit % <> credit %', v_total_debit, v_total_credit
            USING ERRCODE = 'check_violation';
    END IF;

    INSERT INTO ledger_posting (
        company_id, voucher_type, voucher_id, voucher_revision, posting_date, status,
        total_debit, total_credit, currency_code, created_at, created_by_id
    ) VALUES (
        p_company_id, p_voucher_type, p_voucher_id, p_revision, p_posting_date, 'committed',
        v_total_debit, v_total_credit, p_currency, now(), p_created_by
    ) RETURNING id INTO v_posting_id;

    FOR v_line IN SELECT * FROM jsonb_array_elements(p_lines)
    LOOP
        v_index := v_index + 1;
        INSERT INTO ledger_glentry (
            posting_id, company_id, line_no, posting_date, account_id, party_type, party_id,
            debit, credit, currency_code, debit_fc, credit_fc, txn_currency, txn_rate,
            against, against_voucher_type, against_voucher_id, voucher_detail_id,
            is_opening, is_advance, fiscal_year, remarks, created_at, created_by_id
        ) VALUES (
            v_posting_id, p_company_id, v_index, p_posting_date,
            (v_line->>'account_id')::bigint,
            coalesce(v_line->>'party_type', ''), coalesce(v_line->>'party_id', ''),
            coalesce((v_line->>'debit')::numeric, 0), coalesce((v_line->>'credit')::numeric, 0),
            p_currency,
            coalesce((v_line->>'debit_fc')::numeric, 0), coalesce((v_line->>'credit_fc')::numeric, 0),
            coalesce(v_line->>'txn_currency', ''), coalesce((v_line->>'txn_rate')::numeric, 1),
            coalesce(v_line->>'against', ''), coalesce(v_line->>'against_voucher_type', ''),
            coalesce(v_line->>'against_voucher_id', ''), coalesce(v_line->>'voucher_detail_id', ''),
            coalesce((v_line->>'is_opening')::boolean, false),
            coalesce((v_line->>'is_advance')::boolean, false),
            coalesce(v_line->>'fiscal_year', ''), coalesce(v_line->>'remarks', ''),
            now(), p_created_by
        );
    END LOOP;

    PERFORM nawah_check_posting(v_posting_id);
    RETURN v_posting_id;
END;
$$ LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp;

REVOKE ALL ON FUNCTION nawah_append_posting(bigint, text, text, integer, date, text, jsonb, bigint)
    FROM PUBLIC;
GRANT EXECUTE ON FUNCTION nawah_append_posting(bigint, text, text, integer, date, text, jsonb, bigint)
    TO PUBLIC;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'nawah_app') THEN
        REVOKE INSERT, UPDATE, DELETE ON ledger_posting FROM nawah_app;
        REVOKE INSERT, UPDATE, DELETE ON ledger_glentry FROM nawah_app;
    END IF;
END $$;
"""

REVERSE = r"""
DROP FUNCTION IF EXISTS nawah_append_posting(bigint, text, text, integer, date, text, jsonb, bigint);
"""


class Migration(migrations.Migration):
    dependencies = [("ledger", "0008_invoice_returned_net_invoice_returned_total_and_more")]
    operations = [migrations.RunSQL(SQL, REVERSE)]
