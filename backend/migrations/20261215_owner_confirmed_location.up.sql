-- Additive marketplace self-service: retain existing evidence and Admin risk flags.
BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(414914059, 1);
ALTER TABLE public.routing_location_approvals
    ADD COLUMN IF NOT EXISTS review_required boolean NOT NULL DEFAULT FALSE;
ALTER TABLE public.routing_location_approvals
    DROP CONSTRAINT IF EXISTS ck_routing_location_verification_evidence;
ALTER TABLE public.routing_location_approvals
    ADD CONSTRAINT ck_routing_location_verification_evidence CHECK (
        (verification_source = 'ADMIN' AND approved_by IS NOT NULL AND provider_evidence_hash IS NULL)
        OR (verification_source IN ('VIETMAP_PLACE_V4', 'VIETMAP_REVERSE_V4')
            AND provider_evidence_hash IS NOT NULL AND provider_evidence_hash ~ '^[0-9a-f]{64}$')
        OR (verification_source = 'OWNER_CONFIRMED' AND approved_by IS NOT NULL
            AND provider_evidence_hash IS NOT NULL AND provider_evidence_hash ~ '^[0-9a-f]{64}$')
    );
COMMENT ON COLUMN public.routing_location_approvals.review_required IS
    'Admin risk decision: blocks provider/owner confirmation until an Admin reviews the subject.';
COMMIT;
