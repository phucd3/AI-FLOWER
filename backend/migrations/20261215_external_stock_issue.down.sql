-- Preserve both original Driver evidence and external handoff history.
BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059,1515);
DO $$ BEGIN
 IF EXISTS(SELECT FROM public.inventory_issues WHERE external_handoff_event_id IS NOT NULL)
 THEN RAISE EXCEPTION 'Cannot remove external stock issue history'; END IF;
END $$;
-- Keep additive proof column and protective function for a writer-frozen compatible rollback.
COMMIT;
