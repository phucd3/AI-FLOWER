BEGIN;

DO $$
BEGIN
    IF (SELECT data_mode FROM public.commercial_provenance) IS DISTINCT FROM 'TEST'
       OR EXISTS (SELECT FROM public.local_shipping_cod_accounting)
       OR EXISTS (SELECT FROM public.local_shipping_cod_transfers) THEN
        RAISE EXCEPTION 'Remove local COD freight settlement only on unused Commercial TEST';
    END IF;
END $$;

DROP TRIGGER local_shipping_cod_accounting_required ON public.seller_settlements;
DROP TRIGGER local_shipping_cod_settlement_immutable ON public.seller_settlements;
DROP TRIGGER local_shipping_cod_driver_income_immutable ON public.driver_earnings;
DROP TABLE public.local_shipping_cod_accounting, public.local_shipping_cod_transfers;
DROP FUNCTION public.require_local_shipping_cod_accounting();
DROP FUNCTION public.protect_local_shipping_cod_sources();
DROP FUNCTION public.protect_local_shipping_cod_accounting();
DROP FUNCTION public.guard_local_shipping_cod_accounting();
DROP FUNCTION public.local_shipping_verified_cod_event(integer,integer,integer,text,integer,numeric);

COMMIT;
