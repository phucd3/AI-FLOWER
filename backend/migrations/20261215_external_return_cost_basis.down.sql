BEGIN;
DO $$ BEGIN
 IF EXISTS(SELECT FROM public.external_return_cost_basis) THEN RAISE EXCEPTION 'Cannot remove retained external return cost proof'; END IF;
END $$;
-- Keep the additive fail-closed boundary for a compatible writer-frozen rollback.
COMMIT;
