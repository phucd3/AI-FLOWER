BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT FROM public.commercial_voucher_terms) THEN
        RAISE EXCEPTION 'Cannot remove Commercial voucher funding and eligibility terms';
    END IF;
END;
$$;
DROP TABLE public.commercial_voucher_terms;

COMMIT;
