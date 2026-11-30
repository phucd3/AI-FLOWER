BEGIN;

ALTER TABLE public.commercial_order_origin ADD COLUMN money_version smallint
    CHECK (money_version = 1);

COMMIT;
