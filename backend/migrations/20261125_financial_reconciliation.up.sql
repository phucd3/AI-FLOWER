-- Candidate migration after 20261124_seller_finance_delivery_calendar. Local/test only.

BEGIN;

SET LOCAL lock_timeout = '5s';

SELECT pg_advisory_xact_lock(414914059, 1);

CREATE TABLE financial_cases (
    id VARCHAR(32) NOT NULL,
    parcel_id INTEGER NOT NULL,
    kind VARCHAR(20) NOT NULL,
    status VARCHAR(12) NOT NULL,
    request_key VARCHAR(80) NOT NULL,
    submitted_by INTEGER NOT NULL,
    reason_code VARCHAR(40) NOT NULL,
    evidence_ref VARCHAR(100) NOT NULL,
    details JSON NOT NULL,
    movement_ref VARCHAR(100),
    outcome JSON,
    created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL,
    reviewed_at TIMESTAMP WITHOUT TIME ZONE,
    reviewed_by INTEGER,
    PRIMARY KEY (id),
    CONSTRAINT ck_financial_case_kind CHECK (kind IN ('SHIPPING','REFUND','REFUND_DEBT','COMMISSION_DEBT')),
    CONSTRAINT ck_financial_case_status CHECK (status IN ('PENDING','APPLIED','REJECTED')),
    CONSTRAINT uq_financial_case_request UNIQUE (kind, parcel_id, request_key),
    FOREIGN KEY(parcel_id) REFERENCES seller_orders (id),
    FOREIGN KEY(submitted_by) REFERENCES users (id),
    UNIQUE (movement_ref),
    FOREIGN KEY(reviewed_by) REFERENCES users (id)
);

CREATE INDEX ix_financial_cases_kind ON financial_cases (kind);

CREATE INDEX ix_financial_cases_parcel_id ON financial_cases (parcel_id);

CREATE INDEX ix_financial_cases_status ON financial_cases (status);

CREATE TABLE seller_obligation_entries (
    id SERIAL NOT NULL,
    parcel_id INTEGER NOT NULL,
    kind VARCHAR(12) NOT NULL,
    amount NUMERIC(14, 2) NOT NULL,
    source_ref VARCHAR(80) NOT NULL,
    actor_id INTEGER NOT NULL,
    created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL,
    PRIMARY KEY (id),
    CONSTRAINT ck_seller_obligation_entry CHECK (kind IN ('REFUND','COMMISSION') AND amount <> 0),
    CONSTRAINT uq_seller_obligation_source UNIQUE (source_ref, kind),
    FOREIGN KEY(parcel_id) REFERENCES seller_orders (id),
    FOREIGN KEY(actor_id) REFERENCES users (id)
);

CREATE INDEX ix_seller_obligation_entries_parcel_id ON seller_obligation_entries (parcel_id);

CREATE TRIGGER seller_obligations_append_only
BEFORE UPDATE OR DELETE ON seller_obligation_entries FOR EACH ROW
EXECUTE FUNCTION reject_seller_finance_ledger_mutation();

CREATE FUNCTION protect_financial_case_history() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'Financial case history is append-only';
    END IF;
    IF OLD.status <> 'PENDING' OR NEW.status NOT IN ('APPLIED', 'REJECTED')
       OR NEW.reviewed_by IS NULL OR NEW.reviewed_by = OLD.submitted_by
       OR NEW.reviewed_at IS NULL OR NEW.outcome IS NULL
       OR ROW(OLD.id, OLD.parcel_id, OLD.kind, OLD.request_key, OLD.submitted_by,
              OLD.reason_code, OLD.evidence_ref, OLD.details::jsonb, OLD.created_at)
          IS DISTINCT FROM
          ROW(NEW.id, NEW.parcel_id, NEW.kind, NEW.request_key, NEW.submitted_by,
              NEW.reason_code, NEW.evidence_ref, NEW.details::jsonb, NEW.created_at) THEN
        RAISE EXCEPTION 'Financial case history is append-only except for independent resolution';
    END IF;
    RETURN NEW;
END;
$$;
CREATE TRIGGER financial_case_history_guard
BEFORE UPDATE OR DELETE ON financial_cases FOR EACH ROW
EXECUTE FUNCTION protect_financial_case_history();
COMMIT;
