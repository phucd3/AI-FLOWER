BEGIN;
ALTER TABLE public.commercial_voucher_terms ADD COLUMN policy_enabled boolean;
ALTER TABLE public.commercial_voucher_terms DROP CONSTRAINT commercial_voucher_terms_funded_by_check;
ALTER TABLE public.commercial_voucher_terms ADD CONSTRAINT commercial_voucher_terms_funded_by_check
    CHECK (funded_by IN ('SELLER','PLATFORM','CO_FUNDED'));

CREATE TABLE public.commercial_voucher_funding_approvals (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    draft_id integer NOT NULL UNIQUE REFERENCES public.commercial_voucher_funding_drafts(id),
    approved_by integer NOT NULL REFERENCES public.users(id),
    approved_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);
CREATE TABLE public.commercial_voucher_funding_refunds (
    case_id varchar(32) NOT NULL REFERENCES public.financial_cases(id),
    order_item_id integer NOT NULL REFERENCES public.order_items(id),
    goods_vnd bigint NOT NULL CHECK (goods_vnd >= 0),
    seller_vnd bigint NOT NULL CHECK (seller_vnd >= 0),
    platform_vnd bigint NOT NULL CHECK (platform_vnd >= 0),
    PRIMARY KEY (case_id, order_item_id)
);
CREATE INDEX commercial_voucher_refunds_item ON public.commercial_voucher_funding_refunds(order_item_id);
CREATE TABLE public.commercial_parcel_subsidy_commission (
    parcel_id integer PRIMARY KEY REFERENCES public.seller_orders(id),
    rate numeric(5,2) NOT NULL CHECK (rate BETWEEN 0 AND 100),
    taxable_voucher bigint NOT NULL CHECK (taxable_voucher >= 0),
    taxable_points bigint NOT NULL CHECK (taxable_points >= 0)
);
GRANT SELECT, INSERT ON public.commercial_parcel_subsidy_commission TO flower_commercial_api;
-- Older checkouts read only enabled and would charge all funding to the shop.
-- Preserve the configured state separately when upgrading a legacy Seller code.
CREATE FUNCTION public.guard_legacy_voucher_checkout() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = pg_catalog AS $$
BEGIN
    UPDATE public.commercial_voucher_terms t
    SET policy_enabled = t.enabled, enabled = false
    FROM public.commercial_voucher_funding_drafts d
    WHERE d.id = NEW.draft_id AND d.voucher_id = t.voucher_id AND t.policy_enabled IS NULL;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION public.guard_legacy_voucher_checkout() FROM PUBLIC;
CREATE TRIGGER guard_legacy_voucher AFTER INSERT ON public.commercial_voucher_funding_approvals
    FOR EACH ROW EXECUTE FUNCTION public.guard_legacy_voucher_checkout();
GRANT SELECT, INSERT ON public.commercial_voucher_funding_approvals, public.commercial_voucher_funding_refunds
    TO flower_commercial_api;
GRANT USAGE, SELECT ON SEQUENCE public.commercial_voucher_funding_approvals_id_seq TO flower_commercial_api;
COMMIT;
