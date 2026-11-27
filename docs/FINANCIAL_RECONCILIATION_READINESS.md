# Financial Reconciliation Readiness

**Status (2026-11-23):** Local financial E2E checks pass. Demo may be reviewed locally. Staging and production remain **BLOCKED**. No Railway connection, live migration, real-money movement, or release-gate change occurred.

## Scope and implementation

Audited settlement and seller-wallet movements, shipping quote versus carrier cost, Wallet/COD refunds, direct COD collections, commission receivables, withdrawal holds/review/failure, payment state, ledger history, and Admin financial access. Existing checkout, signed delivery quote, COD report, wallet payment, settlement, payout, and payOS mock were reused.

- Added financial cases and append-only seller obligation entries, guarded by the default-off `FINANCIAL_RECONCILIATION_ENABLED` flag and a configured Admin ID allowlist. See [financial reconciliation service](../backend/app/services/financial_reconciliation.py), [seller finance API](../backend/app/api/seller_finance.py), and migrations `20261124_seller_finance_delivery_calendar` and `20261125_financial_reconciliation`.
- Added two-person, idempotent Admin review for shipping differences, post-delivery refunds, refund debt, and commission debt. Cases record the submitter, independent reviewer, reason, evidence, time, and optional unique movement reference.
- Shipping cases store quote, actual cost, and difference. Approval is record-only: it does not charge Customer or Seller. A differing cost must be approved before settlement.
- COD settled as `DIRECT` adds no Seller wallet credit and records platform commission separately as an obligation.
- Refund intake serializes with settlement and withdrawal wallet locks; it validates delivery/payment evidence and receipt caps. Wallet refunds create one buyer ledger entry. Recoveries use separate Seller ledger movements. Unrecovered amounts remain separate debt and do not make available balance negative.
- Added Admin queues for exceptions and obligations, plus Seller ledger integrity checks. PostgreSQL startup bootstrap now excludes release-migration-owned finance/calendar tables so those schemas require explicit migration and readiness checks fail when an enabled feature lacks its schema.

## Enforced invariants

- Order confirmation remains separate from payment status. COD becomes paid only after the existing approved collection reconciliation.
- Repeated idempotency key and same case payload returns one case; changed payload conflicts. A submitter cannot approve their case. Retried identical decisions do not add a duplicate refund or obligation.
- Pending and applied refunds cannot exceed verified receipts, parcel goods, or parcel freight. The original collection transaction cannot be used as refund evidence.
- Wallet refunds are unique. Seller available balances remain non-negative. Settlement, withdrawal, and recovery movements are checked against source records; ledger/case history has mutation guards.
- Shipping approval records a discrepancy only; it does not change the signed customer quote or automatically debit a Seller.

## Verification

- Full backend regression: **651 passed, 8 skipped, 12 subtests**. All 8 payOS PostgreSQL-gated cases were exercised in the separate disposable payOS suite.
- Disposable PostgreSQL **16.15 / pgvector 0.8.7**: **25 integration tests passed**. This applied both candidate finance migrations and covered competing refund caps, settlement/refund concurrency, transaction rollback after a flushed ledger row, refund/withdrawal exposure, COD commission debt, post-payout refund recovery, shipping discrepancy handling, migration rehearsal, and restricted Admin access.
- payOS PostgreSQL mock suite: **23 passed**, including duplicate webhook racing with Seller settlement.
- MoMo sandbox adapter: **18 passed** against an in-process loopback mock. Refund request signing and bound query behavior are tested; timeout remains `UNKNOWN` and the adapter does not retry a mutation. No live MoMo credentials/provider were used.
- PostgreSQL restore drill: **passed**; 202 constraints matched after restore and the 20261124 upgrade path was rehearsed.
- Frontend production build: **passed**. Full discovered frontend suite: **73 passed**.
- Seller/Admin Playwright finance smoke: **passed** on the disposable SQLite demo runner for bank beneficiary, settlement, withdrawal hold and independent payout review.
- PostgreSQL-backed Admin reconciliation Playwright E2E: **passed** against a separate disposable database with synthetic case, COD and post-payout refund obligations, and two Admin reviewers. It verified shop/kind/status filters, audit history, maker self-approval rejection, independent reviewer approval, identical decision retry without duplicate audit event, applied status refresh, and Customer access denied (403).
- Python bytecode compilation and `git diff --check`: **passed**.
- E2E fixtures use synthetic records only. No live provider, Railway, staging, or real-money behavior was verified.

### Coverage limits

The new PostgreSQL race tests cover refund intake versus settlement, duplicate refund caps, a duplicate payOS webhook versus settlement, rollback after a flushed settlement ledger entry, and refund intake versus withdrawal hold. They do not cover deadlock/statement timeout recovery, process termination at every transition, a payout provider callback at each withdrawal state, or every provider payout result ambiguity. The Admin reconciliation browser fixture proves role separation and case workflows, not live payout/refund-provider behavior. Provider-side PAYOS refunds and out-of-order refund webhooks remain unimplemented/unverified.

## Policy/provider approvals still needed

1. Finance must approve Seller/customer refund allocation (`seller_share`) by reason, funding source, commission treatment, and timing. Do not enable the feature for real transactions before written approval.
2. Define COD direct collection commission remittance timing, aging, disputes, and carrier-cost treatment.
3. Define handling for refunds opened while a bank payout is already `PROCESSING`. The application records evidence and debt but cannot recall an external transfer.
4. Approve evidence retention, Admin allowlist, reviewer separation, and audit retention.
5. PAYOS refund APIs and provider receipts were not implemented or verified here. External refunds require separately verified movement evidence and an independent reviewer.

See [Finance Policy Approval Matrix](FINANCE_POLICY_APPROVAL_MATRIX.md) and [Financial Concurrency E2E Report](FINANCIAL_CONCURRENCY_E2E_REPORT.md) for the expanded controls and remaining browser/provider gaps.

## Remaining risks and release decision

- Migrations ran only in disposable PostgreSQL; none ran on staging. No fresh staging backup/restore checkpoint was verified.
- Historical refunds without verifiable parcel allocation fail closed and need manual reconciliation before settlement or another refund.
- Finance policy, security authorization, staging backup/restore, migration compatibility, and approved provider-sandbox verification remain outstanding. payOS refund capability is not represented in its public API listing; a supported contract and approved sandbox fixture are prerequisites before implementing a payOS refund adapter.

**Decision: Local demo may be reviewed. Staging: BLOCKED. Production: BLOCKED.** Reassess only after the listed approvals and staging checkpoint evidence. No release authorization is implied.

