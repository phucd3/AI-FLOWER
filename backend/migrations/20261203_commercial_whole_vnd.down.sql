BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT FROM public.commercial_order_origin WHERE money_version IS NOT NULL) THEN
        RAISE EXCEPTION 'Cannot remove Commercial money policy history';
    END IF;
END;
$$;
ALTER TABLE public.commercial_order_origin DROP COLUMN money_version;

COMMIT;
