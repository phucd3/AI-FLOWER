BEGIN;

CREATE TABLE public.commercial_voucher_terms (
    voucher_id integer PRIMARY KEY REFERENCES public.vouchers(id),
    budget_vnd bigint NOT NULL CHECK (budget_vnd > 0),
    enabled boolean NOT NULL,
    funded_by text NOT NULL CHECK (funded_by = 'SELLER'),
    product_ids jsonb NOT NULL CHECK (jsonb_typeof(product_ids) = 'array'),
    variant_ids jsonb NOT NULL CHECK (jsonb_typeof(variant_ids) = 'array'),
    target_segment text CHECK (target_segment IN ('NEW','RETURNING','LOYAL','VIP','AT_RISK','INACTIVE','POTENTIAL'))
);
GRANT SELECT, INSERT ON public.commercial_voucher_terms TO flower_commercial_api;

COMMIT;
