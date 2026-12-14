BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF EXISTS(SELECT 1 FROM public.external_shipping_tariffs) OR EXISTS(SELECT 1 FROM public.external_tariff_retirements)
 THEN RAISE EXCEPTION 'External tariff history exists; retain additive schema for rollback'; END IF;
END $$;
DROP TABLE public.external_tariff_retirements;
DROP TABLE public.external_shipping_tariffs;
DROP FUNCTION public.protect_external_tariff();
COMMIT;
