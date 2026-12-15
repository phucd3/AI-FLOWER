BEGIN;
-- Removing guards would leave retained money history writable by older code.
DO $$ BEGIN
 IF EXISTS(SELECT FROM public.financial_cases c JOIN public.seller_orders s ON s.id=c.parcel_id WHERE s.fulfillment_method='EXTERNAL')
    OR EXISTS(SELECT FROM public.seller_settlements x JOIN public.seller_orders s ON s.id=x.seller_order_id WHERE s.fulfillment_method='EXTERNAL')
 THEN RAISE EXCEPTION 'Cannot remove carrier finance proof/history; compatible writer-frozen rollback required'; END IF;
END $$;
-- Additive safety boundary deliberately retained even for an empty TEST rollback.
COMMIT;
