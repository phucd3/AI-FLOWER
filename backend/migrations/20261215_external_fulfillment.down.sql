BEGIN;
DO $$ BEGIN
 IF EXISTS(SELECT 1 FROM public.external_shipments) OR EXISTS(SELECT 1 FROM public.product_variants WHERE shipping_method!='INTERNAL')
 OR EXISTS(SELECT 1 FROM public.seller_orders WHERE fulfillment_method='EXTERNAL') OR EXISTS(SELECT 1 FROM public.orders WHERE delivery_type='EXTERNAL')
 THEN RAISE EXCEPTION 'External fulfillment history exists; retain additive schema'; END IF;
END $$;
DROP TABLE public.external_shipments;
DROP TRIGGER external_driver_job_fence ON public.delivery_jobs;
DROP FUNCTION public.reject_external_driver_job();
DROP FUNCTION public.protect_external_shipment();
-- Keep discriminator columns/defaults for compatible application rollback.
COMMIT;
