BEGIN;

ALTER TABLE public.crm_loyalty_ledger
    ADD COLUMN policy_id integer REFERENCES public.crm_policy_versions(id),
    ADD COLUMN lot_id integer REFERENCES public.crm_loyalty_ledger(id),
    ADD COLUMN points_quantity bigint CHECK (points_quantity > 0),
    ALTER COLUMN points_delta TYPE bigint,
    ALTER COLUMN points_balance_after TYPE bigint,
    DROP CONSTRAINT crm_loyalty_ledger_entry_type_check,
    DROP CONSTRAINT crm_loyalty_ledger_points_delta_check;
ALTER TABLE public.crm_loyalty_ledger
    ADD CONSTRAINT ck_crm_loyalty_event_type CHECK (entry_type IN
        ('EARN','HOLD','REDEEM','RELEASE','EXPIRE','REVERSAL','DEBT_OFFSET','ADJUSTMENT')),
    ADD CONSTRAINT ck_crm_loyalty_event_delta CHECK (
        (points_quantity IS NULL AND points_delta <> 0)
        OR (points_quantity IS NOT NULL AND policy_id IS NOT NULL AND order_id IS NOT NULL AND (
            (entry_type = 'EARN' AND lot_id IS NULL AND expires_at IS NOT NULL AND points_delta = points_quantity)
            OR (lot_id IS NOT NULL AND (
                (entry_type IN ('HOLD','DEBT_OFFSET') AND points_delta = -points_quantity)
                OR (entry_type IN ('REDEEM','RELEASE','REVERSAL') AND points_delta = 0)
            ))
        ))
    );
CREATE INDEX ix_crm_loyalty_lot ON public.crm_loyalty_ledger(lot_id) WHERE lot_id IS NOT NULL;

CREATE TABLE public.crm_loyalty_order_policy (
    order_id integer PRIMARY KEY REFERENCES public.orders(id),
    policy_id integer NOT NULL REFERENCES public.crm_policy_versions(id),
    terms jsonb NOT NULL CHECK (jsonb_typeof(terms) = 'object')
);
GRANT SELECT, INSERT ON public.crm_loyalty_order_policy TO flower_commercial_api;

COMMIT;
