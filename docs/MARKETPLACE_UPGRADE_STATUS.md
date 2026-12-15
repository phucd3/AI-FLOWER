# Marketplace upgrade — development qualification

Updated 15 December 2026 ICT. Branch `codex/marketplace-business-upgrade`, created from certified `7aa6c000bf5a6616af007e7fb95456369251c0ab`. This is a new development change, not a certified deployment. LIVE remains `b8c0d7c34b5886e4606d39a1da079cf1d09874bd`. No cloud resources, LIVE/Academic writes, deployment, migration, guard or domain changes were performed. New resource cost: USD 0.

## Certification boundaries

CI `49161115430` belongs to 7aa6 only. Its preserved GHCR backend is `sha256:d4d9922174a641434260605cca90495b29f79facffe124a60210fa41866f53b5`; frontend is `sha256:c8f02d38244edac97a57a0e2e8ef6569de226bc404b572e630b45467d8fcebaf`. No new hosted CI or GHCR digest has been issued for this change. Do not inherit old release-gate totals. The original certified worktree remains clean.

## Validation matrix and requirement status

| Requirement | Implemented and verified scope | Still open |
|---|---|---|
| R01 Search/AI | Shared species/color/component parsing and business constraints across catalog suggestions, text, semantic and visual routes; no mix/exclusions; missing composition cannot establish purity. Existing ordinary legacy name matching retained. | Full production catalog metadata audit and new-image online qualification. |
| R02 sold evidence | Verified/partial/unknown projection; no unknown-to-zero conversion; payment/receipt/refund evidence checked; card projection keeps number and status paired. | Historical uncertainty remains explicitly unknown; no history repair claimed. |
| R04/R07 location | Owner-bound signed proof, one-use replay protection, exact address/coordinates, flagged-address refusal and preserved Admin approval; GPS reverse-address replacement and stale-response cancellation; checkbox/mobile/error states. | Separate writer enablement approval; owner-confirmation stays blocked by the existing Commercial guard. No claim that this is enabled LIVE. |
| R05 operations | Pre-job parcels included; existing incident workflow retained; first Seller acknowledgement and ready actor/time captured on SellerOrder; approved 60/60 policy for newly enrolled parcels. | End-to-end deployment qualification; Express/FAST preparation SLA remains UNKNOWN because no booked-slot preparation policy was approved. New queue does not replace financial dispute/refund authorization. |
| R06 accounts | Search/filter/pagination, owner-scoped inbox, profile fullname, lock/unlock/disable with obligations, session revocation, append-only operation journal and in-app individual/group notifications; request-bound Admin confirmation; no role/financial edit or second Admin. | Activity view explicitly covers the new operation/location journal, not a reconstructed complete historical activity log. No external email/SMS channel claimed. |
| AI image accuracy | Local pinned SigLIP model, calibrated absolute threshold plus competing-family gap, four result statuses, no filler, same-image shops permitted, eligibility before ranking. | White-rose-specific fixture, substantial background changes, broader independent images, current browser WASM/native equivalence and complete integrated image flow. Small fixture performance is not species recognition. |
| AI layout | Separate body/attachment/quick/composer/footer; bounded autogrow/IME; Chrome/Edge responsive geometry, faults/cancel and actual Chromium zoom. | Physical mobile keyboard/device verification and full real-Backend browser journey; mocks are identified below. |
| UI Shop/price | Shop hero contrast on white background, responsive widths; empty price preview says “Chưa nhập giá hợp lệ”; existing Seller table accessibility/filtering retained. | Final deployed-website verification. |
| M2 R09–R13 | Material/lots/calendar/valuation and TEST tariff preparation; new TEST carrier checkout snapshots, verified payOS capture and unpaid cancellation implemented. See the scoped milestone below. | Carrier lifecycle/tracking/receipt, failure/returns/disputes, freight settlement/refund/MIS and combined internal/external parcels in one Order remain OPEN. Mixed carts currently require explicit selected subsets by method. |
| M3 R08/R14–R16 | Existing VoucherWorkspace remains; no duplicate creation form or LIVE writer opened. | Follow, claim wallet, follower eligibility/lifecycle/budget/concurrency changes. |
| M6 R03 | payOS/Public Wallet LIVE remain LOCKED. Existing order payment engine reused for TEST carrier capture. | Full signed-provider API/reconciliation/refund/ledger pilot qualification and fresh immutable certification; no real-money pilot enabled. |

## Approved merchant SLA semantics

Owner selected confirmation within 60 minutes and preparation by 60 minutes before the delivery window. New Commercial checkout explicitly enrolls `MERCHANT_60_60_V1`; legacy rows keep NULL. COD/Wallet activate at fulfillment eligibility, payOS only at verified applicable capture; pending payment never starts the Shop clock. System-assigned CONFIRMED is not a Seller acknowledgement. Explicit same-status confirmation records the first actor/time, and retries preserve it. STANDARD/SCHEDULED use the existing Vietnam-time `delivery_window()` converted to UTC; Express/FAST preparation is UNKNOWN with a reason. A deadline already in the past is not clamped or restarted. Equality at the deadline is within time; the next instant is overdue.

The existing customer-approved reschedule event records the previous/new preparation deadline. First confirmation/ready fields describe the initial cycle, not every redelivery attempt and not a complete append-only journal. Delivery SLA fields and financial history retain their existing meaning.

Additive SQL: `20261215_owner_confirmed_location`, `20261215_marketplace_admin`, `20261215_merchant_sla`. Tested only in disposable PostgreSQL with network none. Down migrations refuse to erase attestation, review flags, operation history or enrolled SLA history. Application rollback retains additive columns/tables. New image requires verified schema/ACL and explicit migration authorization on its target; current Academic schema compatibility is not assumed.

## Evidence and tests

All paths below are relative to the repository root; raw prior failures remain alongside corrected results under `output/marketplace-upgrade`.

- Full Backend milestone: **1688 PASS, 57 SKIP, 54 subtests PASS**, `backend-final-unit-regression.log`. This precedes the final missing-composition purity guard; its affected AI/catalog regression then passed **147**, `catalog-purity-final.log`. SKIP is not PASS. The newly added PostgreSQL-only migration/race cases were subsequently exercised separately; the entire old PostgreSQL/integration suite is not certified by these selected runs.
- Current selected PostgreSQL: **133 PASS, 0 SKIP**, `postgres-20261214T165402Z/receipt.json` and `pytest.log`; actual additive SQL, runtime ACL, proof replay, legacy preservation, 60/60 boundaries, request-bound step-up and real two-transaction Seller/Driver races. Container ownership, empty DB identity, network none, source hashes and cleanup are recorded. No production data is present.
- Actual pgvector/runtime-readonly image tests: **46 PASS**, `postgres-20261214T162747Z`; includes original three image-vector PostgreSQL cases. Scope predates later unrelated SLA changes; it is not a final immutable image certification.
- Frontend units: **171 PASS, 0 SKIP**, `frontend-final-units.log`; build PASS, `frontend-final-build.log`. Existing large map chunk warning remains visible.
- AI layout: Chrome 14 and Edge 14 mode/viewport combinations, including 390x460, `ai-layout-final` and `ai-layout-final-edge`. Interaction/fault/cancel/IME/model-state checks **16 PASS**, `ai-interactions-final`. Deliberately injected 429/500 resource errors are listed as expected; unexpected warnings/page errors are separately checked. Browser APIs and Worker are mocked for these tests.
- Actual Chromium `chrome.tabs.setZoom`: 100%, 125%, 150%, `ai-native-zoom-chromium/native-zoom.json`; true DPR verified, not CSS/device-scale emulation. Branded Chrome extension could not start its service worker; that attempt is retained as a setup failure, not PASS.
- Admin browser: `admin-stepup-final/results.json`, six widths, delayed-detail race, correct target, 25/10 notification pagination and real confirmation dialog before operation submission, synthetic API only. Backend confirmation/RBAC/idempotency are separately tested through ASGI.
- Location browser: `location-guard-final-stable/location-ui-results.json`, Customer/Seller faults, GPS race, manual confirmation, six widths and guarded writer refusal; synthetic GPS/provider/proof routes. Server proof/ownership/ACL checks are separate PostgreSQL/API evidence.
- Shop/Seller browser: `storefront-final-correct-route`, contrast **11.84:1** for white text over the worst-case white hero background, three widths; existing table keyboard/filter cases and blank-price preview. No business mutation.

## Image calibration limits and metrics

Pinned model SHA-256 `03e61be280fb24114facd87a1e1e6b2b654aad49845686da2f930c72740914aa`. Seven unique catalog-photo families. Derivatives of each original stay in one split. One pre-existing negative photo duplicated a catalog original; the first contaminated report is preserved under `image-accuracy/history` and is not qualified. Corrected split excludes that duplicate; no holdout-driven threshold adjustment.

Validation: 28 queries (20 positive/8 negative). Holdout: 24 (15 positive/9 negative). Absolute threshold 0.937009334564209, gap 0.015498518943786623. On this fixture only: positive top-1 accuracy 1.0, accepted precision 1.0, negative rejection 1.0, false-positive rate 0.0. Holdout acceptance coverage is 15/24, not a universal 100% success claim. Returned-k precision at k=1/3/6 is 1.0 (holdout returned counts 15/20/20); empty slots are not filled or counted as retrieved products. `image-accuracy/returned-precision.json` defines denominator and binds the calibration SHA. This measures image-family relevance, not correctness of product taxonomy. Two catalog rows use the same picture with conflicting metadata; no LIVE catalog repair occurred.

## Independent review and release decision

Reviewer agent `/root/market_admin_arch` performed separate read-only architecture/security/business reviews, not an external human audit. Findings corrected include the visual-decision variable overwritten by quantity eligibility, stale Admin identity after lock wait, Seller checkout-lock ordering and FK deadlocks, incorrect SCHEDULED SLA, stale account detail, missing notification pagination/identity reset and incomplete step-up dialog context. Regression evidence is listed above. Final independent bounded review: PASS, confirmed after the133-case PG receipt and actual step-up dialog checks. Secret scan of73 changed source files passed with the pinned CI Gitleaks image and a synthetic canary; this is a local changed-source scan, not the Hosted history/security job. Final local review has explicit limits; no hosted, Railway or LIVE acceptance is inferred.

At 14 December 2026 23:52 ICT, upstream Go DB still returned modified `2026-12-11T21:51:05Z` (`go-upstream-db.json`). Existing freshness deadline 14 December 04:51:05 ICT remains expired; no timestamp extension or stale scan relabeled current.

**Commercial: NO-GO. New revision online readiness: BLOCKED. LIVE b8 defense: prior PARTIAL_READ_ONLY observations only.** Original blank-page incident stays OPEN pending a trace establishing its cause. Production checkpoint/isolated restore, Railway BL-173, complete writer/callback/background freeze, fresh security evidence, new exact-SHA CI/images/post-pull and operational approvals remain required. No cutover approval is submitted. Maintain COD ON, Demo OFF, payOS/Public Wallet LOCKED. No new paid infrastructure is authorized. Remaining M2 and M3–M4 stay active outstanding work; this milestone is not completion of the entire Marketplace upgrade.


## M2 inventory milestone — 15 December 2026 ICT

Parent local revision `47a32b87da0911989cf7a697ca1389a2139da36b`; evidence is bound to changed-source hashes, not a new image. Material FRESH/WAX/DRIED/ARTIFICIAL/GIFT is independent of availability IN_STOCK/SAME_DAY/PRE_ORDER/MADE_TO_ORDER. Legacy material NULL remains unknown. SAME_DAY requires FRESH and dated lots, never direct-stock fallback; stock admission uses the ICT business date and rechecks after lock waits. Sale date and physical expiry are separate. Post-sale cancellation/GOOD return/count-in preserves physical stock as SALE_CLOSED without relisting or inventing waste. Old MTO allocations without a snapshot retain their original physical release contract; new calendar-backed MTO snapshots do not create physical stock.

Seller calendar API checks active owner/session, explicit mode binding, optimistic mode-aware revision, reserved capacity, closed dates, bounded input, guard, idempotency and append-only audit. Legacy untyped calendars cannot establish new MTO capacity. A stale form after a sale-mode change returns409 with no calendar/audit insert. No background writer or LIVE endpoint was enabled.

Costing report separates currently unreserved salable, closed-sale and future-sale units/value using one explicit inventory_as_of_date. Unknown costs remain NULL. This is current inventory, not a historical closing balance or a complete reserved/transit total. Real PostgreSQL oracles include receipt replay, closed-sale returns, count-in, mixed unknown costs, refund/COGS/net revenue and unchanged historical order money/Wallet. External freight accounting is not implemented in this milestone.

Evidence under `output/marketplace-upgrade`:

- `m2-backend-milestone-green.log`: **1725 PASS,64 SKIP,54 subtests PASS**; selected top-level Backend suite. Original first milestone log retains1719PASS/3FAIL/64SKIP; original assertions were retained. Causes were untyped-calendar MTO acceptance and legacy FEFO helper compatibility, corrected before the green run.
- `postgres-20261214T180518Z/receipt.json` and pytest.log: **60 PASS**, actual additive SQL/ACL and concurrent transactions, network none, empty isolated PostgreSQL, source hashes unchanged. This closes the selected inventory scope only, not all prior52 PostgreSQL skips or three integration skips.
- `m2-frontend-final-units.log`: **176 PASS,0 SKIP**; `m2-frontend-final-build.log`: Commercial build PASS, existing large map chunk warning retained.
- `inventory-calendar-mode-final/results.json`: actual Chrome component, six widths, manual write/conflict/stable-key retry, read-only guard, stale SKU mode and malformed GET response; synthetic Backend. `m2-storefront-browser/results.json`: actual product/cart at1366/390/360 with SAME_DAY stock cap and material, synthetic Backend.
- `confirmation-prototype-red`, `confirmation-code-collision-red` preserve actual render failures; `confirmation-final` verifies free text/prototype names with no writes/errors. These concern an Admin confirmation modal, **not the original unresolved Login blank page**.

Independent read-only source review by agent `/root/market_admin_arch`: PASS for inventory/calendar/valuation, financial history, ACL and exact confirmation text; verified all325 recorded Backend hashes against the60-case PG receipt. This is separate-agent review, not an external human audit or cloud certification. Final UI checks are separate browser evidence.

Rollback safety: old7aa6/47a32 Backend ignores sale_date and can treat SAME_DAY as an unknown mode. Additive columns alone are not safe rollback compatibility. Keep all writers/callbacks/jobs frozen until a proven compatible app/data state is restored, or use a separately reviewed rollback image enforcing the new inventory invariants. SQL down refuses removal of retained data/history. Production checkpoint/freeze/restore/BL-173 and explicit maintenance/deploy approvals remain BLOCKED; no cutover is proposed.

Approved external-shipping contract for the next implementation: Backend-verified prepaid only, no external COD/internal Driver; effective-dated Seller carrier/region fees; greater of actual and volumetric mass; Backend checkout snapshot. Customer freight credited to Seller; Seller bears carrier cost/difference. Before handoff refund all freight; after handoff use a documented evidence case. Manual tracking/status must identify Seller as source. No API/infrastructure spend or LIVE capability unlock is authorized.

## M2 external tariff preparation — 15 December 2026 ICT

Inventory milestone is local commit `a3e8ad3d0c713e916d61421a5964cc405e4e21b5`. This separate change adds configuration and a nonpayable preview, **not external checkout**. New routes/migration apply only to Commercial data_mode TEST; Academic/LIVE have no corresponding route. No runtime guard or storefront-mode contract changed. Frontend403/404 means unsupported and hides the panel.

Tariffs are immutable Seller-owned versions bound to Shop, SPX/GHTK/GHN/JT, explicit contract service, versioned origin/destination codes and half-open UTC validity. No default nationwide price or fuzzy legacy-city billing. Canonical Shop.city must match declared origin; this checks profile consistency, not carrier acceptance or verified geolocation. Registry VN-19-2025 has an API checksum: [official decision](https://chinhphu.vn/?classid=0&docid=214409&pageid=27160), [published34-code table](https://thuvienphapluat.vn/chinh-sach-phap-luat-moi/vn/ho-tro-phap-luat/chinh-sach-moi/89476/bang-danh-muc-va-ma-so-34-don-vi-hanh-chinh-cap-tinh-chinh-thuc). Historical addresses are untouched.

API and actual SQL serialize create/retire on Shop, preserve active actor/session/idempotency, reject overlap and permit adjacent windows. DB clock after the lock stamps immediate creation and retirement; scheduled creation cannot backdate, and retirement preserves old dates. A deadline crossed at INSERT returns409 Vietnamese, rollback and zero rows. Runtime SELECT/INSERT only, no UPDATE/DELETE/TRUNCATE; PUBLIC revoked. Restrictive grants run after bootstrap broad grants. Triggers also reject privileged history mutation; down refuses nonempty history.

The new slice only reads shared VariantShippingProfile; it adds no packing table/editor/writer and retains the old endpoint's optional internal-pricing restriction. Pure STACK_V1 geometry is extracted from existing parcel_pricing, preserving motorcycle caps/routing. Preview loads owned active SKU/quantity and saved dimensions, calculates max(actual grams, ceil(volume_mm³/divisor)), rounds weight steps up and returns tariff/profile/geometry/as_of inputs. Client fees/dimensions are rejected. Divisor references are service-specific, not universal contracts: [GHTK Express](https://ghtk.vn/blog/chuyen-phat-nhanh-la-gi/), [GHN](https://ghn.vn/blogs/thong-tin-giao-hang/cach-tinh-khoi-luong-hang-hoa). Estimated calendar days after handoff are not an internal slot SLA.

Actual fixture oracles for400x300x200mm/800g: /6000 gives4000g and60000đ; /5000 gives4800g and70000đ with the tested1000g/30000đ +500g/5000đ schedule. HN→HCM, HCM→HN, HN→ĐàNẵng and HCM→CàMau use separate explicit rates. Dense5000g overrides4000g volumetric weight. These are synthetic Seller prices, **not official carrier prices**.

Evidence under `output/marketplace-upgrade`:

- Full Backend `m2-external-tariffs-backend-milestone.log`: **1749 PASS,70 SKIP,54 subtests PASS**. Python app/tests stayed unchanged during the run. New SQL trailing spaces were normalized near its end; actual SQL was subsequently executed on final bytes. This is local source evidence, not exact-SHA immutable certification.
- Final PG `postgres-20261214T184118Z/receipt.json` and pytest.log: **30 PASS**, all331 Backend hashes stable, isolated empty DB/network none. Runtime ACL/immutability/ownership, SQL replay, create/create and retire/create races, old transaction-clock rejection and two delayed-INSERT deadline cases. Historical182619Z contains26PASS/1FAIL from a misplaced fixture assertion (NameError); the assertion was moved, not weakened. Earlier receipts are not additive totals.
- Focused `external-tariffs-focused-corrected.log`:33PASS/7SKIP before the final two PG cases, including internal quote invalidation and Academic schema. An earlier command named a missing test file and ran zero tests; that invocation is not PASS.
- `external-tariff-frontend-units.log`: **176 PASS,0 SKIP**; Commercial and Academic builds PASS, respective external-tariff-*-build.log. Existing large map chunk warning retained.
- Actual Chrome/Edge: `external-tariff-browser-polished/results.json` and `external-tariff-browser-edge/results.json`, six widths1920/1366/1024/768/390/360. Explicit create, stable-key retry, nonpayable preview, stale estimate invalidation, reason-bound retirement, guard, malformed data and unsupported404. Backend is synthetic; true API/SQL evidence is separate. Injected500/404 console errors are explicitly expected; no page errors/unexpected mutations. Early select locator failures were corrected with concise accessible labels. Final mobile screenshot inspected; fields fit with44px controls. Edge's copied scope label says Chrome; the actual invocation uses msedge.exe, recorded separately without rewriting the original receipt.

Separate read-only reviewer `/root/market_admin_arch` found and reviewed fixes for unsupported404 UI, transaction-clock backdating and temporal409 handling. Final configuration/preview scope PASS; verified final331 hashes and30-case PG/full Backend receipts. This is separate-agent review, not external human audit or full-commerce certification.

At15 December01:39:48ICT, upstream GET still returned Go DB modified2026-12-11T21:51:05Z (`go-upstream-20261214T183948Z.json`). No stale rescan or freshness extension. New source still needs its own Hosted CI, PostgreSQL skip closure, security, immutable images and anonymous post-pull.

### Required next integration — OPEN

Existing checkout globally computes internal routing/slots and always creates Delivery. payOS reserve/view/capture assumes internal route and slot proof. Settlement, sold counts and reviews require genuine Driver/customer handoffs; inventory_issues.pickup_event_id has a NOT NULL FK to delivery_events. **Skipping DriverJob creation alone is unsafe.** External flow needs an explicit fulfillment discriminator, immutable checkout tariff/packing/address/ETA proof, genuine handoff/customer receipt and additive inventory issue evidence while reusing payment_attempts/voucher/stock/ledger.

Preserve order+Shop uniqueness; use cart_item_ids for explicit split of incompatible methods within one Shop. Never invent Driver events, road distance or internal slots for carrier ETA. Verified applicable capture alone activates external fulfillment; late/incorrect capture stays review. Credit goods net plus retained Customer freight to Seller; carrier cost remains Seller expense. Cancel/handoff must lock the same parent order; refund all freight before handoff and use evidence case afterwards. MIS must separate freight income/carrier expense without GMV/platform-margin inflation. These changes are **not implemented or accepted** by preview tests.

No push, new GHCR digest, cloud resource, LIVE/Academic write/deploy/migration or new cost. CommercialNO-GO; new website revisionBLOCKED. LIVEb8 observations do not certify these changes. Original Login blank-page incident and production checkpoint/restore/freeze/BL-173 remain OPEN/BLOCKED.

## Continuation requirement map — 15 December 2026 ICT

The newest Owner numbering is M2 nationwide fulfillment, M3 Marketing/CRM, M4 image accuracy/AI layout, M5 remaining operations/location/search/login, M6 payOS pilot. Earlier milestone letters are historical; requirement IDs and source/evidence boundaries remain authoritative. M3 follow/claims/voucher lifecycle, M4 missing image fixtures/browser equivalence and M5 original blank-page trace remain open. Do not turn previous partial code/browser observations into full functional closure.

## M2 prepaid carrier checkout milestone — implementation and qualification

Parent `3a7141fbe6dd6bedb26bfe74d4fa892008641417`. New code is Commercial TEST only; no LIVE/Academic migration, deploy, config, guard/domain change or real payment. New infrastructure/API cost USD0. Source does not yet implement the complete shipping lifecycle or settlement.

- ProductVariant has an independent shipping_method INTERNAL/EXTERNAL/BOTH; legacy defaults INTERNAL. Seller editor saves that dimension independently of material and sale mode. Changes with open orders are rejected; omitted fields preserve existing mode.
- New Customer options/quote endpoints use `/orders/external/...`, avoiding the generic `/orders/{order_id}` route. They expose only owned-cart/address choices and supported live Seller tariffs, not internal tariff reasons. Capabilities are per-Customer and no-store. Old/LIVE unsupported endpoints do not enable the UI.
- Shared checkout still determines goods/options/voucher/loyalty/commission/VND totals, stock and idempotency. EXTERNAL requires payOS, saved owned address, explicit tariff per Shop and dispatch date. It skips internal radius/routing/Driver-slot logic. Many Seller parcels share one payment; same-Shop incompatible cart lines require explicit cart_item_ids selection, keeping unselected lines. Across-method combined Orders remain unimplemented.
- Backend persists an immutable ExternalShipment manifest with tariff/carrier/service, packing/weight/fee, address revision, dispatch/arrival range, quote ID/hash and derived payment deadline. SQL binds actual tariff Shop/terms, real OrderItem quantities and date/deadline projections; runtime cannot rewrite/delete manifests. No internal Delivery or DriverJob is created. DB and service fences reject external Driver jobs.
- Both checkout methods lock Shop, sorted Product NO KEY UPDATE, then sorted Variant FOR UPDATE before prices/permissions/lead checks. Tests exercise Seller mode/lead changes during lock waits and two Customers competing for the last unit. Physical stock must remain fresh through the latest estimated arrival; production calendar uses dispatch date and its reservation snapshot releases that exact calendar on cancellation.
- Existing payOS attempts/receipts/amount/reference/description guards are reused. Only applicable verified capture confirms all external parcels and starts merchant confirmation SLA. Wrong/late/duplicate observations retain existing review/idempotency boundaries. Payment GET shares the original status projection, including EXPIRED and cancellation precedence; it never mutates money. Before-payment cancellation releases stock once. Paid freight refunds/settlement are NOT implemented by this slice.

Evidence under `output/marketplace-upgrade` (full exact image certification remains pending): first full regression1745PASS/4FAIL/93SKIP/54subtests is preserved. Four failures were fail-fast payload access on three legacy policy fixtures and a brittle source-literal Express contract; original assertions were retained. Targeted related regression84PASS/12SKIP/42subtests passed. A subsequent full run1749PASS/93SKIP/54subtests predates the final shared payment-view projection and added cancellation-view case; final milestone receipts are recorded separately. Actual current-source PostgreSQL24PASS verifies SQL, amounts, ownership, multi-Seller capture, concurrency, malformed runtime INSERTs, cancellation, dates and projections. Provider/environment availability is a mocked boundary; this is not full signed webhook/browser-provider or Railway acceptance.

Actual Chrome/Edge checkout browser receipts `external-checkout-cart-chrome`, `external-checkout-cart-edge`: Cart entry/transport selection, six widths, explicit server quote, quote invalidation, same-key manual retry after unknown500, guarded/malformed API and navigation to a harness payment marker. Synthetic Backend here; no provider payment occurs. Seller editor `seller-shipping-ui-first` verifies three modes, six widths and actual save payload with synthetic Backend. Frontend176PASS/build; original large map chunk warning retained. Screenshots inspected. Scope and exact executable/version are in receipts.

Independent agent `market_admin_arch` reviewed the prepaid slice separately, finding and reviewing fixes for stale shipping/lead checks, freshness, forged projections/ETA/quantities, description/date boundaries, missing JSON keys and payment status precedence. No external human audit or full M2 approval is claimed. Final source/evidence review is bounded to checkout, verified capture and unpaid cancellation.

The local PG harness originally collided when two runs allocated the same second-based output directory. UUID suffixes now preserve independent receipts; old failures were not overwritten. A later Docker-daemon outage was a setup failure, not PASS; existing per-user Docker Desktop was started without installation or paid provisioning, and cached images/verified isolated targets were reused.

### All 70 historical Backend SKIPs

The saved3a7141f quiet log lacks exact node IDs; independent source reconstruction accounts for all70. New `prepaid-checkout-regression-green.xml` records actual generated IDs/reasons; machine map is `prepaid-checkout-skip-inventory-green.json`. The green run has93 SKIPs: those70 plus23 new carrier PostgreSQL cases. A subsequently added cancellation-view case needs PostgreSQL too. No SKIP is counted as PASS.

| Historical file | Count | Required isolated fixture |
|---|---:|---|
| test_commercial_cod_fence.py | 30 | Dispatch PostgreSQL16 + disposable cluster marker |
| test_commercial_demo_read_only.py | 3 | Dispatch PostgreSQL |
| test_dispatch_cutoff.py | 2 | Dispatch PostgreSQL |
| test_pending_refund_dispatch.py | 1 | Dispatch PostgreSQL |
| test_payos_checkout.py | 12 | payOS PostgreSQL sentinel/migrator/runtime roles; provider transport mocked |
| test_image_vector_store.py | 3 | Empty image-vector DB + pgvector |
| test_operations_capabilities.py | 1 | Exact operations fixture DB/host/user |
| test_marketplace_postgres_migrations.py | 4 | Empty catalog PostgreSQL |
| test_merchant_sla.py | 1 | Catalog PostgreSQL |
| test_inventory_calendar.py | 3 | Catalog PostgreSQL |
| test_marketplace_sale_dates.py | 4 | Catalog PostgreSQL/costing SQL |
| test_external_shipping_tariffs.py | 6 | Catalog PostgreSQL/runtime role |
| **Total** | **70** | **All PostgreSQL prerequisites; no Gemini/live-provider SKIP here** |

Dispatch admission uses FLOWER_DISPATCH_DISPOSABLE_DSN, non5432 loopback port, ai_flower_dispatch_cutoff_test/flower_dispatch_fixture, PG16 and flower.dispatch_fixture marker. payOS uses FLOWER_PAYOS_TEST_DSN/MARKER and matching sentinel in loopback ai_flower_staging. Image uses IMAGE_VECTOR_POSTGRES_URL, exact image_vector_test/image_vector_fixture, empty DB and optional network-none identity. Operations uses OPERATIONS_UPGRADE_POSTGRES_URL and exact operations-upgrade-test-db:5432/operations_upgrade_test/operations_fixture. Catalog uses CATALOG_UPGRADE_POSTGRES_URL and exact empty catalog_upgrade_test/catalog_fixture with verified loopback network-none or dedicated hostname.

The SQLite runner intentionally strips these DSNs; rerunning it with injected variables will not close them. Dedicated admitted-target runs are required. Integration-directory Gemini live approval, three historical integration SKIPs, Railway handoff/checkpoint acceptance and immutable certification are separate evidence gaps, not part of the70. Historical receipts from other source revisions remain supporting history, not current-source closure.

### Release/schema and remaining M2 boundary

The two discriminator columns are globally mapped ORM fields while their migration currently runs only on Commercial TEST. Hiding external routes does NOT certify unchanged LIVE/Academic schema compatibility: ordinary reads also select the columns. No rollout is authorized; require target-specific additive compatibility, checkpoint/restore, freeze, BL-173 and new exact-SHA CI/images/security/post-pull. Old-image rollback with external/SAME_DAY data must stay writer-frozen until compatibility is proven.

Next: authenticated Seller confirmation/preparation/packing/handoff/tracking; Customer notification and authoritative receipt; failure/returns/disputes; genuine external stock-issue proof; Seller freight entitlement and expense, refund and MIS oracles. Seller-reported delivery alone must never settle. These remain OPEN. Commercial NO-GO, new website revision BLOCKED, candidate7aa6 and LIVEb8 preserved.

Final prepaid milestone: `prepaid-checkout-milestone-final.log/xml` **1749PASS/94SKIP/54subtests** on the final shared payment projection. `postgres-20261215T021936Z-f98a662832c6` **24PASS**, source stable, contains the final cancellation-view regression; separate prior tariff regression `postgres-20261215T021321Z-9807204e9b50`30PASS predates only the last payment projection change. Do not add these scoped totals or call them immutable certification. Original70 plus24 new carrier cases are PostgreSQL skips in the final unit run. `prepaid-checkout-skip-inventory-final.json` lists exact node IDs and reasons. The earlier93-case skip maps remain historical. Independent bounded review accepted the shared payment projection and24-case source; no M2 lifecycle/finance closure is inferred.
