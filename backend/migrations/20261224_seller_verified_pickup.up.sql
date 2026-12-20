BEGIN;

CREATE TABLE public.shop_pickup_address_history (
    shop_id integer NOT NULL REFERENCES public.shops(id) ON DELETE RESTRICT,
    revision varchar(32) NOT NULL CHECK (revision ~ '^[0-9a-f]{32}$'),
    confirmed_at timestamptz NOT NULL,
    address varchar(255) NOT NULL CHECK (length(btrim(address)) >= 5),
    city varchar(100) NOT NULL CHECK (length(btrim(city)) >= 2),
    district varchar(100),
    latitude numeric(10,7) NOT NULL CHECK (latitude BETWEEN -90 AND 90),
    longitude numeric(10,7) NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    PRIMARY KEY (shop_id, revision)
);
CREATE INDEX shop_pickup_address_history_lock ON public.shop_pickup_address_history (shop_id, confirmed_at DESC);

CREATE TABLE public.delivery_pickup_address (
    delivery_id integer PRIMARY KEY REFERENCES public.deliveries(id) ON DELETE RESTRICT,
    shop_id integer NOT NULL,
    revision varchar(32) NOT NULL,
    FOREIGN KEY (shop_id, revision) REFERENCES public.shop_pickup_address_history(shop_id, revision) ON DELETE RESTRICT
);

CREATE FUNCTION public.check_delivery_pickup_shop() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    IF NOT EXISTS (SELECT FROM public.deliveries WHERE id=NEW.delivery_id AND shop_id=NEW.shop_id) THEN
        RAISE EXCEPTION 'PICKUP_ADDRESS_SHOP_MISMATCH' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER delivery_pickup_shop_match BEFORE INSERT ON public.delivery_pickup_address
FOR EACH ROW EXECUTE FUNCTION public.check_delivery_pickup_shop();

CREATE FUNCTION public.deny_pickup_history_changes() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'PICKUP_ADDRESS_HISTORY_IMMUTABLE' USING ERRCODE='23514';
END;
$$;
CREATE TRIGGER shop_pickup_history_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
ON public.shop_pickup_address_history FOR EACH STATEMENT EXECUTE FUNCTION public.deny_pickup_history_changes();
CREATE TRIGGER delivery_pickup_address_immutable BEFORE UPDATE OR DELETE OR TRUNCATE
ON public.delivery_pickup_address FOR EACH STATEMENT EXECUTE FUNCTION public.deny_pickup_history_changes();

CREATE FUNCTION public.enforce_shop_pickup_address_lock() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    IF ROW(OLD.address, OLD.city, OLD.district, OLD.latitude, OLD.longitude)
       IS DISTINCT FROM ROW(NEW.address, NEW.city, NEW.district, NEW.latitude, NEW.longitude)
       AND EXISTS (SELECT FROM public.shop_pickup_address_history h WHERE h.shop_id = OLD.id
                   AND h.confirmed_at + interval '168 hours' > clock_timestamp()) THEN
        RAISE EXCEPTION 'ADDRESS_CHANGE_LOCKED' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER shop_pickup_address_lock BEFORE UPDATE OF address, city, district, latitude, longitude
ON public.shops FOR EACH ROW EXECUTE FUNCTION public.enforce_shop_pickup_address_lock();

REVOKE ALL ON public.shop_pickup_address_history, public.delivery_pickup_address FROM PUBLIC, flower_commercial_api;
GRANT SELECT, INSERT ON public.shop_pickup_address_history, public.delivery_pickup_address TO flower_commercial_api;
COMMIT;
