BEGIN;

DO $$
BEGIN
    IF (SELECT data_mode FROM public.commercial_provenance) IS DISTINCT FROM 'TEST' THEN
        RAISE EXCEPTION 'Local COD freight settlement requires Commercial TEST';
    END IF;
END $$;

CREATE TABLE public.local_shipping_cod_transfers (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    parcel_id integer NOT NULL REFERENCES public.local_shipping_voucher_allocations(parcel_id),
    job_id integer NOT NULL REFERENCES public.delivery_jobs(id),
    collection_id integer NOT NULL REFERENCES public.delivery_events(id),
    action text NOT NULL CHECK (action IN ('REPORTED','APPROVED','REJECTED','SUPPORT_PAID')),
    amount_vnd bigint NOT NULL CHECK (amount_vnd > 0),
    evidence_ref varchar(100) NOT NULL CHECK (evidence_ref ~ '^[a-z0-9][a-z0-9_.:-]{5,99}$'),
    report_id bigint UNIQUE REFERENCES public.local_shipping_cod_transfers(id),
    actor_id integer NOT NULL REFERENCES public.users(id),
    reason varchar(300),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((action IN ('APPROVED','REJECTED')) = (report_id IS NOT NULL)),
    CHECK ((action = 'REPORTED' AND reason IS NULL) OR
           (action <> 'REPORTED' AND coalesce(length(trim(reason)), 0) >= 3))
);
CREATE INDEX local_shipping_cod_transfers_job ON public.local_shipping_cod_transfers(job_id,id DESC);
CREATE UNIQUE INDEX local_shipping_cod_verified_transfer ON public.local_shipping_cod_transfers(parcel_id)
    WHERE action IN ('APPROVED','SUPPORT_PAID');
CREATE UNIQUE INDEX local_shipping_cod_transfer_evidence ON public.local_shipping_cod_transfers(evidence_ref)
    WHERE action IN ('APPROVED','SUPPORT_PAID');

CREATE TABLE public.local_shipping_cod_accounting (
    parcel_id integer PRIMARY KEY REFERENCES public.local_shipping_voucher_allocations(parcel_id),
    job_id integer NOT NULL UNIQUE REFERENCES public.delivery_jobs(id),
    earning_id integer NOT NULL UNIQUE REFERENCES public.driver_earnings(id),
    transfer_id bigint UNIQUE REFERENCES public.local_shipping_cod_transfers(id),
    buyer_cash_vnd bigint NOT NULL,
    advance_vnd bigint NOT NULL CHECK (advance_vnd > 0),
    driver_income_vnd bigint NOT NULL CHECK (driver_income_vnd >= 0),
    buyer_freight_vnd bigint NOT NULL CHECK (buyer_freight_vnd >= 0),
    original_freight_vnd bigint NOT NULL CHECK (original_freight_vnd > buyer_freight_vnd),
    remittance_vnd bigint NOT NULL CHECK (remittance_vnd >= 0),
    support_vnd bigint NOT NULL CHECK (support_vnd >= 0),
    advance_report_id integer NOT NULL UNIQUE REFERENCES public.delivery_events(id),
    seller_report_id integer NOT NULL UNIQUE REFERENCES public.delivery_events(id),
    collection_id integer NOT NULL UNIQUE REFERENCES public.delivery_events(id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK (buyer_cash_vnd=advance_vnd+buyer_freight_vnd),
    CHECK (driver_income_vnd<=original_freight_vnd),
    CHECK (remittance_vnd=greatest(buyer_freight_vnd-driver_income_vnd,0)),
    CHECK (support_vnd=greatest(driver_income_vnd-buyer_freight_vnd,0)),
    CHECK ((transfer_id IS NOT NULL)=(remittance_vnd+support_vnd>0))
);

CREATE FUNCTION public.local_shipping_verified_cod_event(
    job integer, delivery integer, parcel integer, kind text, expected_actor integer, expected_amount numeric
) RETURNS integer
LANGUAGE sql STABLE SET search_path = pg_catalog AS $$
    WITH last AS (
        SELECT e.id,e.actor_user_id,e.metadata FROM public.delivery_events e
        WHERE e.delivery_job_id=job AND e.event_type=kind
        AND e.id>coalesce((SELECT max(attempt.id) FROM public.delivery_events attempt
                 WHERE attempt.delivery_job_id=job AND attempt.event_type='DELIVERY_RETRY_STARTED'),0)
        ORDER BY e.id DESC LIMIT 1
    )
    SELECT last.id FROM last JOIN public.delivery_events e ON e.id=last.id
    WHERE e.delivery_id=delivery AND last.actor_user_id=expected_actor
      AND last.metadata->>'seller_order_id'=parcel::text
      AND last.metadata->>'outcome'='COLLECTED'
      AND (kind<>'COD_COLLECTION_REPORTED' OR last.metadata->>'kind'='DRIVER_COLLECTION')
      AND CASE WHEN last.metadata->>'amount' ~ '^[0-9]{1,10}([.][0-9]{1,2})?$'
               THEN (last.metadata->>'amount')::numeric=expected_amount ELSE false END
      AND (SELECT review.metadata::jsonb->'approved'
            FROM public.delivery_events review JOIN public.users reviewer ON reviewer.id=review.actor_user_id
            WHERE review.delivery_job_id=job AND review.delivery_id=delivery AND review.id>last.id
              AND reviewer.role='ADMIN' AND review.event_type='COD_COLLECTION_REVIEWED'
              AND review.metadata->>'report_event_id'=last.id::text
            ORDER BY review.id DESC LIMIT 1)='true'::jsonb
$$;

CREATE FUNCTION public.guard_local_shipping_cod_accounting() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
DECLARE
    facts record;
    original_report record;
    original_freight bigint;
    buyer_freight bigint;
    driver_income bigint;
    remittance bigint;
    support bigint;
    advance_report integer;
    seller_report integer;
    buyer_report integer;
BEGIN
    IF (SELECT data_mode FROM public.commercial_provenance) IS DISTINCT FROM 'TEST' THEN
        RAISE EXCEPTION 'Local COD freight settlement requires Commercial TEST' USING ERRCODE='check_violation';
    END IF;
    SELECT a.snapshot,o.id AS order_id,p.subtotal,d.id AS delivery_id,j.driver_id,
           driver.user_id AS driver_user_id,seller.user_id AS seller_user_id
    INTO facts
    FROM public.local_shipping_voucher_allocations a
    JOIN public.orders o ON o.id=a.order_id
    JOIN public.commercial_order_origin origin ON origin.order_id=o.id
    JOIN public.seller_orders p ON p.id=a.parcel_id AND p.order_id=o.id
    JOIN public.sellers seller ON seller.id=p.seller_id
    JOIN public.payments payment ON payment.order_id=o.id
    JOIN public.deliveries d ON d.seller_order_id=p.id
    JOIN public.delivery_jobs j ON j.delivery_id=d.id
    JOIN public.driver_profiles driver ON driver.id=j.driver_id
    WHERE a.parcel_id=NEW.parcel_id AND j.id=NEW.job_id
      AND origin.data_mode='TEST' AND origin.source='TEST' AND origin.money_version=1
      AND o.delivery_type<>'EXTERNAL' AND p.fulfillment_method='INTERNAL'
      AND p.subtotal>0 AND trunc(p.subtotal)=p.subtotal
      AND payment.method='COD' AND payment.status IN ('PAID','PARTIALLY_REFUNDED','REFUNDED')
      AND o.payment_status=payment.status AND payment.paid_at IS NOT NULL AND payment.transaction_code IS NOT NULL
      AND payment.amount=p.subtotal+d.delivery_fee AND payment.amount=o.total_amount
      AND d.delivery_fee=(a.snapshot->>'customer_shipping_vnd')::bigint
      AND p.status='DELIVERED' AND d.status='DELIVERED' AND j.status='DELIVERED' AND j.delivered_at IS NOT NULL
      AND NOT EXISTS (SELECT FROM public.delivery_events e WHERE e.delivery_job_id=j.id
                      AND e.event_type IN ('COD_ADVANCE_RETURN_RECEIVED','COD_ADMIN_ADVANCE_REIMBURSED'))
    FOR UPDATE OF o;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'Local COD freight requires a paid and delivered parcel' USING ERRCODE='check_violation';
    END IF;
    original_freight := (facts.snapshot->>'original_shipping_vnd')::bigint;
    buyer_freight := (facts.snapshot->>'customer_shipping_vnd')::bigint;
    driver_income := (facts.snapshot->>'driver_entitlement_vnd')::bigint;
    remittance := greatest(buyer_freight-driver_income,0);
    support := greatest(driver_income-buyer_freight,0);
    advance_report := public.local_shipping_verified_cod_event(NEW.job_id,facts.delivery_id,NEW.parcel_id,
        'COD_DRIVER_ADVANCE',facts.driver_user_id,facts.subtotal);
    seller_report := public.local_shipping_verified_cod_event(NEW.job_id,facts.delivery_id,NEW.parcel_id,
        'COD_SELLER_ADVANCE_RECEIPT',facts.seller_user_id,facts.subtotal);
    buyer_report := public.local_shipping_verified_cod_event(NEW.job_id,facts.delivery_id,NEW.parcel_id,
        'COD_COLLECTION_REPORTED',facts.driver_user_id,facts.subtotal+buyer_freight);
    IF advance_report IS NULL OR seller_report IS NULL OR buyer_report IS DISTINCT FROM NEW.collection_id THEN
        RAISE EXCEPTION 'Local COD requires current approved advance and customer collection' USING ERRCODE='check_violation';
    END IF;

    IF TG_TABLE_NAME='local_shipping_cod_transfers' THEN
        IF NOT EXISTS (SELECT FROM public.users u WHERE u.id=NEW.actor_id AND u.status='ACTIVE'
                AND ((NEW.action='REPORTED' AND u.role='DRIVER' AND u.id=facts.driver_user_id)
                     OR (NEW.action<>'REPORTED' AND u.role='ADMIN'))) THEN
            RAISE EXCEPTION 'Local COD transfer actor does not match role' USING ERRCODE='check_violation';
        END IF;
        IF NEW.amount_vnd IS DISTINCT FROM (CASE WHEN NEW.action='SUPPORT_PAID' THEN support ELSE remittance END) THEN
            RAISE EXCEPTION 'Local COD transfer amount does not match cash and entitlement' USING ERRCODE='check_violation';
        END IF;
        SELECT t.id,t.action,t.evidence_ref,t.collection_id INTO original_report
        FROM public.local_shipping_cod_transfers t WHERE t.parcel_id=NEW.parcel_id ORDER BY t.id DESC LIMIT 1;
        IF NEW.action='REPORTED' AND FOUND AND original_report.action<>'REJECTED' THEN
            RAISE EXCEPTION 'Local COD remittance already pending or verified' USING ERRCODE='check_violation';
        END IF;
        IF NEW.action IN ('APPROVED','REJECTED') AND (
            NOT FOUND OR original_report.action<>'REPORTED' OR original_report.id<>NEW.report_id
            OR original_report.evidence_ref<>NEW.evidence_ref OR original_report.collection_id<>NEW.collection_id
        ) THEN
            RAISE EXCEPTION 'Local COD decision requires its open remittance report' USING ERRCODE='check_violation';
        END IF;
    ELSE
        IF NEW.advance_report_id<>advance_report OR NEW.seller_report_id<>seller_report
           OR NEW.advance_vnd<>facts.subtotal OR NEW.original_freight_vnd<>original_freight
           OR NEW.buyer_freight_vnd<>buyer_freight OR NEW.driver_income_vnd<>driver_income
           OR NOT EXISTS (SELECT FROM public.seller_settlements s WHERE s.seller_order_id=NEW.parcel_id
                          AND s.custody='DIRECT' AND s.goods=facts.subtotal AND s.shipping_charge=buyer_freight
                          AND s.shipping_cost=driver_income)
           OR NOT EXISTS (SELECT FROM public.driver_earnings e WHERE e.id=NEW.earning_id AND e.delivery_job_id=NEW.job_id
                          AND e.driver_id=facts.driver_id AND e.delivery_fee=original_freight
                          AND e.driver_amount=driver_income AND e.platform_amount=original_freight-driver_income)
           OR (NEW.transfer_id IS NOT NULL AND NOT EXISTS (
                SELECT FROM public.local_shipping_cod_transfers t WHERE t.id=NEW.transfer_id
                AND t.job_id=NEW.job_id AND t.parcel_id=NEW.parcel_id AND t.collection_id=buyer_report
                AND ((t.action='APPROVED' AND remittance>0 AND t.amount_vnd=remittance)
                     OR (t.action='SUPPORT_PAID' AND support>0 AND t.amount_vnd=support))
           )) THEN
            RAISE EXCEPTION 'Local COD settlement does not reconcile source and freight transfers' USING ERRCODE='check_violation';
        END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER local_shipping_cod_transfer_check BEFORE INSERT ON public.local_shipping_cod_transfers
FOR EACH ROW EXECUTE FUNCTION public.guard_local_shipping_cod_accounting();
CREATE TRIGGER local_shipping_cod_accounting_check BEFORE INSERT ON public.local_shipping_cod_accounting
FOR EACH ROW EXECUTE FUNCTION public.guard_local_shipping_cod_accounting();

CREATE FUNCTION public.protect_local_shipping_cod_accounting() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    RAISE EXCEPTION 'Local COD freight evidence is immutable' USING ERRCODE='check_violation';
END $$;
CREATE TRIGGER local_shipping_cod_transfer_immutable BEFORE UPDATE OR DELETE ON public.local_shipping_cod_transfers
FOR EACH ROW EXECUTE FUNCTION public.protect_local_shipping_cod_accounting();
CREATE TRIGGER local_shipping_cod_accounting_immutable BEFORE UPDATE OR DELETE ON public.local_shipping_cod_accounting
FOR EACH ROW EXECUTE FUNCTION public.protect_local_shipping_cod_accounting();

CREATE FUNCTION public.protect_local_shipping_cod_sources() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF TG_TABLE_NAME='seller_settlements' THEN
        IF EXISTS (SELECT FROM public.local_shipping_cod_accounting WHERE parcel_id=OLD.seller_order_id) THEN
            RAISE EXCEPTION 'Local COD settlement is immutable' USING ERRCODE='check_violation';
        END IF;
    ELSIF TG_TABLE_NAME='driver_earnings' THEN
        IF EXISTS (SELECT FROM public.local_shipping_cod_accounting WHERE earning_id=OLD.id) THEN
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
CREATE TRIGGER local_shipping_cod_settlement_immutable BEFORE UPDATE OR DELETE ON public.seller_settlements
FOR EACH ROW EXECUTE FUNCTION public.protect_local_shipping_cod_sources();
CREATE TRIGGER local_shipping_cod_driver_income_immutable BEFORE UPDATE OR DELETE ON public.driver_earnings
FOR EACH ROW EXECUTE FUNCTION public.protect_local_shipping_cod_sources();

CREATE FUNCTION public.require_local_shipping_cod_accounting() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF EXISTS (SELECT FROM public.local_shipping_voucher_allocations WHERE parcel_id=NEW.seller_order_id)
       AND NOT EXISTS (SELECT FROM public.local_shipping_cod_accounting WHERE parcel_id=NEW.seller_order_id) THEN
        RAISE EXCEPTION 'Local COD settlement requires freight accounting' USING ERRCODE='check_violation';
    END IF;
    RETURN NEW;
END $$;
CREATE CONSTRAINT TRIGGER local_shipping_cod_accounting_required AFTER INSERT ON public.seller_settlements
DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.require_local_shipping_cod_accounting();

REVOKE ALL ON public.local_shipping_cod_transfers, public.local_shipping_cod_accounting FROM PUBLIC;
GRANT SELECT, INSERT ON public.local_shipping_cod_transfers, public.local_shipping_cod_accounting TO flower_commercial_api;
GRANT USAGE, SELECT ON SEQUENCE public.local_shipping_cod_transfers_id_seq TO flower_commercial_api;

COMMIT;
