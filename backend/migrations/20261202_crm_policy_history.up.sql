BEGIN;

ALTER TABLE public.crm_policy_versions DROP CONSTRAINT crm_policy_versions_check;
ALTER TABLE public.crm_policy_versions ADD CONSTRAINT ck_crm_policy_approval CHECK (
    (status = 'DRAFT' AND approved_by IS NULL AND approved_at IS NULL)
    OR (status IN ('APPROVED', 'RETIRED') AND approved_by IS NOT NULL AND approved_at IS NOT NULL)
    OR (status = 'RETIRED' AND approved_by IS NULL AND approved_at IS NULL)
);
CREATE UNIQUE INDEX uq_crm_policy_one_active ON public.crm_policy_versions (policy_type) WHERE status = 'APPROVED';

COMMIT;
