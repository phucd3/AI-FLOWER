BEGIN;
DO $$ BEGIN
    IF EXISTS (SELECT FROM public.commercial_voucher_funding_approvals)
        OR EXISTS (SELECT FROM public.commercial_parcel_subsidy_commission)
        OR EXISTS (SELECT FROM public.commercial_voucher_funding_refunds)
        OR EXISTS (SELECT FROM public.commercial_voucher_terms WHERE funded_by <> 'SELLER') THEN
        RAISE EXCEPTION 'Cannot remove approved voucher funding history';
    END IF;
END $$;
DROP TABLE public.commercial_voucher_funding_refunds, public.commercial_voucher_funding_approvals;
DROP TABLE public.commercial_parcel_subsidy_commission;
DROP FUNCTION public.guard_legacy_voucher_checkout();
UPDATE public.commercial_voucher_terms SET enabled = policy_enabled WHERE policy_enabled IS NOT NULL;
ALTER TABLE public.commercial_voucher_terms DROP COLUMN policy_enabled;
ALTER TABLE public.commercial_voucher_terms DROP CONSTRAINT commercial_voucher_terms_funded_by_check;
ALTER TABLE public.commercial_voucher_terms ADD CONSTRAINT commercial_voucher_terms_funded_by_check CHECK (funded_by='SELLER');
COMMIT;
