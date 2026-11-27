-- Run through app.railway_staging migrate-payos-routing, which owns the transaction.
CREATE TABLE public.payos_routing_quotes (
    order_id integer PRIMARY KEY REFERENCES public.orders(id),
    quote_id varchar(32) NOT NULL UNIQUE CHECK (quote_id ~ '^[0-9a-f]{32}$'),
    shop_id integer NOT NULL CHECK (shop_id > 0),
    address_id integer NOT NULL CHECK (address_id > 0),
    pickup_revision varchar(32) NOT NULL CHECK (pickup_revision ~ '^[0-9a-f]{32}$'),
    destination_revision varchar(32) NOT NULL CHECK (destination_revision ~ '^[0-9a-f]{32}$')
);

REVOKE ALL ON TABLE public.payos_routing_quotes FROM PUBLIC, flower_staging_api;
GRANT SELECT, INSERT ON TABLE public.payos_routing_quotes TO flower_staging_api;
