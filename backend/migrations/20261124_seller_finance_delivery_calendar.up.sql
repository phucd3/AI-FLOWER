-- Candidate migration. Run only on a verified local/test database for this task.

BEGIN;

SET LOCAL lock_timeout = '5s';

SELECT pg_advisory_xact_lock(414914059, 1);

CREATE TABLE seller_finance_events (
	id SERIAL NOT NULL, 
	actor_id INTEGER NOT NULL, 
	subject_type VARCHAR(12) NOT NULL, 
	subject_id VARCHAR(32) NOT NULL, 
	action VARCHAR(20) NOT NULL, 
	reason_code VARCHAR(40), 
	evidence_ref VARCHAR(100), 
	created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_seller_finance_action UNIQUE (subject_type, subject_id, action), 
	FOREIGN KEY(actor_id) REFERENCES users (id)
);

CREATE INDEX ix_seller_finance_events_subject_id ON seller_finance_events (subject_id);

CREATE INDEX ix_seller_finance_events_subject_type ON seller_finance_events (subject_type);

CREATE TABLE seller_bank_accounts (
	id SERIAL NOT NULL, 
	seller_id INTEGER NOT NULL, 
	bank_code VARCHAR(20) NOT NULL, 
	last_four VARCHAR(4) NOT NULL, 
	encrypted_details BYTEA NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL, 
	verified_at TIMESTAMP WITHOUT TIME ZONE, 
	verified_by INTEGER, 
	PRIMARY KEY (id), 
	FOREIGN KEY(seller_id) REFERENCES sellers (id), 
	FOREIGN KEY(verified_by) REFERENCES users (id)
);

CREATE INDEX ix_seller_bank_accounts_seller_id ON seller_bank_accounts (seller_id);

CREATE TABLE seller_withdrawals (
	id VARCHAR(32) NOT NULL, 
	wallet_id INTEGER NOT NULL, 
	bank_account_id INTEGER NOT NULL, 
	amount NUMERIC(14, 2) NOT NULL, 
	request_key VARCHAR(80) NOT NULL, 
	status VARCHAR(12) NOT NULL, 
	processing_by INTEGER, 
	payout_reference VARCHAR(100), 
	created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (id), 
	CONSTRAINT uq_seller_withdrawal_request UNIQUE (wallet_id, request_key), 
	CONSTRAINT ck_seller_withdrawal_positive CHECK (amount > 0), 
	CONSTRAINT ck_seller_withdrawal_status CHECK (status IN ('PENDING','APPROVED','PROCESSING','PAID','REJECTED','FAILED')), 
	FOREIGN KEY(wallet_id) REFERENCES wallets (id), 
	FOREIGN KEY(bank_account_id) REFERENCES seller_bank_accounts (id), 
	FOREIGN KEY(processing_by) REFERENCES users (id), 
	UNIQUE (payout_reference)
);

CREATE INDEX ix_seller_withdrawals_status ON seller_withdrawals (status);

CREATE INDEX ix_seller_withdrawals_wallet_id ON seller_withdrawals (wallet_id);

CREATE TABLE shop_delivery_closures (
	shop_id INTEGER NOT NULL, 
	date DATE NOT NULL, 
	PRIMARY KEY (shop_id, date), 
	FOREIGN KEY(shop_id) REFERENCES shops (id) ON DELETE CASCADE
);

CREATE TABLE seller_settlements (
	seller_order_id INTEGER NOT NULL, 
	goods NUMERIC(14, 2) NOT NULL, 
	commission NUMERIC(14, 2) NOT NULL, 
	shipping_charge NUMERIC(14, 2) NOT NULL, 
	shipping_cost NUMERIC(14, 2) NOT NULL, 
	seller_net NUMERIC(14, 2) NOT NULL, 
	credit NUMERIC(14, 2) NOT NULL, 
	custody VARCHAR(12) NOT NULL, 
	evidence_ref VARCHAR(100) NOT NULL, 
	ledger_id INTEGER, 
	reviewed_by INTEGER NOT NULL, 
	created_at TIMESTAMP WITHOUT TIME ZONE DEFAULT now() NOT NULL, 
	PRIMARY KEY (seller_order_id), 
	FOREIGN KEY(seller_order_id) REFERENCES seller_orders (id), 
	UNIQUE (evidence_ref), 
	UNIQUE (ledger_id), 
	FOREIGN KEY(ledger_id) REFERENCES wallet_transactions (id), 
	FOREIGN KEY(reviewed_by) REFERENCES users (id)
);

CREATE TABLE delivery_appointments (
	delivery_id INTEGER NOT NULL, 
	starts_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	ends_at TIMESTAMP WITH TIME ZONE NOT NULL, 
	PRIMARY KEY (delivery_id), 
	CONSTRAINT ck_delivery_appointment_window CHECK (ends_at > starts_at), 
	FOREIGN KEY(delivery_id) REFERENCES deliveries (id) ON DELETE CASCADE
);

CREATE TABLE variant_shipping_profiles (
    variant_id INTEGER PRIMARY KEY REFERENCES product_variants(id) ON DELETE CASCADE,
    mass_g INTEGER NOT NULL,
    length_mm INTEGER NOT NULL,
    width_mm INTEGER NOT NULL,
    height_mm INTEGER NOT NULL,
    CONSTRAINT ck_variant_shipping_positive CHECK (mass_g > 0 AND length_mm > 0 AND width_mm > 0 AND height_mm > 0)
);

CREATE TABLE delivery_packing_snapshots (
    delivery_id INTEGER PRIMARY KEY REFERENCES deliveries(id) ON DELETE CASCADE,
    details JSON NOT NULL
);

CREATE FUNCTION reject_seller_finance_ledger_mutation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_TABLE_NAME = 'wallet_transactions' THEN
        IF left(OLD.tx_type, 7) <> 'SELLER_' THEN
            IF TG_OP = 'DELETE' THEN
                RETURN OLD;
            END IF;
            IF left(NEW.tx_type, 7) <> 'SELLER_' THEN
                RETURN NEW;
            END IF;
        END IF;
    END IF;
    RAISE EXCEPTION 'Seller finance ledger and audit entries are append-only';
END;
$$;
CREATE TRIGGER seller_wallet_entries_append_only
BEFORE UPDATE OR DELETE ON wallet_transactions FOR EACH ROW
EXECUTE FUNCTION reject_seller_finance_ledger_mutation();
CREATE TRIGGER seller_finance_events_append_only
BEFORE UPDATE OR DELETE ON seller_finance_events FOR EACH ROW
EXECUTE FUNCTION reject_seller_finance_ledger_mutation();
COMMIT;
