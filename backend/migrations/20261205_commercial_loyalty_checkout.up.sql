BEGIN;
CREATE TABLE public.commercial_loyalty_checkout (
    order_id integer PRIMARY KEY REFERENCES public.crm_loyalty_order_policy(order_id),
    policy_id integer NOT NULL REFERENCES public.crm_policy_versions(id),
    points bigint NOT NULL CHECK (points > 0),
    rate_vnd bigint NOT NULL CHECK (rate_vnd > 0),
    discount_vnd bigint NOT NULL CHECK (discount_vnd > 0 AND discount_vnd = points * rate_vnd),
    funded_by text NOT NULL DEFAULT 'PLATFORM' CHECK (funded_by = 'PLATFORM')
);
CREATE TABLE public.commercial_loyalty_parcel_discount (
    parcel_id integer PRIMARY KEY REFERENCES public.seller_orders(id),
    order_id integer NOT NULL REFERENCES public.commercial_loyalty_checkout(order_id),
    points bigint NOT NULL CHECK (points > 0),
    discount_vnd bigint NOT NULL CHECK (discount_vnd > 0)
);
CREATE INDEX ix_loyalty_parcel_order ON public.commercial_loyalty_parcel_discount(order_id);
CREATE TABLE public.commercial_loyalty_item_discount (
    order_item_id integer PRIMARY KEY REFERENCES public.order_items(id),
    parcel_id integer NOT NULL REFERENCES public.commercial_loyalty_parcel_discount(parcel_id),
    policy_id integer NOT NULL REFERENCES public.crm_policy_versions(id),
    discount_vnd bigint NOT NULL CHECK (discount_vnd > 0),
    rate_vnd bigint NOT NULL CHECK (rate_vnd > 0),
    funded_by text NOT NULL DEFAULT 'PLATFORM' CHECK (funded_by = 'PLATFORM')
);
CREATE INDEX ix_loyalty_item_parcel ON public.commercial_loyalty_item_discount(parcel_id);
GRANT SELECT, INSERT ON public.commercial_loyalty_checkout, public.commercial_loyalty_parcel_discount,
    public.commercial_loyalty_item_discount TO flower_commercial_api;
COMMIT;
