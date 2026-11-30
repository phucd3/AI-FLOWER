# AI FLOWER Final System Upgrade Checklist

Target window: 2026-11-30 through 2026-12-07. The deadline is tracked here; automated goal tracking does not enforce calendar deadlines.

## Phase 1 — P2 Commercial inventory release

- [x] Supplier, per-lot cost, inventory receipt, evidence-linked adjustment, stock history and expiry policy implemented on `codex/mis-p2-test`.
- [x] Existing variant SKU is unique in the model; receipt flow requires an SKU and blocks conversion of uncounted legacy stock.
- [x] Fresh-flower lots allocate by FEFO; long-life lots allocate by FIFO; legacy lots without policy metadata retain FEFO.
- [x] Actual issue cost is recorded at confirmed pickup; reservations alone do not create actual COGS.
- [x] Returns use actual OrderItem/SKU quantity and link to an approved refund or verified failed-delivery inspection; damage/expiry is recorded as waste.
- [x] Reports distinguish measured, forecast and unknown costing/profit; period adjustments do not rewrite earlier period reports.
- [x] PostgreSQL 16 TEST integration covers FEFO/FIFO allocation, migration upgrade/rollback, single Admin concurrency, COD evidence and partial debt recovery, pickup issue/idempotency, failed and partial returns, period reporting, CSV and role scope.
- [x] CI for `103c64f783dda8fc66520b82eedd85fd7058f8ea` passed backend unit, secret scan and regression (`46391079652`).
- [ ] Verify maintenance on the actual Commercial API before source capture.
- [ ] Capture encrypted Commercial database and media; verify local SHA-256 manifests.
- [ ] Restore to an isolated PostgreSQL/media target; verify schema, ledger, sequences, ACL, media checksums and migration rollback.
- [ ] Only after restore passes, merge/release the tested P2 + Single Admin commit, run LIVE preflight, migrate and verify deployed SHA/health.

### Current hard gate

- Railway project `thriving-freedom`, environment `staging`, service `AI-FLOWER` is the only active Commercial service (`APP_ENV=commercial_live`, `COMMERCIAL_DATA_MODE=LIVE`).
- Its observed deployment is still SHA `a523128`; Railway reports `RECOVERY_MODE=false` and healthcheck `/ready`.
- The separate `commercial-live` environment is empty. Do not capture/migrate from it or from the active service until the intended maintenance deployment is verified.
- With Recovery Mode false, the API lifespan creates the delivery worker. Open database writers have not been ruled out. Backup/restore and LIVE migration remain blocked.

## Phases 2–6 — TEST-first follow-up

- [ ] Finance/COD/withdrawal/refund and delivery-failure workflows: role, evidence, idempotency, ledger and concurrency checks.
- [ ] E-commerce vouchers, seller trust/sales metrics, search and address validation.
- [ ] Gemini flower search/vision and data-grounded Admin/Seller Copilot actions.
- [ ] MIS drill-down, period comparison, inventory ABC/turnover/waste and consistent CSV.
- [ ] Customer/Seller/Admin/Driver responsive UI, session security, authorization and OWASP-focused verification.
- [ ] PostgreSQL, performance, concurrency, idempotency, API security and four-role browser E2E per phase.

## Phase 7 — Final release

- [ ] Reconcile `main`, Commercial and Academic branches; preserve current dirty release checkout and do not merge/deploy outside the release plan.
- [ ] Verify rollback rehearsal, CI, Railway SHA/health, restored backup, LIVE smoke and Academic isolation.
- [ ] Prepare only after stabilization: operations runbook, demo scenario and MIS report.
