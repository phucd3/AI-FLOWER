-- TEST-only compatibility rollback. Never discard evidence or active risk flags.
BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(414914059, 1);
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM public.routing_location_approvals
               WHERE verification_source = 'OWNER_CONFIRMED' OR review_required) THEN
        RAISE EXCEPTION 'Owner confirmation or risk history exists; keep the additive schema';
    END IF;
END $$;
ALTER TABLE public.routing_location_approvals DROP CONSTRAINT ck_routing_location_verification_evidence;
ALTER TABLE public.routing_location_approvals
    ADD CONSTRAINT ck_routing_location_verification_evidence CHECK (
        (verification_source = 'ADMIN' AND approved_by IS NOT NULL AND provider_evidence_hash IS NULL)
        OR (verification_source IN ('VIETMAP_PLACE_V4', 'VIETMAP_REVERSE_V4')
            AND provider_evidence_hash IS NOT NULL AND provider_evidence_hash ~ '^[0-9a-f]{64}$')
    );
ALTER TABLE public.routing_location_approvals DROP COLUMN review_required;
COMMIT;
