-- Roll back only a rehearsal or a completely unused release.
BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(414914059, 1);
LOCK TABLE wallet_transactions, seller_bank_accounts, seller_finance_events, seller_settlements,
    seller_withdrawals, delivery_appointments, shop_delivery_closures, variant_shipping_profiles,
    delivery_packing_snapshots IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT FROM seller_finance_events)
       OR EXISTS (SELECT FROM seller_bank_accounts)
       OR EXISTS (SELECT FROM seller_settlements)
       OR EXISTS (SELECT FROM seller_withdrawals)
       OR EXISTS (SELECT FROM delivery_appointments)
       OR EXISTS (SELECT FROM shop_delivery_closures)
       OR EXISTS (SELECT FROM variant_shipping_profiles)
       OR EXISTS (SELECT FROM delivery_packing_snapshots)
       OR EXISTS (SELECT FROM wallet_transactions WHERE left(tx_type, 7) = 'SELLER_') THEN
        RAISE EXCEPTION 'Seller finance/calendar rollback requires empty tables and ledger';
    END IF;
END;
$$;
DROP TRIGGER seller_wallet_entries_append_only ON wallet_transactions;
DROP TRIGGER seller_finance_events_append_only ON seller_finance_events;
DROP FUNCTION reject_seller_finance_ledger_mutation();
DROP TABLE seller_withdrawals, seller_settlements, seller_bank_accounts, seller_finance_events,
    delivery_appointments, shop_delivery_closures, variant_shipping_profiles, delivery_packing_snapshots;
COMMIT;
