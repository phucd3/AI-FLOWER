BEGIN;
SET LOCAL lock_timeout='5s';
DO $$ BEGIN
 IF EXISTS(SELECT FROM public.external_claim_events) OR EXISTS(SELECT FROM public.external_documents)
 THEN RAISE EXCEPTION 'Cannot remove external claim/document history'; END IF;
END $$;
-- Keep additive protected tables for a compatible, writer-frozen rollback.
COMMIT;
