# Official COD candidate — qualification record

This candidate integrates W07 `d15b160ec15e5820b6063e4c468a3ce2b0ac8a80` and W08
`5c3ae271cd12bd046249486db6ef0aed5b784dc7`. Both source branches remain checkpoints.
It is not a statement that COD is already enabled on LIVE.

## Scope and isolation

- New Commercial COD only. Both an aware prospective UTC activation and an order-ID
  high-watermark fixed at the frozen LIVE checkpoint are mandatory. No backdating.
- Eligibility also requires stored COD Payment and append-only Commercial origin,
  matching data mode, recognized source, money version 1 and database UTC creation time.
- Old orders, including #4–#6, remain read-only through allowed HTTP, service roots,
  ORM flush/commit checks, payment/funding writers, inventory operations and dispatch.
  This is an application/deployment fence, not a general database DML privilege barrier.
- Existing pending-cancellation protection remains. Seller Finance and Financial
  Reconciliation must remain enabled; their wallet/payout/refund writers stay closed.
- No Wallet spending, funding, payOS collection, provider payout, automated dispatch,
  cutoff, retention or unreviewed WebSocket writer. Unknown mutations fail closed.
  payOS callbacks return retryable 503 with Retry-After, not a false ACK.
- Admin manually assigns new COD jobs. Driver cash advance and Seller receipt describe
  the same money; never sum them. DIRECT settlement requires matching, approved, full
  current-attempt handoff proofs and verified buyer collection. It credits no Wallet.
- Seller-funded vouchers remain possible. Points, Platform-funded subsidies and a
  parcel discounted to zero goods value are unavailable in this initial COD scope.
  Quote and checkout enforce the same restrictions before inventory reservations.
- Existing finite aggregate/customer exposure limits are retained. The separate
  configured order ceiling cannot exceed 5,000,000 VND. No historical exposure reset.

## Actual LOCAL/TEST evidence

Evidence is outside Git: `C:/AI-FLOWER.tmp/official-cod-release-20261208/`.
These tests use synthetic data, real Browser HTTPS sessions, FastAPI and PostgreSQL
16.16; only external routing/email/provider fixtures are replaced. They do not prove
bank movements, a real delivery, Railway artifact identity or merchant approval.

- Backend: 1,308 passed, 48 PostgreSQL-only skipped, 54 subtests passed. The guarded
  PostgreSQL runs separately execute the skipped groups: 68 dispatch/Demo/cohort/race
  tests and 38 payOS tests passed. Extra COD receipt tests run in the 53-test focused
  PostgreSQL suite. Counts overlap and must not be added as unique tests.
- Frontend: 112 passed; clean npm ci, audit 0; Commercial and Academic builds passed.
- Workflow tests: Windows normal/optimized and Linux; fail-closed positive/negative
  image/run/report/history binding. Three cases requiring POSIX execution/permissions
  are skipped on Windows and exercised on Linux.
- Successful Customer checkout using actual UI; Seller preparation; Admin assignment;
  Driver pickup, synthetic photos, OTP and delivery; Financial Admin evidence review
  and actual DIRECT settlement UI. Desktop 1440px/mobile 360px per role. Wait for the
  real dashboard, not a loading skeleton, before screenshots/overflow checks.
- Failed COD: return-to-shop, two-party advance return, Seller inspection, stock
  restoration and same-key stock-return replay. No buyer cash or wallet refund.
  Final PostgreSQL readback: available stock 7→6 on delivery; 7→7 after return,
  exactly one return movement after replay, wasted unchanged, zero Driver Wallet credit.
  A request to restock GOOD against DAMAGED inspection returns 409 without a movement.
- Both lifecycles compare 20 historical/financial projections and the two public
  fixture media hashes before/after. Receipt #6 remains APPLIED 292,000 VND and its
  PENDING cancel-unfulfilled case/reservation remain unchanged in the TEST fixture.
- P2 up/down/up and startup run with the P2 14-step schema only. W08 wallet/remediation
  migrations are retained in source and never applied to LIVE by this release.

Local extended test images are explicitly `LOCAL_TEST_UNCERTIFIED`; they are neither
release artifacts nor substitutes for hosted clean builds, scans and post-pull gates.
Failed attempts remain local: fixture constraints/selectors, loading-screen evidence
and test API field-name corrections were diagnosed and rerun, not marked PASS.

## Release gate and Owner use

The new release branch is manual-dispatch only; default publication remains false.
Owner authorization on 08 December 2026 permits the bounded Go DB exception documented
below. Dispatch the complete existing workflow against the final full SHA with
publication true only after its source changes are reviewed. The COD contract binds both lifecycles and
protected-history receipts to the exact image pair, commit and workflow run. Pre/post
scanner receipts, archive/config/layer identity and all existing security gates remain.
Never dispatch old `5c3ae271` as the COD release.

### Time-limited canonical Go DB exception — 08 December 2026

Policy `OWNER-COD-20261208-UPSTREAM-UNCHANGED` runs only from
`2026-12-08T00:00:00Z` through `2026-12-09T16:59:59Z` (23:59:59 ICT on 09 December).
It applies only to `codex/official-cod-release-candidate`; other branches retain 48h.
The [official Go DB API documentation](https://go.dev/doc/security/vuln/database)
states that `modified` must not be compared to wall clock time, because publication
can be delayed. A timestamp older than 48h therefore does not, by itself, establish
that a fresh canonical download is obsolete. This exception never rewrites it.

Each hosted run retrieves `https://vuln.go.dev/index/db.json`, the official
`https://vuln.go.dev/vulndb.zip`, then the metadata again with verified TLS, no redirects
and a no-cache request. Both metadata responses must match the archive metadata.
Archive paths, expansion bounds, local SHA-256 and exact metadata/report/run binding
are validated. The provenance receipt must be at most four hours old; replaced bytes,
future timestamps, changed upstream metadata or a different run fail closed. SHA-256
is an observed integrity check; Go publishes no detached archive signature here, so
the origin authenticity rests on verified HTTPS, not an invented signature.

Outside this interval or without the validated receipt, the existing 48h check remains.
Expiry blocks certification of stale-modified data. It does not silently stop a running
website; future releases need renewed policy or a qualifying database. All source and
binary govulncheck findings still block release. Current Trivy image and library scans,
freshness checks, all severity rejection, npm/pip audits and pre/post-pull identity gates
remain mandatory. Independent current advisory checks and their exact module inventory
must be retained with release evidence before dispatch.

Residual risk: the canonical Go service may not yet publish a newly disclosed advisory;
fresh independent advisory checks reduce but cannot eliminate that publication gap.
This Owner-approved, short release window changes only the interpretation of upstream
metadata age and grants no payment, Wallet, historical-order or migration exception.

Before LIVE activation: fresh integration/ref checks; certified GHCR pair; encrypted
DB/media/permission checkpoint and independent restore; same P2 journal, history and
media validation; volume and rollback checks; recovery/ingress hold; immutable image
deployment and actual digest verification; private QA; only then prospective COD flags.
Do not migrate LIVE, reset data or enable the old image using configuration alone.

Customer places a COD order and pays cash personally. Seller prepares and acknowledges
actual advance receipt. Admin assigns the Driver. Driver submits genuine GPS, photos,
OTP and cash evidence. Financial Admin verifies actual evidence before recording DIRECT
settlement. The agent never creates or performs real money transactions on Owner's behalf.
PayOS, Public Wallet and external financial decisions remain separately blocked.

## Open gates and limits

- Hosted CI, fresh vulnerability policy, GHCR post-pull and LIVE cutover are required;
  LOCAL acceptance does not grant production artifact certification.
- Railway metadata authentication must be available again before fresh pre-push safety
  and cutover checks. Prior direct metadata and Owner attestations remain distinct.
- #4–#6 external evidence and obligations remain REVIEW_REQUIRED; no fictitious
  receipts, balance correction, deletion or automatic historical cancellation.
- Existing accepted Vite large-bundle warning, Python hash graph, APK floors and legacy
  CA-installer debt remain OPEN. No new ignore or severity exception is introduced.
- Automated browser emulation does not certify Android/iPhone hardware or real money.
- Independent read-only review identified partial handoff settlement, zero-goods
  shipment, quote/checkout restrictions, return inspection and stock-proof plumbing.
  Final local source/evidence review found no remaining known P1/P2 in that delta;
  actual stock readbacks and positive/negative regression support those fixes.
  This does not certify future hosted images, Railway or real money operation.
