BEGIN;

DO $$
BEGIN
    IF (SELECT data_mode FROM public.commercial_provenance) IS DISTINCT FROM 'TEST' THEN
        RAISE EXCEPTION 'Local shipping Seller funding requires Commercial TEST';
    END IF;
END $$;

CREATE TABLE public.local_shipping_funding_events (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    parcel_id integer NOT NULL REFERENCES public.seller_orders(id),
    wallet_id integer NOT NULL REFERENCES public.wallets(id),
    kind text NOT NULL CHECK (kind IN ('HOLD', 'RELEASE', 'CAPTURE', 'REVERSAL')),
    amount_vnd bigint NOT NULL CHECK (amount_vnd >= 0 AND amount_vnd <= 999999999999),
    ledger_id integer UNIQUE REFERENCES public.wallet_transactions(id),
    case_id varchar(32) UNIQUE REFERENCES public.financial_cases(id),
    actor_id integer REFERENCES public.users(id),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    CHECK ((kind = 'REVERSAL') = (case_id IS NOT NULL AND actor_id IS NOT NULL)),
    CHECK (kind = 'REVERSAL' OR (case_id IS NULL AND actor_id IS NULL)),
    CHECK (amount_vnd > 0 OR kind IN ('RELEASE', 'CAPTURE')),
    CHECK ((amount_vnd > 0) = (ledger_id IS NOT NULL))
);
CREATE UNIQUE INDEX local_shipping_funding_hold_once ON public.local_shipping_funding_events(parcel_id)
    WHERE kind = 'HOLD';
CREATE UNIQUE INDEX local_shipping_funding_terminal_once ON public.local_shipping_funding_events(parcel_id)
    WHERE kind IN ('RELEASE', 'CAPTURE');
CREATE INDEX local_shipping_funding_events_parcel ON public.local_shipping_funding_events(parcel_id, id);
CREATE INDEX local_shipping_funding_events_wallet ON public.local_shipping_funding_events(wallet_id, id);

CREATE FUNCTION public.reject_local_shipping_funding_write() RETURNS trigger
LANGUAGE plpgsql
AS $$ BEGIN
    RAISE EXCEPTION 'Local shipping Seller funding evidence is append-only';
END $$;

CREATE TRIGGER local_shipping_funding_events_append_only
BEFORE UPDATE OR DELETE OR TRUNCATE ON public.local_shipping_funding_events
FOR EACH STATEMENT EXECUTE FUNCTION public.reject_local_shipping_funding_write();

CREATE FUNCTION public.post_local_shipping_funding_event() RETURNS trigger
LANGUAGE plpgsql SET search_path TO pg_catalog, public
AS $$
DECLARE
    seller_amount bigint;
    wallet_active boolean;
    parcel_status text;
    attached_order integer;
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
           p.status, p.order_id, (a.snapshot->>'seller_funded_vnd')::bigint
    INTO wallet_active, parcel_status, attached_order, seller_amount
    FROM public.wallets w
    JOIN public.users u ON u.id = w.user_id
    JOIN public.sellers s ON s.user_id = w.user_id
    JOIN public.seller_orders p ON p.seller_id = s.id
    JOIN public.shops sh ON sh.id = p.shop_id AND sh.seller_id = s.id
    JOIN public.local_shipping_voucher_allocations a
      ON (a.parcel_id, a.order_id, a.shop_id) = (p.id, p.order_id, p.shop_id)
    JOIN public.commercial_order_origin origin ON origin.order_id = p.order_id AND origin.data_mode = 'TEST' AND origin.money_version = 1
    JOIN public.payments payment ON payment.order_id = p.order_id AND payment.method = 'COD'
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
                        WHERE s.seller_order_id = NEW.parcel_id AND s.custody = 'DIRECT') THEN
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

CREATE TRIGGER local_shipping_funding_emit_ledger
BEFORE INSERT ON public.local_shipping_funding_events
FOR EACH ROW EXECUTE FUNCTION public.post_local_shipping_funding_event();

CREATE FUNCTION public.require_local_shipping_funding_event() RETURNS trigger
LANGUAGE plpgsql SET search_path TO pg_catalog, public
AS $$ BEGIN
    IF NOT EXISTS (SELECT FROM public.local_shipping_funding_events e WHERE e.ledger_id = NEW.id) THEN
        RAISE EXCEPTION 'Local shipping Seller movement requires matching funding evidence';
    END IF;
    RETURN NULL;
END $$;

CREATE CONSTRAINT TRIGGER local_shipping_funding_match_wallet_entry
AFTER INSERT ON public.wallet_transactions DEFERRABLE INITIALLY DEFERRED
FOR EACH ROW WHEN (left(NEW.tx_type, 18) = 'SELLER_LOCAL_SHIP_')
EXECUTE FUNCTION public.require_local_shipping_funding_event();

GRANT SELECT, INSERT ON public.local_shipping_funding_events TO flower_commercial_api;

COMMIT;
