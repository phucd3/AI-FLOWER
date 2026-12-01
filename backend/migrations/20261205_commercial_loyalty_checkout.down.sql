BEGIN;
LOCK TABLE public.commercial_loyalty_checkout, public.commercial_loyalty_parcel_discount,
    public.commercial_loyalty_item_discount IN ACCESS EXCLUSIVE MODE;
DO $$ BEGIN
    IF EXISTS (SELECT FROM public.commercial_loyalty_checkout) THEN
        RAISE EXCEPTION 'Cannot remove Commercial loyalty checkout history';
    END IF;
END $$;
DROP TABLE public.commercial_loyalty_item_discount, public.commercial_loyalty_parcel_discount,
    public.commercial_loyalty_checkout;
COMMIT;
