BEGIN;

ALTER TABLE public.limited_live_payos_pilot
    ADD COLUMN IF NOT EXISTS amount_vnd integer NOT NULL DEFAULT 2000 CHECK (amount_vnd >= 2000),
    ADD COLUMN IF NOT EXISTS approved_quote jsonb,
    ADD COLUMN IF NOT EXISTS quote_expires_at timestamptz;
ALTER TABLE public.limited_live_payos_pilot DROP CONSTRAINT IF EXISTS limited_live_payos_quote_snapshot;
ALTER TABLE public.limited_live_payos_pilot ADD CONSTRAINT limited_live_payos_quote_snapshot CHECK (
    (approved_quote IS NULL AND quote_expires_at IS NULL AND amount_vnd = 2000)
    OR (approved_quote IS NOT NULL AND jsonb_typeof(approved_quote) = 'object'
        AND approved_quote ?& ARRAY['address_id','shop_id','delivery_type','delivery_date','time_slot',
                                      'goods_vnd','freight_vnd','amount_vnd','expires_at']
        AND approved_quote->'amount_vnd' = to_jsonb(amount_vnd)
        AND quote_expires_at IS NOT NULL)
);

COMMIT;
