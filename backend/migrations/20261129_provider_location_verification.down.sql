-- Never discard provider-verification audit rows during rollback.
BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(414914059, 1);

DO $$ BEGIN
    IF EXISTS (
        SELECT 1 FROM public.routing_location_approvals
        WHERE verification_source <> 'ADMIN'
    ) THEN
        RAISE EXCEPTION 'Retain provider-verified location audit rows; use the previous application code without rolling back this schema.';
    END IF;
    IF to_regclass('public.routing_location_proof_uses') IS NOT NULL THEN
        IF EXISTS (
            SELECT 1 FROM public.routing_location_proof_uses
            WHERE expires_at > CURRENT_TIMESTAMP
        ) THEN
            RAISE EXCEPTION 'Wait for outstanding provider-location proofs to expire before rolling back this schema.';
        END IF;
    END IF;
END $$;

ALTER TABLE public.routing_location_approvals
    DROP CONSTRAINT IF EXISTS ck_routing_location_verification_evidence;
ALTER TABLE public.routing_location_approvals
    ALTER COLUMN approved_by SET NOT NULL;
ALTER TABLE public.routing_location_approvals
    DROP COLUMN IF EXISTS provider_evidence_hash;
ALTER TABLE public.routing_location_approvals
    DROP COLUMN IF EXISTS verification_source;
DROP FUNCTION IF EXISTS public.consume_routing_location_proof(text, timestamptz);
DROP TABLE IF EXISTS public.routing_location_proof_uses;
COMMIT;
