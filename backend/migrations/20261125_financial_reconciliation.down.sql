BEGIN;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(414914059, 1);
LOCK TABLE financial_cases, seller_obligation_entries IN ACCESS EXCLUSIVE MODE;
DO $$
BEGIN
    IF EXISTS (SELECT FROM financial_cases)
       OR EXISTS (SELECT FROM seller_obligation_entries)
       OR EXISTS (SELECT FROM wallet_transactions WHERE tx_type = 'SELLER_REFUND_RECOVERY') THEN
        RAISE EXCEPTION 'Financial reconciliation rollback requires unused tables and ledger';
    END IF;
END;
$$;
DROP TABLE financial_cases, seller_obligation_entries;
DROP FUNCTION protect_financial_case_history();
COMMIT;
