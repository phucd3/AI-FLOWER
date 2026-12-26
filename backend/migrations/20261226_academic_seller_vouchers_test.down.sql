BEGIN;
DO $$
BEGIN
    IF (SELECT count(*) FROM public.commercial_provenance) <> 1
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode = 'TEST') THEN
        RAISE EXCEPTION 'Academic seller voucher rollback requires TEST provenance';
    END IF;
END $$;
LOCK TABLE public.academic_seller_vouchers IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT FROM public.academic_seller_vouchers) THEN
        RAISE EXCEPTION 'Keep Academic voucher history and disable the application flag instead';
    END IF;
END $$;
DROP TABLE public.academic_seller_vouchers;
COMMIT;
