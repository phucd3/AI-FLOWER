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

DO $$
DECLARE existing_definition text;
BEGIN
    SELECT pg_get_constraintdef(oid) INTO existing_definition
    FROM pg_constraint
    WHERE conname = 'ck_routing_location_verification_evidence'
      AND conrelid = 'public.routing_location_approvals'::regclass;
    IF existing_definition IS NULL THEN
        ALTER TABLE public.routing_location_approvals
            ADD CONSTRAINT ck_routing_location_verification_evidence CHECK (
                (verification_source = 'ADMIN' AND approved_by IS NOT NULL AND provider_evidence_hash IS NULL)
                OR
                (verification_source IN ('VIETMAP_PLACE_V4', 'VIETMAP_REVERSE_V4')
                 AND provider_evidence_hash ~ '^[0-9a-f]{64}$')
            );
    ELSIF position('verification_source' in existing_definition) = 0
       OR position('provider_evidence_hash' in existing_definition) = 0
       OR position('VIETMAP_PLACE_V4' in existing_definition) = 0
       OR position('VIETMAP_REVERSE_V4' in existing_definition) = 0 THEN
        RAISE EXCEPTION 'Unexpected provider-location verification constraint definition';
    END IF;
END $$;
COMMIT;
