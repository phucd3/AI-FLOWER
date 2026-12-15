-- History-preserving rollback: restore an older image only under a qualified freeze.
BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059,1515);
DO $$ BEGIN
 IF EXISTS(SELECT FROM public.external_shipment_events) OR EXISTS(SELECT FROM public.operation_notifications WHERE external_event_id IS NOT NULL)
 THEN RAISE EXCEPTION 'Cannot remove external lifecycle history'; END IF;
END $$;
-- Additive tables/columns and protective functions deliberately retained.
COMMIT;
