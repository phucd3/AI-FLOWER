BEGIN;
SET LOCAL lock_timeout='5s';
SELECT pg_advisory_xact_lock(414914059,1722);
DO $$ BEGIN
    IF (SELECT count(*) FROM public.commercial_provenance)<>1
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode='TEST') THEN
        RAISE EXCEPTION 'Prepaid domestic shipping vouchers require a TEST database';
    END IF;
END $$;

CREATE FUNCTION public.local_shipping_voucher_method(snapshot jsonb) RETURNS text
LANGUAGE sql IMMUTABLE SET search_path=pg_catalog AS $$
    SELECT CASE WHEN snapshot->>'policy_version'='shipping-local-prepaid-v1' THEN 'PAYOS' ELSE 'COD' END;
$$;

-- Preserve the separate commercial COD custody record. Prepaid freight is platform custody.
CREATE TABLE public.local_shipping_payos_accounting (
    parcel_id integer PRIMARY KEY REFERENCES public.seller_settlements(seller_order_id),
    earning_id integer NOT NULL UNIQUE REFERENCES public.driver_earnings(id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);

CREATE FUNCTION public.require_local_shipping_payos_accounting() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE target integer;
BEGIN
    IF TG_TABLE_NAME='seller_settlements' THEN target := NEW.seller_order_id;
    ELSE target := NEW.parcel_id;
    END IF;
    IF TG_TABLE_NAME='seller_settlements' AND NOT EXISTS (
        SELECT FROM public.local_shipping_voucher_allocations a WHERE a.parcel_id=target
            AND public.local_shipping_voucher_method(a.snapshot)='PAYOS'
    ) THEN RETURN NEW; END IF;
    IF NOT EXISTS (
        SELECT FROM public.local_shipping_payos_accounting fact
        JOIN public.local_shipping_voucher_allocations a ON a.parcel_id=fact.parcel_id
        JOIN public.seller_settlements st ON st.seller_order_id=fact.parcel_id AND st.custody='PLATFORM'
        JOIN public.seller_orders parcel ON parcel.id=a.parcel_id AND parcel.order_id=a.order_id AND parcel.status='DELIVERED'
        JOIN public.sellers seller ON seller.id=parcel.seller_id
        LEFT JOIN public.wallet_transactions wt ON wt.id=st.ledger_id
        LEFT JOIN public.wallets wallet ON wallet.id=wt.wallet_id
        JOIN public.orders o ON o.id=parcel.order_id
        JOIN public.payments p ON p.order_id=o.id AND p.method='PAYOS' AND p.amount=o.total_amount
            AND p.status=o.payment_status AND p.status IN ('PAID','PARTIALLY_REFUNDED','REFUNDED') AND p.paid_at IS NOT NULL
        JOIN public.external_payment_attempts pa ON pa.order_id=o.id AND pa.provider='PAYOS' AND pa.status='PAID'
            AND pa.amount_vnd=p.amount AND pa.provider_link_id IS NOT NULL AND 'PAYOS-'||pa.reference=p.transaction_code
        JOIN public.external_payment_receipts r ON r.attempt_id=pa.id AND r.provider=pa.provider AND r.disposition='APPLIED'
            AND r.transaction_id=pa.provider_transaction_id AND r.amount_vnd=p.amount
        JOIN public.deliveries d ON d.seller_order_id=parcel.id AND d.status='DELIVERED'
        JOIN public.delivery_jobs j ON j.delivery_id=d.id AND j.status='DELIVERED' AND j.delivered_at IS NOT NULL
        JOIN public.driver_earnings e ON e.id=fact.earning_id AND e.delivery_job_id=j.id AND e.driver_id=j.driver_id
        LEFT JOIN public.driver_wallet_credits c ON c.earning_id=e.id
        WHERE fact.parcel_id=target AND public.local_shipping_voucher_method(a.snapshot)='PAYOS'
          AND st.goods=parcel.subtotal AND st.shipping_charge=d.delivery_fee
          AND st.commission=parcel.commission_amount AND st.credit=st.seller_net
          AND (st.credit=0 AND st.ledger_id IS NULL OR st.credit>0 AND wt.amount=st.credit
              AND wt.status='COMPLETED' AND wt.tx_type='SELLER_SETTLEMENT' AND wt.reference_id=parcel.id::text
              AND wallet.user_id=seller.user_id AND wallet.currency='VND')
          AND d.delivery_fee=(a.snapshot->>'customer_shipping_vnd')::numeric
          AND st.shipping_cost=e.driver_amount AND e.driver_amount=(a.snapshot->>'driver_entitlement_vnd')::numeric
          AND e.delivery_fee=(a.snapshot->>'original_shipping_vnd')::numeric
          AND e.platform_amount=e.delivery_fee-e.driver_amount
          AND (e.driver_amount=0 AND c.earning_id IS NULL OR c.amount=e.driver_amount AND c.driver_id=e.driver_id AND c.payment_method='PAYOS')
          AND NOT EXISTS (SELECT FROM public.delivery_events event WHERE event.delivery_job_id=j.id
                          AND left(event.event_type,4)='COD_')
          AND ((a.snapshot->>'seller_funded_vnd')::numeric=0 OR EXISTS (
              SELECT FROM public.local_shipping_funding_events f WHERE f.parcel_id=target AND f.kind='CAPTURE'
          ))
    ) THEN RAISE EXCEPTION 'Local PAYOS settlement requires verified prepaid freight and Driver credit'; END IF;
    RETURN NEW;
END $$;

CREATE CONSTRAINT TRIGGER local_shipping_payos_accounting_required AFTER INSERT ON public.seller_settlements
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.require_local_shipping_payos_accounting();
CREATE CONSTRAINT TRIGGER local_shipping_payos_accounting_check AFTER INSERT ON public.local_shipping_payos_accounting
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.require_local_shipping_payos_accounting();
CREATE TRIGGER local_shipping_payos_accounting_immutable BEFORE UPDATE OR DELETE OR TRUNCATE ON public.local_shipping_payos_accounting
FOR EACH STATEMENT EXECUTE FUNCTION public.protect_local_shipping_cod_accounting();
REVOKE ALL ON public.local_shipping_payos_accounting FROM PUBLIC;
GRANT SELECT, INSERT ON public.local_shipping_payos_accounting TO flower_commercial_api;
CREATE OR REPLACE FUNCTION public.post_local_shipping_funding_event() RETURNS trigger
LANGUAGE plpgsql SET search_path TO pg_catalog, public
AS $$
DECLARE
    seller_amount bigint;
    wallet_active boolean;
    parcel_status text;
    attached_order integer;
    payment_method text;
    held_amount bigint;
    reversed_amount bigint;
    prior_release boolean;
    prior_capture boolean;
    balance numeric;
    commission_refunded numeric;
    total_credit numeric;
    verified_credit numeric;
    movement_type text;
    movement_ref text;
BEGIN
    IF (SELECT data_mode FROM public.commercial_provenance) IS DISTINCT FROM 'TEST' OR
            NEW.ledger_id IS NOT NULL OR NEW.amount_vnd IS NULL OR NEW.amount_vnd < 0 THEN
        RAISE EXCEPTION 'LOCAL_FUNDING_INVALID_EVENT' USING ERRCODE = '23514';
    END IF;
    SELECT w.is_active AND u.status = 'ACTIVE' AND u.role = 'SELLER' AND sh.status = 'ACTIVE',
           p.status, p.order_id, (a.snapshot->>'seller_funded_vnd')::bigint, public.local_shipping_voucher_method(a.snapshot)
    INTO wallet_active, parcel_status, attached_order, seller_amount, payment_method
    FROM public.wallets w
    JOIN public.users u ON u.id = w.user_id
    JOIN public.sellers s ON s.user_id = w.user_id
    JOIN public.seller_orders p ON p.seller_id = s.id
    JOIN public.shops sh ON sh.id = p.shop_id AND sh.seller_id = s.id
    JOIN public.local_shipping_voucher_allocations a
      ON (a.parcel_id, a.order_id, a.shop_id) = (p.id, p.order_id, p.shop_id)
    JOIN public.commercial_order_origin origin ON origin.order_id = p.order_id AND origin.data_mode = 'TEST' AND origin.money_version = 1
    JOIN public.payments payment ON payment.order_id = p.order_id AND payment.method = public.local_shipping_voucher_method(a.snapshot)
    WHERE w.id = NEW.wallet_id AND p.id = NEW.parcel_id AND w.currency = 'VND' AND p.fulfillment_method = 'INTERNAL'
    FOR UPDATE OF w;
    IF NOT FOUND OR seller_amount IS NULL OR seller_amount <= 0 THEN
        RAISE EXCEPTION 'LOCAL_FUNDING_UNBOUND' USING ERRCODE = '23514';
    END IF;

    SELECT coalesce(sum(e.amount_vnd) FILTER (WHERE e.kind = 'HOLD'), 0),
           coalesce(sum(e.amount_vnd) FILTER (WHERE e.kind = 'REVERSAL'), 0),
           coalesce(bool_or(e.kind = 'RELEASE'), false), coalesce(bool_or(e.kind = 'CAPTURE'), false)
    INTO held_amount, reversed_amount, prior_release, prior_capture
    FROM public.local_shipping_funding_events e WHERE e.parcel_id = NEW.parcel_id;

    IF NEW.kind = 'HOLD' THEN
        IF held_amount <> 0 OR seller_amount <> NEW.amount_vnd OR NOT wallet_active OR
            parcel_status IN ('CANCELLED', 'FAILED', 'DELIVERED') OR
            EXISTS (SELECT FROM public.seller_settlements WHERE seller_order_id = NEW.parcel_id) THEN
            RAISE EXCEPTION 'LOCAL_FUNDING_HOLD_INVALID' USING ERRCODE = '23514';
        END IF;
    ELSIF held_amount <> seller_amount OR prior_release THEN
        RAISE EXCEPTION 'LOCAL_FUNDING_NOT_HELD' USING ERRCODE = '23514';
    ELSIF NEW.kind = 'CAPTURE' THEN
        IF prior_capture OR parcel_status <> 'DELIVERED' OR NEW.amount_vnd <> held_amount - reversed_amount OR
            NOT EXISTS (SELECT FROM public.seller_settlements s
                        WHERE s.seller_order_id = NEW.parcel_id AND s.custody = CASE WHEN payment_method='COD' THEN 'DIRECT' ELSE 'PLATFORM' END) THEN
            RAISE EXCEPTION 'LOCAL_FUNDING_CAPTURE_INVALID' USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.kind = 'RELEASE' THEN
        IF prior_capture OR parcel_status <> 'CANCELLED' OR NEW.amount_vnd <> held_amount - reversed_amount OR
            NOT EXISTS (SELECT FROM public.local_shipping_voucher_releases WHERE order_id = attached_order) OR
            EXISTS (SELECT FROM public.seller_settlements WHERE seller_order_id = NEW.parcel_id) THEN
            RAISE EXCEPTION 'LOCAL_FUNDING_RELEASE_INVALID' USING ERRCODE = '23514';
        END IF;
    ELSIF NEW.kind = 'REVERSAL' THEN
        IF NEW.amount_vnd <= 0 OR NEW.amount_vnd > held_amount - reversed_amount OR
            NOT EXISTS (
                SELECT FROM public.financial_cases c
                WHERE c.id = NEW.case_id AND c.parcel_id = NEW.parcel_id AND c.status = 'APPLIED'
                  AND c.kind = 'REFUND' AND c.reviewed_by = NEW.actor_id AND c.reviewed_at IS NOT NULL
                  AND (c.outcome::jsonb)->'local_shipping_seller_reversed_vnd' = to_jsonb(NEW.amount_vnd)
            ) THEN
            RAISE EXCEPTION 'LOCAL_FUNDING_REVERSAL_INVALID' USING ERRCODE = '23514';
        END IF;
    ELSE
        RAISE EXCEPTION 'LOCAL_FUNDING_INVALID_EVENT' USING ERRCODE = '23514';
    END IF;

    IF NEW.amount_vnd = 0 THEN
        RETURN NEW;
    END IF;

    SELECT coalesce(sum(CASE
              WHEN t.tx_type IN ('SELLER_SETTLEMENT', 'SELLER_WITHDRAWAL_RELEASE', 'SELLER_COMMISSION_REFUND',
                                'SELLER_LOCAL_SHIP_RELEASE', 'SELLER_LOCAL_SHIP_REVERSAL') THEN t.amount
              WHEN t.tx_type IN ('SELLER_WITHDRAWAL_HOLD', 'SELLER_REFUND_RECOVERY',
                                'SELLER_LOCAL_SHIP_HOLD') THEN -t.amount ELSE 0 END), 0),
           coalesce(sum(t.amount) FILTER (WHERE t.tx_type = 'SELLER_SETTLEMENT'), 0),
           coalesce(sum(t.amount) FILTER (WHERE t.tx_type = 'SELLER_SETTLEMENT' AND s.ledger_id IS NOT NULL
              AND owner.user_id = (SELECT user_id FROM public.wallets WHERE id = NEW.wallet_id)), 0),
           coalesce(sum(t.amount) FILTER (WHERE t.tx_type = 'SELLER_COMMISSION_REFUND'), 0)
    INTO balance, total_credit, verified_credit, commission_refunded
    FROM public.wallet_transactions t
    LEFT JOIN public.seller_settlements s ON s.ledger_id = t.id AND s.credit = t.amount
       AND s.seller_order_id::text = t.reference_id
    LEFT JOIN public.seller_orders p ON p.id = s.seller_order_id
    LEFT JOIN public.sellers owner ON owner.id = p.seller_id
    WHERE t.wallet_id = NEW.wallet_id AND t.status = 'COMPLETED';

    IF NEW.kind = 'HOLD' THEN
        IF total_credit <> verified_credit OR balance - commission_refunded < NEW.amount_vnd THEN
            RAISE EXCEPTION 'LOCAL_FUNDING_INSUFFICIENT' USING ERRCODE = '23514';
        END IF;
        balance := balance - NEW.amount_vnd;
    ELSIF NEW.kind IN ('RELEASE', 'REVERSAL') THEN
        balance := balance + NEW.amount_vnd;
    END IF;
    IF balance < 0 OR balance > 999999999999.99 THEN
        RAISE EXCEPTION 'LOCAL_FUNDING_BALANCE_INVALID' USING ERRCODE = '23514';
    END IF;

    movement_type := 'SELLER_LOCAL_SHIP_' || NEW.kind;
    movement_ref := coalesce(NEW.case_id, NEW.parcel_id::text);
    INSERT INTO public.wallet_transactions(wallet_id, tx_type, reference_id, amount, balance_after,
                                          status, idempotency_key)
    VALUES (NEW.wallet_id, movement_type, movement_ref, NEW.amount_vnd, balance, 'COMPLETED',
            movement_type || ':' || movement_ref)
    RETURNING id INTO NEW.ledger_id;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION public.verify_local_shipping_voucher_order_facts() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog,public AS $$
DECLARE seller_funding bigint := (NEW.snapshot->>'seller_funded_vnd')::bigint;
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.shipping_voucher_holds h
        JOIN public.orders o ON o.id=NEW.order_id AND o.customer_id=h.customer_id AND o.delivery_type<>'EXTERNAL'
        JOIN public.commercial_order_origin origin ON origin.order_id=o.id AND origin.data_mode='TEST'
            AND origin.source='TEST' AND origin.money_version=1
        JOIN public.seller_orders s ON s.id=NEW.parcel_id AND s.order_id=o.id AND s.shop_id=NEW.shop_id
            AND s.fulfillment_method='INTERNAL'
        JOIN public.shops shop ON shop.id=s.shop_id AND shop.seller_id=s.seller_id
        JOIN public.payments p ON p.order_id=o.id AND p.method=public.local_shipping_voucher_method(NEW.snapshot) AND p.amount=o.total_amount AND p.status='PENDING'
        JOIN public.deliveries d ON d.seller_order_id=s.id AND d.shop_id=s.shop_id AND d.delivery_type=o.delivery_type
        WHERE h.id=NEW.hold_id AND o.payment_status IN ('UNPAID','PENDING')
          AND o.subtotal=(NEW.snapshot->>'gross_goods_vnd')::numeric AND s.subtotal>0
          AND o.delivery_fee=d.delivery_fee AND d.delivery_fee=(NEW.snapshot->>'customer_shipping_vnd')::numeric
          AND d.delivery_date=(NEW.snapshot->>'service_date')::date AND o.requested_delivery_date=d.delivery_date
          AND o.total_amount=s.subtotal+d.delivery_fee AND o.total_amount>=1000
          AND o.total_amount=trunc(o.total_amount)
          AND s.subtotal=(SELECT sum(i.line_total) FROM public.order_items i
                          WHERE i.order_id=o.id AND i.shop_id=s.shop_id AND i.seller_id=s.seller_id)
          AND NOT EXISTS(SELECT FROM public.seller_orders other WHERE other.order_id=o.id AND other.id<>s.id)
          AND (seller_funding=0 OR EXISTS(
              SELECT FROM public.local_shipping_funding_events f WHERE f.parcel_id=s.id
                AND f.kind='HOLD' AND f.amount_vnd=seller_funding
          ))
    ) THEN RAISE EXCEPTION 'Local shipping voucher order and funding do not reconcile'; END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION public.guard_local_shop_voucher() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $$
BEGIN
    IF NOT EXISTS (
        SELECT FROM public.local_shop_vouchers c
        JOIN public.orders o ON o.id=c.order_id
        JOIN public.commercial_order_origin origin ON origin.order_id=o.id
        JOIN public.seller_orders p ON p.id=c.parcel_id AND p.order_id=o.id
        JOIN public.deliveries d ON d.seller_order_id=p.id
        JOIN public.local_shipping_voucher_allocations f ON f.parcel_id=p.id AND f.order_id=o.id
        JOIN public.payments payment ON payment.order_id=o.id
        JOIN public.vouchers shop ON shop.id=c.voucher_id AND shop.shop_id=p.shop_id
        JOIN public.vouchers platform ON platform.id=c.platform_voucher_id AND platform.code=o.voucher_code
        JOIN public.voucher_redemptions g ON g.order_id=o.id AND g.voucher_id=platform.id AND g.customer_id=o.customer_id
        WHERE c.order_id=NEW.order_id AND origin.data_mode='TEST' AND origin.source='TEST' AND origin.money_version=1
          AND o.delivery_type IN ('STANDARD','SCHEDULED','FAST','EXPRESS') AND p.fulfillment_method='INTERNAL'
          AND payment.method=public.local_shipping_voucher_method(f.snapshot) AND payment.amount=o.total_amount
          AND p.subtotal>0 AND p.subtotal=o.subtotal-o.discount_amount AND p.subtotal+d.delivery_fee=o.total_amount
          AND shop.scope='SHOP' AND platform.scope='PLATFORM' AND c.terms->>'code'=shop.code AND g.discount_amount>0
          AND NOT EXISTS (SELECT FROM public.seller_orders other WHERE other.order_id=o.id AND other.id<>p.id)
          AND NOT EXISTS (
              SELECT FROM public.local_shop_voucher_items detail JOIN public.order_items i ON i.id=detail.order_item_id
              WHERE detail.order_id=o.id AND (i.order_id<>o.id OR i.shop_id<>p.shop_id OR i.seller_id<>p.seller_id)
          )
          AND EXISTS (
              SELECT FROM public.order_items i
              LEFT JOIN public.local_shop_voucher_items detail ON detail.order_item_id=i.id
              LEFT JOIN public.commercial_voucher_item_funding cf ON cf.order_item_id=i.id
              WHERE i.order_id=o.id
              HAVING bool_and(coalesce(cf.voucher_id=platform.id AND cf.seller_vnd=0,true))
                 AND sum(i.line_total)=p.subtotal
                 AND sum(coalesce(detail.discount_vnd,0))=c.discount_vnd
                 AND sum(coalesce(cf.platform_vnd,0))=g.discount_amount
                 AND c.discount_vnd+g.discount_amount=o.discount_amount
          )
    ) THEN
        RAISE EXCEPTION 'Domestic Shop and platform voucher snapshots do not reconcile' USING ERRCODE='check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION public.local_shipping_voucher_can_release(target_order integer) RETURNS boolean
LANGUAGE sql VOLATILE SET search_path=pg_catalog,public AS $$
    SELECT EXISTS (
        SELECT FROM public.local_shipping_voucher_allocations a
        JOIN public.orders o ON o.id=a.order_id AND o.status='CANCELLED'
        JOIN public.seller_orders s ON s.id=a.parcel_id AND s.status='CANCELLED'
        JOIN public.payments p ON p.order_id=o.id AND p.method=public.local_shipping_voucher_method(a.snapshot) AND p.status=o.payment_status
        JOIN public.deliveries d ON d.seller_order_id=s.id
        WHERE a.order_id=target_order AND (
              p.method='COD' AND p.status IN ('CANCELLED','EXPIRED','FAILED')
              OR p.method='PAYOS' AND (
                p.status IN ('CANCELLED','EXPIRED','FAILED') AND NOT EXISTS (
                    SELECT FROM public.external_payment_attempts pa
                    WHERE pa.order_id=o.id AND (pa.status NOT IN ('CANCELLED','EXPIRED','FAILED') OR EXISTS (
                        SELECT FROM public.external_payment_receipts r WHERE r.attempt_id=pa.id))
                ) OR p.status='REFUNDED' AND EXISTS (
                    SELECT FROM public.financial_cases c WHERE c.parcel_id=s.id AND c.kind='REFUND'
                      AND c.status='APPLIED' AND c.movement_ref IS NOT NULL
                      AND c.details::jsonb->>'channel'='PAYOS' AND c.details::jsonb->>'cancel_unfulfilled'='true'
                      AND c.outcome::jsonb->>'proof_sha256' ~ '^[a-f0-9]{64}$'
                      AND (c.outcome::jsonb->>'amount')::numeric=p.amount
                )
              )
          )
          AND NOT EXISTS(SELECT FROM public.seller_settlements st WHERE st.seller_order_id=a.parcel_id)
          AND NOT EXISTS (
              SELECT FROM public.delivery_events e WHERE e.delivery_id=d.id AND (
                  e.to_status IN ('PICKED_UP','DRIVER_TO_CUSTOMER','ARRIVED_AT_CUSTOMER','RETURN_PENDING','DELIVERED')
                  OR (e.event_type='COD_COLLECTION_REPORTED' AND e.metadata->>'outcome'='COLLECTED')
                  OR (e.event_type IN ('COD_DRIVER_ADVANCE','COD_SELLER_ADVANCE_RECEIPT')
                      AND e.metadata->>'outcome'='COLLECTED'
                      AND NOT EXISTS (
                          SELECT FROM public.delivery_events returned
                          WHERE returned.delivery_job_id=e.delivery_job_id AND returned.id>e.id AND returned.event_type IN
                              ('COD_ADVANCE_RETURN_RECEIVED','COD_ADMIN_ADVANCE_REIMBURSED')
                      ))
              )
          )
    );
$$;

CREATE OR REPLACE FUNCTION public.require_local_shipping_cod_accounting() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF EXISTS (SELECT FROM public.local_shipping_voucher_allocations WHERE parcel_id=NEW.seller_order_id AND public.local_shipping_voucher_method(snapshot)='COD')
       AND NOT EXISTS (SELECT FROM public.local_shipping_cod_accounting WHERE parcel_id=NEW.seller_order_id) THEN
        RAISE EXCEPTION 'Local COD settlement requires freight accounting' USING ERRCODE='check_violation';
    END IF;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION public.protect_local_shipping_cod_sources() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_TABLE_NAME='seller_settlements' THEN
        IF EXISTS (SELECT FROM public.local_shipping_cod_accounting WHERE parcel_id=OLD.seller_order_id)
            OR EXISTS (SELECT FROM public.local_shipping_payos_accounting WHERE parcel_id=OLD.seller_order_id) THEN
            RAISE EXCEPTION 'Local COD settlement is immutable' USING ERRCODE='check_violation';
        END IF;
    ELSIF TG_TABLE_NAME='driver_earnings' THEN
        IF EXISTS (SELECT FROM public.local_shipping_cod_accounting WHERE earning_id=OLD.id)
            OR EXISTS (SELECT FROM public.local_shipping_payos_accounting WHERE earning_id=OLD.id) THEN
            IF TG_OP='UPDATE' AND OLD.status='PENDING' AND NEW.status='SETTLED'
               AND to_jsonb(OLD)-'status'=to_jsonb(NEW)-'status' THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'Settled local COD Driver income is immutable' USING ERRCODE='check_violation';
        END IF;
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    RETURN NEW;
END $$;
COMMIT;
