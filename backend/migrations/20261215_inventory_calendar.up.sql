BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(414914059,1518);
ALTER TABLE public.availability_calendar ADD COLUMN IF NOT EXISTS sale_mode varchar(20);
CREATE UNIQUE INDEX IF NOT EXISTS uq_availability_variant_day ON public.availability_calendar(variant_id,available_date);
DO $$ BEGIN
 IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid='public.availability_calendar'::regclass AND conname='ck_availability_sale_mode') THEN
 ALTER TABLE public.availability_calendar ADD CONSTRAINT ck_availability_sale_mode CHECK(sale_mode IS NULL OR sale_mode IN ('IN_STOCK','PRE_ORDER','MADE_TO_ORDER','SAME_DAY'));
 END IF;
 IF NOT EXISTS(SELECT 1 FROM pg_constraint WHERE conrelid='public.availability_calendar'::regclass AND conname='ck_availability_capacity') THEN
 ALTER TABLE public.availability_calendar ADD CONSTRAINT ck_availability_capacity CHECK(capacity>=0 AND reserved_quantity>=0 AND reserved_quantity<=capacity);
 END IF;
END $$;
ALTER TABLE public.admin_operation_audits DROP CONSTRAINT ck_admin_operation_action;
ALTER TABLE public.admin_operation_audits ADD CONSTRAINT ck_admin_operation_action CHECK(action IN ('LOCK','UNLOCK','DISABLE','UPDATE_PROFILE','NOTIFY','LOCATION_CONFIRM','LOCATION_REVIEW','LOCATION_REVOKE','CAPACITY_UPDATE'));
CREATE OR REPLACE FUNCTION public.protect_admin_operation_audit() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog, public AS $$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Account operation history is append-only';
    END IF;
    IF NEW.action='CAPACITY_UPDATE' THEN
        IF NEW.actor_id IS DISTINCT FROM NEW.target_user_id OR NEW.subject_type!='VARIANT_DAY'
           OR NEW.subject_id !~ '^[1-9][0-9]{0,9}:[0-9]{4}-[0-9]{2}-[0-9]{2}$'
           OR NOT EXISTS(SELECT 1 FROM public.product_variants v JOIN public.products p ON p.id=v.product_id
             JOIN public.shops s ON s.id=p.shop_id JOIN public.sellers seller ON seller.id=s.seller_id
             JOIN public.users u ON u.id=seller.user_id
             WHERE v.id=split_part(NEW.subject_id,':',1)::bigint AND u.id=NEW.actor_id AND u.role='SELLER' AND u.status='ACTIVE')
        THEN RAISE EXCEPTION 'Active SKU owner required for calendar audit'; END IF;
    ELSIF NEW.action='LOCATION_CONFIRM' THEN
        IF NEW.actor_id IS DISTINCT FROM NEW.target_user_id OR NOT EXISTS(
            SELECT 1 FROM public.users WHERE id=NEW.actor_id AND role IN ('CUSTOMER','SELLER') AND status='ACTIVE'
        ) THEN RAISE EXCEPTION 'An active location owner is required'; END IF;
    ELSIF NOT EXISTS(SELECT 1 FROM public.users WHERE id=NEW.actor_id AND role='ADMIN' AND status='ACTIVE') THEN
        RAISE EXCEPTION 'An active Admin is required';
    END IF;
    IF NEW.action IN ('LOCATION_CONFIRM','LOCATION_REVIEW','LOCATION_REVOKE') THEN
        IF NEW.subject_id IS NULL OR NEW.subject_id !~ '^[1-9][0-9]{0,9}$' THEN
            RAISE EXCEPTION 'A valid location subject is required';
        END IF;
        IF NEW.subject_type='SHOP' THEN
            IF NOT EXISTS(SELECT 1 FROM public.shops s JOIN public.sellers v ON v.id=s.seller_id
                          WHERE s.id=NEW.subject_id::bigint AND v.user_id=NEW.target_user_id)
            THEN RAISE EXCEPTION 'Location owner mismatch'; END IF;
        ELSIF NEW.subject_type='CUSTOMER_ADDRESS' THEN
            IF NOT EXISTS(SELECT 1 FROM public.customer_addresses a WHERE a.id=NEW.subject_id::bigint
                          AND a.customer_id=NEW.target_user_id)
            THEN RAISE EXCEPTION 'Location owner mismatch'; END IF;
        ELSE RAISE EXCEPTION 'Invalid location subject'; END IF;
    END IF;
    IF NEW.target_user_id IS NOT NULL AND NOT EXISTS(
        SELECT 1 FROM public.users WHERE id=NEW.target_user_id AND role IN ('CUSTOMER','SELLER','DRIVER')
    ) THEN RAISE EXCEPTION 'Admin/role mutation is forbidden'; END IF;
    RETURN NEW;
END $$;
COMMIT;
