-- Additive TEST rehearsal only. No voucher money, funding or redemption rewrite.
BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059,1717);
CREATE TABLE IF NOT EXISTS public.marketplace_shop_follows (
 customer_id integer NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
 shop_id integer NOT NULL REFERENCES public.shops(id) ON DELETE RESTRICT,
 created_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
 PRIMARY KEY(customer_id,shop_id)
);
CREATE TABLE IF NOT EXISTS public.marketplace_voucher_publications (
 voucher_id integer PRIMARY KEY REFERENCES public.vouchers(id) ON DELETE RESTRICT,
 followers_only boolean NOT NULL,
 published_by integer NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
 published_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);
CREATE TABLE IF NOT EXISTS public.marketplace_customer_vouchers (
 customer_id integer NOT NULL REFERENCES public.users(id) ON DELETE RESTRICT,
 voucher_id integer NOT NULL REFERENCES public.marketplace_voucher_publications(voucher_id) ON DELETE RESTRICT,
 saved_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
 PRIMARY KEY(customer_id,voucher_id)
);
CREATE OR REPLACE FUNCTION public.protect_marketplace_publication() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
BEGIN
 IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'Published voucher audience is immutable'; END IF;
 IF NOT EXISTS(SELECT FROM public.users u WHERE u.id=NEW.published_by AND u.status='ACTIVE' AND
   (u.role='ADMIN' OR (u.role='SELLER' AND EXISTS(SELECT FROM public.vouchers v
    JOIN public.shops s ON s.id=v.shop_id JOIN public.sellers e ON e.id=s.seller_id
    WHERE v.id=NEW.voucher_id AND v.scope='SHOP' AND e.user_id=u.id))))
 THEN RAISE EXCEPTION 'Voucher publication owner required'; END IF;
 IF NEW.followers_only AND NOT EXISTS(SELECT FROM public.vouchers v WHERE v.id=NEW.voucher_id AND v.scope='SHOP')
 THEN RAISE EXCEPTION 'Follower voucher must belong to a Shop'; END IF;
 RETURN NEW;
END $$;
DROP TRIGGER IF EXISTS marketplace_publication_guard ON public.marketplace_voucher_publications;
CREATE TRIGGER marketplace_publication_guard BEFORE INSERT OR UPDATE OR DELETE ON public.marketplace_voucher_publications
FOR EACH ROW EXECUTE FUNCTION public.protect_marketplace_publication();
DROP TRIGGER IF EXISTS marketplace_publication_truncate_guard ON public.marketplace_voucher_publications;
CREATE TRIGGER marketplace_publication_truncate_guard BEFORE TRUNCATE ON public.marketplace_voucher_publications
FOR EACH STATEMENT EXECUTE FUNCTION public.protect_marketplace_publication();
REVOKE ALL ON public.marketplace_shop_follows,public.marketplace_customer_vouchers,public.marketplace_voucher_publications FROM PUBLIC;
REVOKE ALL ON public.marketplace_shop_follows,public.marketplace_customer_vouchers,public.marketplace_voucher_publications FROM flower_commercial_api;
GRANT SELECT,INSERT,DELETE ON public.marketplace_shop_follows TO flower_commercial_api;
GRANT SELECT,INSERT ON public.marketplace_customer_vouchers,public.marketplace_voucher_publications TO flower_commercial_api;
REVOKE ALL ON FUNCTION public.protect_marketplace_publication() FROM PUBLIC;
COMMIT;
