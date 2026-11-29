-- Commercial-only audit fields for backend-verified VIETMAP Place/Reverse locations.
-- Existing Admin approvals remain unchanged and are labelled ADMIN by default.
BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(414914059, 1);

ALTER TABLE public.routing_location_approvals
    ADD COLUMN IF NOT EXISTS verification_source varchar(24) NOT NULL DEFAULT 'ADMIN';
ALTER TABLE public.routing_location_approvals
    ADD COLUMN IF NOT EXISTS provider_evidence_hash char(64);
ALTER TABLE public.routing_location_approvals
    ALTER COLUMN approved_by DROP NOT NULL;
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM public.routing_location_approvals WHERE verification_source IS NULL) THEN
        RAISE EXCEPTION 'Existing routing-location rows have no verification source; classify them before migration';
    END IF;
END $$;
ALTER TABLE public.routing_location_approvals
    ALTER COLUMN verification_source SET NOT NULL;

DO $$
DECLARE existing_definition text;
DECLARE existing_validated boolean;
BEGIN
    -- Fail closed if rows cannot be represented by the stricter source/hash contract.
    IF EXISTS (
        SELECT 1 FROM public.routing_location_approvals
        WHERE (verification_source = 'ADMIN'
               AND (approved_by IS NULL OR provider_evidence_hash IS NOT NULL))
           OR (verification_source IN ('VIETMAP_PLACE_V4', 'VIETMAP_REVERSE_V4')
               AND (provider_evidence_hash IS NULL OR provider_evidence_hash !~ '^[0-9a-f]{64}$'))
           OR verification_source NOT IN ('ADMIN', 'VIETMAP_PLACE_V4', 'VIETMAP_REVERSE_V4')
    ) THEN
        RAISE EXCEPTION 'Existing routing-location verification rows need manual review before tightening the evidence constraint';
    END IF;

    SELECT pg_get_constraintdef(oid), convalidated
      INTO existing_definition, existing_validated
    FROM pg_constraint
    WHERE conname = 'ck_routing_location_verification_evidence'
      AND conrelid = 'public.routing_location_approvals'::regclass;
    IF existing_definition IS NOT NULL
       AND (position('provider_evidence_hash IS NOT NULL' in existing_definition) = 0
            OR position('approved_by IS NULL' in existing_definition) > 0
            OR position('VIETMAP_PLACE_V4' in existing_definition) = 0
            OR position('VIETMAP_REVERSE_V4' in existing_definition) = 0) THEN
        ALTER TABLE public.routing_location_approvals
            DROP CONSTRAINT ck_routing_location_verification_evidence;
        existing_definition := NULL;
    END IF;

    IF existing_definition IS NULL THEN
        ALTER TABLE public.routing_location_approvals
            ADD CONSTRAINT ck_routing_location_verification_evidence CHECK (
                (verification_source = 'ADMIN'
                 AND approved_by IS NOT NULL
                 AND provider_evidence_hash IS NULL)
                OR
                (verification_source IN ('VIETMAP_PLACE_V4', 'VIETMAP_REVERSE_V4')
                 AND provider_evidence_hash IS NOT NULL
                 AND provider_evidence_hash ~ '^[0-9a-f]{64}$')
            );
    ELSIF NOT existing_validated THEN
        ALTER TABLE public.routing_location_approvals
            VALIDATE CONSTRAINT ck_routing_location_verification_evidence;
    END IF;
END $$;

-- One-use nonces prevent a signed 10-minute provider proof from being replayed
-- against another address or concurrently consumed twice. No location data is stored here.
CREATE TABLE IF NOT EXISTS public.routing_location_proof_uses (
    proof_jti varchar(32) PRIMARY KEY,
    expires_at timestamptz NOT NULL,
    CHECK (proof_jti ~ '^[0-9a-f]{32}$')
);
CREATE INDEX IF NOT EXISTS ix_routing_location_proof_uses_expires_at
    ON public.routing_location_proof_uses (expires_at);
REVOKE ALL ON public.routing_location_proof_uses FROM PUBLIC;
REVOKE ALL ON public.routing_location_proof_uses FROM flower_commercial_api;

-- Expose one atomic consume operation instead of table writes. This preserves
-- one-use proof semantics without giving the runtime role permission to erase
-- active replay markers. The table owner is the migration role.
CREATE OR REPLACE FUNCTION public.consume_routing_location_proof(
    p_proof_jti text,
    p_expires_at timestamptz
) RETURNS boolean
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = pg_catalog, public
AS $$
BEGIN
    IF p_proof_jti !~ '^[0-9a-f]{32}$'
       OR p_expires_at <= CURRENT_TIMESTAMP
       OR p_expires_at > CURRENT_TIMESTAMP + INTERVAL '10 minutes 5 seconds' THEN
        RETURN FALSE;
    END IF;

    DELETE FROM public.routing_location_proof_uses
    WHERE expires_at < CURRENT_TIMESTAMP - INTERVAL '1 day';

    INSERT INTO public.routing_location_proof_uses (proof_jti, expires_at)
    VALUES (p_proof_jti, p_expires_at)
    ON CONFLICT (proof_jti) DO NOTHING;
    RETURN FOUND;
END $$;
REVOKE ALL ON FUNCTION public.consume_routing_location_proof(text, timestamptz) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.consume_routing_location_proof(text, timestamptz) TO flower_commercial_api;
COMMIT;
