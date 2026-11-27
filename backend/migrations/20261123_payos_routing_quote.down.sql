BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(414914059, 1);
LOCK TABLE public.payos_routing_quotes IN ACCESS EXCLUSIVE MODE;

DO $$
BEGIN
    IF current_database() <> 'ai_flower_staging' OR current_user <> 'flower_staging_migrator'
        OR session_user <> 'flower_staging_migrator' THEN
        RAISE EXCEPTION 'Rollback requires the staging database and migration role';
    END IF;
    IF EXISTS (SELECT 1 FROM public.payos_routing_quotes LIMIT 1) THEN
        RAISE EXCEPTION 'Rollback refused: retain signed routing proof for existing payments';
    END IF;
END;
$$;

DROP TABLE public.payos_routing_quotes;
COMMIT;
