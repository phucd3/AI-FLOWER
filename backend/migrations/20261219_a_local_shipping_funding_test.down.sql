BEGIN;

DO $$
BEGIN
    IF (SELECT data_mode FROM public.commercial_provenance) IS DISTINCT FROM 'TEST'
            OR EXISTS (SELECT FROM public.local_shipping_funding_events) THEN
        RAISE EXCEPTION 'Preserve local shipping Seller funding history';
    END IF;
END $$;

DROP TRIGGER local_shipping_funding_match_wallet_entry ON public.wallet_transactions;
DROP TABLE public.local_shipping_funding_events;
DROP FUNCTION public.post_local_shipping_funding_event(), public.reject_local_shipping_funding_write(),
    public.require_local_shipping_funding_event();

COMMIT;
