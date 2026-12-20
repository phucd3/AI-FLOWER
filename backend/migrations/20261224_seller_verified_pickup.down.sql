BEGIN;
LOCK TABLE public.shop_pickup_address_history, public.delivery_pickup_address IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT FROM public.shop_pickup_address_history) OR EXISTS (SELECT FROM public.delivery_pickup_address) THEN
        RAISE EXCEPTION 'PICKUP_HISTORY_REQUIRES_COMPATIBLE_RUNTIME';
    END IF;
END;
$$;
DROP TRIGGER shop_pickup_address_lock ON public.shops;
DROP FUNCTION public.enforce_shop_pickup_address_lock();
DROP TABLE public.delivery_pickup_address, public.shop_pickup_address_history;
DROP FUNCTION public.deny_pickup_history_changes();
DROP FUNCTION public.check_delivery_pickup_shop();
COMMIT;
