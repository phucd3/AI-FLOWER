-- W02 TEST only. The caller owns one transaction.
DO $guard$
BEGIN
    IF current_database() !~ '^flower_w02_[a-z0-9_]+$'
       OR NOT EXISTS (SELECT FROM public.commercial_provenance WHERE data_mode = 'TEST') THEN
        RAISE EXCEPTION 'W02 requires a disposable TEST database';
    END IF;
END
$guard$;

CREATE TABLE public.payment_policy_rules (
    id uuid PRIMARY KEY,
    source text NOT NULL CHECK (source IN ('LEGAL', 'PROVIDER', 'ACCOUNT', 'RISK')),
    operation text NOT NULL CHECK (operation IN ('FUNDING', 'WALLET_SPEND', 'REFUND', 'WITHDRAWAL')),
    role text NOT NULL CHECK (role IN ('CUSTOMER', 'SELLER', 'DRIVER')),
    verification text NOT NULL CHECK (verification = 'VERIFIED'),
    provider text NOT NULL CHECK (provider IN ('MOCK', 'INTERNAL')),
    currency text NOT NULL CHECK (currency = 'VND'),
    subject_id integer REFERENCES public.users(id),
    effective_at timestamptz NOT NULL,
    expires_at timestamptz NOT NULL CHECK (expires_at > effective_at),
    min_vnd integer NOT NULL CHECK (min_vnd > 0),
    max_vnd integer NOT NULL CHECK (max_vnd >= min_vnd),
    daily_vnd bigint NOT NULL CHECK (daily_vnd > 0),
    monthly_vnd bigint NOT NULL CHECK (monthly_vnd > 0),
    balance_vnd bigint NOT NULL CHECK (balance_vnd > 0),
    pending_vnd bigint NOT NULL CHECK (pending_vnd > 0),
    liability_vnd bigint NOT NULL CHECK (liability_vnd > 0),
    maker_id integer NOT NULL REFERENCES public.users(id),
    checker_id integer NOT NULL REFERENCES public.users(id),
    approval_reference text NOT NULL CHECK (length(btrim(approval_reference)) BETWEEN 1 AND 120),
    published_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP CHECK (published_at <= effective_at),
    CHECK (maker_id <> checker_id),
    CHECK (subject_id IS NULL OR source IN ('ACCOUNT', 'RISK')),
    UNIQUE NULLS NOT DISTINCT (source, operation, role, verification, provider, currency, subject_id, effective_at)
);

CREATE FUNCTION public.check_payment_policy_publication() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog, public AS $policy$
BEGIN
    IF TG_OP <> 'INSERT' THEN
        RAISE EXCEPTION 'Published payment policy is immutable';
    END IF;
    IF (SELECT count(*) FROM public.users WHERE id IN (NEW.maker_id, NEW.checker_id)
        AND role = 'ADMIN' AND status = 'ACTIVE') <> 2 THEN
        RAISE EXCEPTION 'Policy requires two distinct active administrators';
    END IF;
    RETURN NEW;
END
$policy$;
REVOKE ALL ON FUNCTION public.check_payment_policy_publication() FROM PUBLIC;
CREATE TRIGGER check_payment_policy_publication BEFORE INSERT OR UPDATE OR DELETE
ON public.payment_policy_rules FOR EACH ROW EXECUTE FUNCTION public.check_payment_policy_publication();

ALTER TABLE public.customer_wallet_fundings
    DROP CONSTRAINT customer_wallet_fundings_amount_vnd_check,
    ADD CONSTRAINT ck_wallet_funding_positive CHECK (amount_vnd > 0),
    ADD COLUMN policy_rule_ids uuid[] CHECK (cardinality(policy_rule_ids) >= 4),
    ADD COLUMN policy_owner_role text CHECK (policy_owner_role IN ('CUSTOMER', 'SELLER')),
    ADD CONSTRAINT ck_wallet_funding_policy_owner CHECK ((policy_rule_ids IS NULL) = (policy_owner_role IS NULL)),
    ADD COLUMN policy_applied_at timestamptz;
CREATE INDEX ix_wallet_funding_policy_time ON public.customer_wallet_fundings
    (customer_id, policy_applied_at) WHERE status = 'PAID';

CREATE TABLE public.payment_funding_reviews (
    provider text NOT NULL,
    transaction_id varchar(128) NOT NULL,
    reason text NOT NULL,
    rule_ids uuid[],
    recorded_at timestamptz NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (provider, transaction_id),
    FOREIGN KEY (provider, transaction_id) REFERENCES public.external_payment_receipts(provider, transaction_id)
);

CREATE TABLE public.payment_policy_activity (
    operation text NOT NULL CHECK (operation IN ('WALLET_SPEND', 'REFUND', 'WITHDRAWAL')),
    reference text NOT NULL,
    subject_id integer NOT NULL REFERENCES public.users(id),
    amount_vnd bigint NOT NULL CHECK (amount_vnd > 0),
    rule_ids uuid[] NOT NULL CHECK (cardinality(rule_ids) >= 4),
    posted_at timestamptz NOT NULL,
    PRIMARY KEY (operation, reference)
);
CREATE INDEX ix_payment_policy_subject_time ON public.payment_policy_activity(subject_id, operation, posted_at);

REVOKE ALL ON public.payment_policy_rules, public.payment_funding_reviews, public.payment_policy_activity
    FROM PUBLIC, flower_commercial_api;
GRANT SELECT ON public.payment_policy_rules TO flower_commercial_api;
GRANT SELECT, INSERT ON public.payment_funding_reviews, public.payment_policy_activity TO flower_commercial_api;
GRANT UPDATE (policy_applied_at) ON public.customer_wallet_fundings TO flower_commercial_api;
