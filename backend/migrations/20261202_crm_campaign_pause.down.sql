BEGIN;

-- Validation fails atomically if the older schema cannot hold existing audit history.
ALTER TABLE public.crm_campaigns ADD CONSTRAINT crm_campaigns_check CHECK (
    (status = 'APPROVED') = (approved_by IS NOT NULL AND approved_at IS NOT NULL)
);
ALTER TABLE public.crm_campaigns DROP CONSTRAINT ck_crm_campaign_approval;
ALTER TABLE public.crm_campaigns DROP COLUMN paused_at;

COMMIT;
