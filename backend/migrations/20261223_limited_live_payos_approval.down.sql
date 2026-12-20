BEGIN;

LOCK TABLE public.limited_live_payos_pilot IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT FROM public.limited_live_payos_pilot WHERE approved_quote IS NOT NULL OR amount_vnd <> 2000) THEN
        RAISE EXCEPTION 'LIMITED_LIVE_PAYOS_APPROVAL_REQUIRES_COMPATIBLE_RUNTIME';
    END IF;
END;
$$;
ALTER TABLE public.limited_live_payos_pilot
    DROP CONSTRAINT limited_live_payos_quote_snapshot,
    DROP COLUMN approved_quote,
    DROP COLUMN quote_expires_at,
    DROP COLUMN amount_vnd;

COMMIT;
