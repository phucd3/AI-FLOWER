BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(414914059, 1);
LOCK TABLE public.external_payment_attempts, public.external_payment_receipts,
    public.external_checkout_schema_version IN ACCESS EXCLUSIVE MODE;

DO $$
BEGIN
    IF current_database() <> 'ai_flower_staging' OR current_user <> 'flower_staging_migrator'
        OR session_user <> 'flower_staging_migrator' THEN
        RAISE EXCEPTION 'Rollback requires the staging database and migration role';
    END IF;
    IF NOT EXISTS (SELECT 1 FROM public.external_checkout_schema_version WHERE version = '20261122_external_checkout') THEN
        RAISE EXCEPTION 'Unexpected payOS schema version';
    END IF;
    IF EXISTS (SELECT 1 FROM public.external_payment_attempts LIMIT 1)
        OR EXISTS (SELECT 1 FROM public.external_payment_receipts LIMIT 1) THEN
        RAISE EXCEPTION 'Rollback refused: retain payment attempts for reconciliation';
    END IF;
END;
$$;

DROP TABLE public.external_payment_receipts, public.external_payment_attempts, public.external_checkout_schema_version;
DROP SEQUENCE public.external_payos_order_code;
COMMIT;
