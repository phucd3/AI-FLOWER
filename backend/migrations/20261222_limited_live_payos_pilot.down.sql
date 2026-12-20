BEGIN;

LOCK TABLE public.limited_live_payos_pilot IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT FROM public.limited_live_payos_pilot) THEN
        RAISE EXCEPTION 'LIMITED_LIVE_PAYOS_PILOT_HISTORY_REQUIRES_COMPATIBLE_RUNTIME';
    END IF;
END;
$$;
DROP TABLE public.limited_live_payos_pilot;
DROP FUNCTION public.reject_limited_live_payos_pilot_change();

COMMIT;
