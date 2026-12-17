BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.commercial_order_minimum_payable)
        OR EXISTS (SELECT 1 FROM public.commercial_voucher_terms WHERE allow_partial_discount) THEN
        RAISE EXCEPTION 'Minimum payable policy data must be preserved';
    END IF;
END;
$$;

DROP TRIGGER commercial_order_minimum_payable_insert ON public.commercial_order_origin;
DROP TABLE public.commercial_order_minimum_payable;
DROP FUNCTION public.preserve_commercial_order_minimum_payable();
DROP FUNCTION public.verify_commercial_order_minimum_payable();
ALTER TABLE public.commercial_voucher_terms DROP COLUMN allow_partial_discount;

COMMIT;
