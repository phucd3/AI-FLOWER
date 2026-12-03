# AI FLOWER Final System Upgrade Checklist

Target window: 2026-11-30 through 2026-12-07. The deadline is tracked here; automated goal tracking does not enforce calendar deadlines.

## RC TEST lịch sử để đối chiếu

- TEST branch `codex/commercial-rc-test`. Application merge `759bcd7aea090ff81d07a439e4437b7fc83bef8d` preserves both source commits `b4e8aef` (migration rehearsal) and `051cf09` (BL-024/025 validation) in Git ancestry. Baseline for deploy comparison is LIVE `a523128`. The release candidate CI attestation is bound to the exact branch HEAD that GitHub checks.
- Schema revision remains `6a2c62b`. All 14 migration pairs match that revision byte for byte and retain manifest order. SHA-256 for the concatenated SQL in manifest order (up then down per pair, LF normalized) is `dc71a25ec1995da36ac4c55a385a546b5fa2347fe2923e271bfd4c5414681a2d`.
- Release evidence includes [the migration rehearsal](COMMERCIAL_MIGRATION_REHEARSAL.md) and [BL-001 through BL-025](../BUSINESS_LOGIC_AUDIT.md). The combined workflow runs the populated `a523128` encrypted restore, all 14 migration steps, wallet rendering (BL-023), contact validation, historical address reads, and checkout/payment regression in disposable TEST.
- The first combined CI passed the migration rehearsal but Admin dispatch E2E hit the shared HTTP 429 limit. The browser test retries that rejected request once after the server's `Retry-After` and still requires a successful assignment. [First combined run](https://github.com/phucd3/AI-FLOWER/actions/runs/46687095599)
- Commercial release is **BLOCKED** pending approved maintenance, verified writer/callback drain, current encrypted Commercial DB/media backup, independent restore and reconciliation, migration and rollback rehearsal on that restore, and Owner/DBA approval. The runner remains guarded for TEST. See [deployment runbook](DEPLOYMENT_RUNBOOK.md).

## QA-04 Cart, Checkout và Payment TEST

- QA-04 nối tiếp QA-03 trên nhánh TEST. Theo dõi bằng chứng BL-034–037 trong [audit](../BUSINESS_LOGIC_AUDIT.md), cùng artifact browser 390/1440 px và workflow Commercial.
- Giữ chính sách tổng thanh toán dương và cộng gộp dòng Mua ngay khi cùng mẫu/tùy chọn. Việc tách riêng số lượng Mua ngay và chủ động bỏ một yêu cầu checkout chưa rõ kết quả cần Owner quyết định nếu thay đổi quy trình.


## QA-05 Seller, Product và Inventory TEST

- QA-05 nối tiếp QA-04. Xem [BL-038–042](../BUSINESS_LOGIC_AUDIT.md), hồi quy tồn trực tiếp, phiếu nhập và artifact Seller 390/1440 px.
- Chờ Owner quyết định phương án ngừng bán phụ kiện, quy trình chuyển tồn trực tiếp sang lô và chứng từ kiểm kê tồn trực tiếp. Commercial giữ nguyên các điều kiện phát hành đã ghi ở trên.


## QA-06 Driver, Delivery và Tracking TEST

- Nguồn QA-05 b1428db. Xem [BL-043–047](../BUSINESS_LOGIC_AUDIT.md), probe PostgreSQL và artifact giao diện tài xế 390/1440 px trong workflow TEST.
- PostgreSQL disposable xác nhận callback payOS lặp song song với đến điểm giao trên cùng kiện, phân công tranh chấp với OFFLINE và Admin khóa tranh chấp với bật sẵn sàng. Probe cục bộ cũng kiểm rollback media, tệp mất và OTP/ảnh cũ sau mốc giao lại. Chưa có ma trận đầy đủ cho mọi loại callback hoặc tổ hợp điều phối. Tọa độ trình duyệt là tín hiệu nghiệp vụ, có thể sai hoặc bị giả.
- Owner quyết định nếu thay đổi chính sách cấp mật khẩu Driver lên 12 ký tự, quyền xem dữ liệu lịch sử theo hồ sơ mở hoặc quy trình dọn tệp orphan đã đối chiếu. Commercial tiếp tục BLOCKED.

## Phase 1 — P2 Commercial inventory release

- [x] Supplier, per-lot cost, inventory receipt, evidence-linked adjustment, stock history and expiry policy implemented on `codex/mis-p2-test`.
- [x] Existing variant SKU is unique in the model; receipt flow requires an SKU and blocks conversion of uncounted legacy stock.
- [x] Fresh-flower lots allocate by FEFO; long-life lots allocate by FIFO; legacy lots without policy metadata retain FEFO.
- [x] Actual issue cost is recorded at confirmed pickup; reservations alone do not create actual COGS.
- [x] Returns use actual OrderItem/SKU quantity and link to an approved refund or verified failed-delivery inspection; damage/expiry is recorded as waste.
- [x] Reports distinguish measured, forecast and unknown costing/profit; period adjustments do not rewrite earlier period reports.
- [x] PostgreSQL 16 TEST integration covers FEFO/FIFO allocation, migration upgrade/rollback, single Admin concurrency, COD evidence and partial debt recovery, pickup issue/idempotency, failed and partial returns, period reporting, CSV and role scope.
- [x] P2/Single Admin CI for `856f10f58375149fed6de9ff173cf3ea92f8b863` passed backend unit, secret scan and regression (`46397137531`); CRM changes below are newer and need their own CI run.
- [x] CRM API commit `88960f46610f2270321710a8258e26301f9bf4d7` passed Linux/Python 3.12 backend suite (801 passed, 9 skipped, 12 subtests) and PostgreSQL 16 TEST integration; GitHub CI for the same source at workflow-trigger commit `7e05dd506c35da2d1ece107d2e205afc04b1837d` passed all jobs (`46410787879`).
- [ ] Verify maintenance on the actual Commercial API before source capture.
- [ ] Capture encrypted Commercial database and media; verify local SHA-256 manifests.
- [ ] Restore to an isolated PostgreSQL/media target; verify schema, ledger, sequences, ACL, media checksums and migration rollback.
- [ ] Only after restore passes, merge/release the tested P2 + Single Admin commit, run LIVE preflight, migrate and verify deployed SHA/health.

### Current hard gate

- Railway project `thriving-freedom`, environment `staging`, service `AI-FLOWER` is the only active Commercial service (`APP_ENV=commercial_live`, `COMMERCIAL_DATA_MODE=LIVE`).
- Its observed deployment is still SHA `a523128`; Railway reports `RECOVERY_MODE=false` and healthcheck `/ready`.
- The separate `commercial-live` environment is empty. Do not capture/migrate from it or from the active service until the intended maintenance deployment is verified.
- With Recovery Mode false, the API lifespan creates the delivery worker. Open database writers have not been ruled out. Backup/restore and LIVE migration remain blocked.
- The encrypted capture runbook creates a temporary read-only backup principal and requires an Owner/DBA execution context with role-management rights; do not send credentials in chat.

## Phases 2–6 — TEST-first follow-up

- [ ] Apply [the business logic audit](../BUSINESS_LOGIC_AUDIT.md) to each phase. Record the reproduced failure, fix, boundary cases and applicable PostgreSQL concurrency evidence.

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

## CRM — TEST-first, reusing Commercial records

- [x] Inventory the existing User, Order, SellerOrder, Payment, FinancialCase, Review, Conversation/Message, Voucher/VoucherRedemption data paths before adding tables; avoid parallel customer/order/review/voucher stores.
- [x] Add read-only Admin/Seller CRM customer aggregates from delivered parcels with recorded payment; omit cancelled/failed/unpaid/fully-refunded transactions and subtract applied refund evidence when allocation is known. Admin also sees customers without qualifying transactions as a separate state.
- [x] Seller CRM is scoped by authenticated Seller ID and returns pseudonymous customer labels only; no email, phone or address is exposed. Admin export is role-gated and both exports disable caching.
- [x] PostgreSQL 16 smoke verifies Admin/Seller endpoint role gates and refund-aware RFM; unit tests verify CSV output, PII omission, cross-shop isolation and fully-refunded exclusion.
- [x] Fix RFM money semantics: customer cash refunds are separate from `seller_share`; multi-shop Seller orders count once; date windows use paid_at with VN UTC+7 boundaries; PostgreSQL reports use repeatable-read snapshots and paginated results.
- [x] CSV escapes spreadsheet formulas; unit coverage includes a malicious customer name, refund exclusions, multi-shop deduplication, shop isolation and PII removal.
- [x] Add Customer preference/budget profile, append-only consent/revocation history with idempotency, non-cash loyalty ledger read view, support tickets with event history, Admin triage actions and unsent campaign drafts.
- [x] Keep loyalty and segment-targeted campaigns inactive until a policy is explicitly approved; configured policy drafts remain labeled as waiting approval. No send endpoint exists.
- [x] Admin/Seller CRM workspaces, refund-aware KPIs, full-result frequency counts, paginated search/filter/CSV, 360° order/review/conversation/ticket views; Admin support queue; Customer profile, consent and ticket UI.
- [x] Browser E2E covers Admin, Seller, Customer consent/ticket flow and responsive widths 360/390/768/1024/1366/1440/1920; PostgreSQL 16 TEST runs CRM migration up/down/up, endpoint scope, consent idempotency, ticket persistence and append-only ACL.
- [x] Admin CRM policy screen saves versioned RFM/Loyalty/Support DRAFTs; RFM count/sample preview and explicit Admin confirmation for RFM/Support; business-hours weekdays/timezone editable for Support SLA.
- [x] PostgreSQL policy replacement preserves approval history. Concurrent confirmations retain one active version per policy type, and rollback refuses to remove history.
- [x] Windows storage symlink test now uses a directory junction fallback when symlink privilege is unavailable; test asserts the resolved target and storage denial rather than skipping.
- [x] Follow-up verification: 42 backend MIS/runtime tests; PostgreSQL 16 migration/rollback and P2 integration gate; Admin/Seller/Customer browser E2E at 360/390/768/1024/1366/1440/1920; production Vite build.
- [x] Commercial loyalty ledger projects available, held, expired and deficit points by lot. TEST covers snapshot, serialized holds, replay, expiry and cumulative reversal without wallet movements. Customer and Admin can see the balance.
- [x] TEST checkout quotes bind points and policy version after voucher allocation. Wallet capture, verified payOS capture, COD collection per parcel, cancellation, expiry and refund adjustments use the original point lots. Activation requires explicit financial Admin confirmation on TEST.
- [x] Admin campaign draft, shop-scoped audience preview with current consent counts, approval, pause with retained audit fields, and linked voucher reporting for eligible paid/delivered uses. PostgreSQL 16 migration and rollback guard, Admin browser flow, and no campaign sender.
- [x] Voucher term validation and rounding property checks, and a positive payable total guard before creating any order/payment, stock reservation or voucher redemption.
- [x] New Commercial orders use whole VND and record the policy version. Checkout and refund/finance paths preserve pre-policy amounts.
- [x] Seller-funded Shop vouchers accept product, SKU and RFM targeting with a budget, reserved under the Voucher row lock. Legacy Backend cannot redeem these codes.
- [x] Checkout stores append-only Seller voucher funding, commission rate and terms for each discounted OrderItem. Admin can save SELLER, PLATFORM and CO_FUNDED proposals with a commission basis and refund budget rule as DRAFT.
- [x] TEST snapshots Seller/platform funding and commission at checkout, credits the Seller on settlement and adjusts the original sources on approved line refunds. Customer cash, marketing cost and Seller liability are tracked separately.
- [x] Financial Admin can review voucher budgets, create funding proposals and confirm a specific version from the Commercial CRM screen. Browser coverage includes the approval preview, cancellation and the effective terms used by checkout.
- [ ] Campaign conversion MIS remains open. Commercial release requires encrypted backup, independent restore, operational approval and a verified compatible rollback. After funded orders or loyalty holds exist, a Backend without these accounting paths may run only in recovery/read-only mode. Resume writes on a compatible version after reconciling holds, subsidy snapshots and refunds.
- [ ] Owner approval remains required before activating RFM/Support policies and for consent purpose/retention. Do not apply policy drafts to LIVE.
- [ ] Expand CRM MIS to repeat/retention cohorts, campaign conversion/cost, satisfaction score and data-qualified CLV; add Gemini-backed CRM product/voucher suggestions with evidence-backed data sources.

### QA-07 · Admin và đối soát tài chính

Nhánh `codex/qa-07-admin-finance-test` từ `c6f947f`. Xem BL-048–055, fixture tài chính PostgreSQL và artifact `qa07-browser-screenshots` của CI đúng SHA. Commercial vẫn BLOCKED chờ backup/restore thực tế, đối chiếu các lệnh chi cũ đang xử lý và phê duyệt Owner.

### QA-08 · Tin nhắn, theo dõi đơn và accessibility

Nhánh `codex/qa-08-ui-ux-test` từ `df9c3e5`. Xem BL-056–061, test Backend `test_messaging_qa08.py` và browser `ui-ux-qa08.mjs`. Kết quả replay đồng thời trong `test_messaging_postgres.py` được xác minh theo CI đúng SHA. Kiểm tra WCAG thủ công toàn bộ bốn workspace còn chờ. Commercial tiếp tục BLOCKED.

### QA-09 · CRM, MIS, DSS và trợ lý AI

Nhánh `codex/qa-09-mis-crm-ai-test` từ `5e1b184`. Xem BL-062–070, fixture đối chiếu tài chính, PostgreSQL snapshot/replay và artifact `qa09-browser-screenshots`. Còn chờ xác nhận định nghĩa chi tiêu Seller CRM, báo cáo lịch sử as-of và kiểm dữ liệu thiếu ở các tổ hợp tài trợ/loyalty/giá vốn. Commercial tiếp tục BLOCKED.

### QA-10 · Bảo mật, hiệu năng, SEO và accessibility

Nhánh `codex/qa-10-security-performance-test` từ `3f36019`. Xem BL-071–076, test `test_storefront_qa10.py`, benchmark PostgreSQL và suite Caddy/Chromium `storefront-qa10.mjs`. Registry audit và danh sách runtime lưu bằng artifact `qa10-dependency-evidence`. Quét image/OS, quyền volume khi đổi UID, sitemap/index động, Core Web Vitals và WCAG toàn hệ thống là các mục nghiệm thu riêng. Commercial tiếp tục BLOCKED.

### QA-11 · Nghiệm thu tích hợp cuối

Theo dõi ứng viên `codex/qa-11-final-acceptance-test` trên SHA gắn với CI trong [hồ sơ nghiệm thu](FINAL_SYSTEM_ACCEPTANCE.md). Schema revision vẫn là `6a2c62b`. RC lịch sử `fceaba7` thiếu BL-050. Commercial vẫn BLOCKED chờ đủ release gate thực tế và phê duyệt riêng.


### Final TEST RC Closure

Ứng viên `codex/final-rc-closure-test` từ `a9de3be`. Gắn kết quả clone tài chính, ma trận quyền, security policy và benchmark HTTP với đúng SHA CI trong [hồ sơ nghiệm thu](FINAL_SYSTEM_ACCEPTANCE.md). Gate bảo mật giữ NO-GO nếu có finding mức chặn hoặc thiếu scan. Commercial tiếp tục NO-GO và chỉ xem xét trong giai đoạn vận hành đã duyệt.
