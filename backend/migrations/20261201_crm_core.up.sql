BEGIN;

CREATE TABLE public.crm_customer_profiles (
    customer_id integer PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
    preferred_flowers jsonb NOT NULL DEFAULT '[]'::jsonb,
    preferred_colors jsonb NOT NULL DEFAULT '[]'::jsonb,
    budget_min_vnd numeric(12,2),
    budget_max_vnd numeric(12,2),
    special_occasions jsonb NOT NULL DEFAULT '[]'::jsonb,
    updated_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    CHECK (budget_min_vnd IS NULL OR budget_min_vnd >= 0),
    CHECK (budget_max_vnd IS NULL OR budget_max_vnd >= 0),
    CHECK (budget_min_vnd IS NULL OR budget_max_vnd IS NULL OR budget_max_vnd >= budget_min_vnd)
);

CREATE TABLE public.crm_marketing_consent_events (
    id serial PRIMARY KEY,
    customer_id integer NOT NULL REFERENCES public.users(id) ON DELETE CASCADE,
    channel varchar(10) NOT NULL CHECK (channel IN ('EMAIL','SMS','PUSH')),
    decision varchar(10) NOT NULL CHECK (decision IN ('GRANTED','REVOKED')),
    source varchar(40) NOT NULL,
    idempotency_key varchar(100) NOT NULL,
    created_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    CONSTRAINT uq_crm_consent_idempotency UNIQUE(customer_id, channel, idempotency_key)
);
CREATE INDEX ix_crm_consent_customer ON public.crm_marketing_consent_events(customer_id, channel, id DESC);

CREATE TABLE public.crm_policy_versions (
    id serial PRIMARY KEY,
    policy_type varchar(16) NOT NULL CHECK (policy_type IN ('RFM','LOYALTY','SUPPORT')),
    version integer NOT NULL CHECK (version > 0),
    status varchar(12) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','APPROVED','RETIRED')),
    policy_json jsonb NOT NULL,
    created_by integer NOT NULL REFERENCES public.users(id),
    approved_by integer REFERENCES public.users(id),
    created_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    approved_at timestamp,
    CONSTRAINT uq_crm_policy_version UNIQUE(policy_type, version),
    CHECK ((status = 'APPROVED') = (approved_by IS NOT NULL AND approved_at IS NOT NULL))
);
CREATE INDEX ix_crm_policy_active ON public.crm_policy_versions(policy_type, status, version DESC);

CREATE TABLE public.crm_loyalty_ledger (
    id serial PRIMARY KEY,
    customer_id integer NOT NULL REFERENCES public.users(id),
    entry_type varchar(12) NOT NULL CHECK (entry_type IN ('EARN','REDEEM','EXPIRE','REVERSAL','ADJUSTMENT')),
    points_delta integer NOT NULL CHECK (points_delta <> 0),
    points_balance_after integer NOT NULL CHECK (points_balance_after >= 0),
    source_ref varchar(120) NOT NULL UNIQUE,
    order_id integer REFERENCES public.orders(id),
    reverses_entry_id integer UNIQUE REFERENCES public.crm_loyalty_ledger(id),
    expires_at timestamp,
    created_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);
CREATE INDEX ix_crm_loyalty_customer ON public.crm_loyalty_ledger(customer_id, created_at DESC, id DESC);

CREATE TABLE public.crm_support_tickets (
    id serial PRIMARY KEY,
    customer_id integer NOT NULL REFERENCES public.users(id),
    order_id integer REFERENCES public.orders(id),
    parcel_id integer REFERENCES public.seller_orders(id),
    category varchar(40) NOT NULL,
    priority varchar(10) NOT NULL DEFAULT 'NORMAL' CHECK (priority IN ('LOW','NORMAL','HIGH','URGENT')),
    status varchar(20) NOT NULL DEFAULT 'OPEN' CHECK (status IN ('OPEN','IN_PROGRESS','WAITING_CUSTOMER','RESOLVED','CLOSED')),
    subject varchar(160) NOT NULL,
    description text NOT NULL,
    sla_due_at timestamp,
    first_response_at timestamp,
    resolved_at timestamp,
    created_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    updated_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    CHECK (order_id IS NOT NULL OR parcel_id IS NOT NULL OR category IN ('GENERAL','ACCOUNT','PRIVACY'))
);
CREATE INDEX ix_crm_ticket_customer ON public.crm_support_tickets(customer_id, created_at DESC);
CREATE INDEX ix_crm_ticket_queue ON public.crm_support_tickets(status, priority, created_at);
CREATE INDEX ix_crm_ticket_parcel ON public.crm_support_tickets(parcel_id);

CREATE TABLE public.crm_support_ticket_events (
    id serial PRIMARY KEY,
    ticket_id integer NOT NULL REFERENCES public.crm_support_tickets(id) ON DELETE CASCADE,
    actor_id integer NOT NULL REFERENCES public.users(id),
    event_type varchar(24) NOT NULL,
    status varchar(20) NOT NULL CHECK (status IN ('OPEN','IN_PROGRESS','WAITING_CUSTOMER','RESOLVED','CLOSED')),
    message text NOT NULL,
    evidence_ref varchar(255),
    created_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC')
);
CREATE INDEX ix_crm_ticket_events_history ON public.crm_support_ticket_events(ticket_id, created_at, id);

CREATE TABLE public.crm_campaigns (
    id serial PRIMARY KEY,
    name varchar(160) NOT NULL,
    scope varchar(12) NOT NULL CHECK (scope IN ('PLATFORM','SHOP')),
    shop_id integer REFERENCES public.shops(id),
    voucher_id integer REFERENCES public.vouchers(id),
    target_segment varchar(20) NOT NULL,
    budget_vnd numeric(14,2) NOT NULL CHECK (budget_vnd >= 0),
    funded_by varchar(16) NOT NULL CHECK (funded_by IN ('PLATFORM','SELLER','SHARED')),
    status varchar(12) NOT NULL DEFAULT 'DRAFT' CHECK (status IN ('DRAFT','APPROVED','PAUSED','CANCELLED')),
    created_by integer NOT NULL REFERENCES public.users(id),
    approved_by integer REFERENCES public.users(id),
    created_at timestamp NOT NULL DEFAULT (CURRENT_TIMESTAMP AT TIME ZONE 'UTC'),
    approved_at timestamp,
    CHECK ((status = 'APPROVED') = (approved_by IS NOT NULL AND approved_at IS NOT NULL)),
    CHECK ((scope = 'PLATFORM' AND shop_id IS NULL) OR (scope = 'SHOP' AND shop_id IS NOT NULL))
);

GRANT SELECT, INSERT, UPDATE, DELETE ON public.crm_customer_profiles TO flower_commercial_api;
GRANT SELECT, INSERT ON public.crm_marketing_consent_events TO flower_commercial_api;
GRANT SELECT, INSERT, UPDATE ON public.crm_policy_versions TO flower_commercial_api;
GRANT SELECT, INSERT ON public.crm_loyalty_ledger TO flower_commercial_api;
GRANT SELECT, INSERT, UPDATE ON public.crm_support_tickets TO flower_commercial_api;
GRANT SELECT, INSERT ON public.crm_support_ticket_events TO flower_commercial_api;
GRANT SELECT, INSERT, UPDATE ON public.crm_campaigns TO flower_commercial_api;
GRANT USAGE, SELECT ON SEQUENCE public.crm_marketing_consent_events_id_seq,
    public.crm_policy_versions_id_seq, public.crm_loyalty_ledger_id_seq,
    public.crm_support_tickets_id_seq, public.crm_support_ticket_events_id_seq,
    public.crm_campaigns_id_seq TO flower_commercial_api;
REVOKE UPDATE, DELETE ON public.crm_marketing_consent_events, public.crm_loyalty_ledger,
    public.crm_support_ticket_events FROM flower_commercial_api;

COMMIT;
