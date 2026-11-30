BEGIN;

DO $$
BEGIN
    IF EXISTS (SELECT FROM public.commercial_voucher_funding_drafts)
       OR EXISTS (SELECT FROM public.commercial_voucher_item_funding) THEN
        RAISE EXCEPTION 'Cannot remove Commercial voucher funding history';
    END IF;
END;
$$;
DROP TABLE public.commercial_voucher_item_funding, public.commercial_voucher_funding_drafts;

COMMIT;
