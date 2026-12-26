BEGIN;
-- Apply manually to the reviewed isolated Academic database only.
DO $$
BEGIN
    IF (SELECT count(*) FROM public.commercial_provenance) <> 1
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode = 'TEST') THEN
        RAISE EXCEPTION 'Academic seller voucher migration requires TEST provenance';
    END IF;
END $$;

CREATE TABLE public.academic_seller_vouchers (
    voucher_id integer PRIMARY KEY REFERENCES public.commercial_voucher_terms(voucher_id),
    enabled boolean NOT NULL
);
REVOKE ALL ON public.academic_seller_vouchers FROM PUBLIC, flower_commercial_api;
GRANT SELECT, INSERT ON public.academic_seller_vouchers TO flower_commercial_api;
GRANT UPDATE (enabled) ON public.academic_seller_vouchers TO flower_commercial_api;
COMMIT;
