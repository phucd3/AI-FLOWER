BEGIN;
DO $$ BEGIN
 IF EXISTS(SELECT FROM public.external_nonbatch_returns) THEN RAISE EXCEPTION 'Retained nonbatch return history requires compatible writer-frozen rollback'; END IF;
END $$;
-- Safety guards deliberately retained; no physical proof deletion.
COMMIT;
