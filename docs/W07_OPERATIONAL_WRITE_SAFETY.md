# W07 — Operational write isolation, 07/12/2026

Status: **LOCAL qualification only; COMMERCIAL PRODUCTION BLOCKED**. This change
does not open COD, payOS, wallet spending, dispatch or financial decisions. It
prepares an independently controlled nonfinancial surface so the unapproved
wallet and unresolved historical liabilities do not require disabling every
ordinary account/catalog operation. No LIVE configuration, data, migration,
deployment or external payment was changed during this work.

## Source and activation contract

Branch `codex/w07-official-commerce-test`, based on certified deployed W07
`48d5498ff3df5349a726ddf55ff43a7a854d179c`. W08 candidate
`5c3ae271cd12bd046249486db6ef0aed5b784dc7` remains unchanged on its own worktree.
No SQL, migration manifest, Dockerfile, Caddyfile, dependency manifest or lockfile
is changed. A new build and registry certification are still required for this
application delta; old image evidence cannot certify new code.

`COMMERCIAL_OPERATIONAL_GUARD_ENABLED` defaults false. When true it is valid
only in Commercial and rejects configuration enabling checkout, public
checkout, payOS collection/reconciliation/payout or Customer/Seller funding.
It is independent from Recovery Mode and Demo Read-Only. Recovery stays highest.
Keep `SELLER_FINANCE_ENABLED` and `FINANCIAL_RECONCILIATION_ENABLED` for read
projections and the existing pending-cancellation protection. They do not
enable financial decisions through this guard.

The explicit method/path allowlist admits ordinary account/session/address,
cart/wishlist, shop/catalog, independent inventory, approved AI/chat and CRM
support handlers. Original RBAC, ownership, validation, CSRF and rate limits
remain authoritative. Unknown mutations fail closed. HTTP reads use the
existing request-scoped PostgreSQL READ ONLY transaction, except the reviewed
OAuth callback and shop-code allocator. Financial Admin payOS lookup remains a
read-only POST. Operational reads use REPEATABLE READ READ ONLY; the Seller
ledger diagnostic skips its incompatible row write lock only in this branch.
The default audit continues locking as before. Tracking WebSockets are refused; dispatch and retention worker
entry points remain stopped. This temporary retention pause is an operational
limit, not a permanent retention design.

Customer wallet mutators are additionally denied at service entry. Callback
returns 503 with Retry-After rather than acknowledging unprocessed money. New
funding and financial decisions are closed independently from reading existing
receipts. Old pending funding links/QR are suppressed without changing their
status, receipt, amount or internal lookup reference. A previously saved
external link cannot be revoked merely by hiding it in the application.

Frontend shares one storefront-mode request. Financial controls fail closed
during loading, network failure, malformed capabilities and Demo/guarded mode.
Recorded history and Financial Admin lookup stay readable. No routine action
reports financial success after a rejected request. The operational notice
explicitly says ordering/delivery/finance are not yet open; it is not a claim of
official commercial readiness. Small-screen Seller navigation/KPI/recommendation
layout fixes preserve the Commercial design and eliminate measured overlap.

## Actual local evidence

Evidence directory outside Git:
`C:/AI-FLOWER.tmp/official-production-20261207/`. It contains private synthetic
fixture metadata and must not be published wholesale.

- Full Backend: **1,263 PASS, 17 PostgreSQL-only SKIP, 54 subtests PASS** in
  `backend-regression-final.log`. Guard-related unit suite: **11 PASS**,
  also under Python `-O`, using the deployed runtime dependencies and a
  read-only source mount. The additional general test-runner dependencies were
  installed into a separate disposable test image, not a release runtime.
- The skipped PostgreSQL cases were actually exercised in separate PostgreSQL
  16.16 fixtures: dispatch/Demo **25 PASS**, payOS **38 PASS**, **no skips**.
  `guarded-pg-results.json`, `pg-dispatch.log`, `pg-payos.log`. Network NONE,
  no host ports, mock provider, explicit disposable fixture sentinels.
- `operational_launch_rehearsal.py`: real FastAPI HTTP, real cookie
  login/logout for Customer/Seller/Driver/Financial Admin, PostgreSQL P2 clone,
  no internal API mocks. Positive Customer balance 42,000 VND, linked
  synthetic receipt and PENDING refund present. Cart/auth-profile/role/address,
  CRM Customer/Admin, Financial Admin recorded-funding lookup and negative
  direct financial/fulfilment API checks passed. Ten protected financial,
  order, job and inventory table hashes stayed equal across that suite.
- Actual unexpired PENDING Customer and Seller funding fixtures: API preserved
  status and amount, suppressed external link/QR. The new unit assertion
  **failed before the fix** (`pending-link-before.log`) and passed after
  (`pending-link-after.log`). No real payment link was created.
- `operational_inventory_rehearsal.py`: real supplier save, new lot receipt,
  COUNT_OUT and duplicate request replay. **86 combined checks PASS**; one new
  TEST lot and exactly two movements, all pre-existing lot rows and financial
  history unchanged. The blanket legacy batch-waste writer is excluded.
- `readonly-sql-negative.log`: an adversarial GET defined only in the TEST
  launcher attempted a wallet UPDATE. PostgreSQL rejected it; HTTP 403 and
  unchanged money/history hashes verified rollback. No diagnostic write route
  is added to the application.
- Frontend **99 PASS**, no skips; Commercial and Academic production builds
  passed. `npm audit`: **0 findings**. Existing large Vite map bundle warning
  remains OPEN; no warning threshold was increased. Fixture operator data is
  TEST-only, not a deployment configuration.
- Playwright on private TEST HTTPS: four roles at 1440px and 360px, eight
  cases, no page errors or document horizontal overflow. Seller menu/KPI
  geometry checked; finance forms disabled; old funding links/check buttons
  and automatic reconciliation absent on explicit Customer/Seller provider-
  return URLs with synthetic pending IDs and a visible PENDING region. Admin
  ledger read results were checked in the Browser. Network failure of storefront-mode
  retained disabled financial controls. Only expected pre-login `/auth/me`
  401 responses remained in the successful acceptance. One repeated stress
  attempt correctly hit the existing 30/minute financial-read budget (429);
  its failure is retained and the final two viewport runs are paced across
  normal windows, without raising or disabling limits. Screenshots and `browser/results.json` outside Git.
  This uses a local TEST CA with browser certificate bypass, not production
  TLS certification or real Android/iOS acceptance.

Unit command in the dedicated non-root/network-isolated test container:
`python -B -m pytest -q -rs -p no:cacheprovider tests/test_*.py` (file arguments
expanded before invoking pytest). Integration collection guard was not removed
or bypassed: PostgreSQL-specific targets used their own explicit fixture guards.
Initial local collection failed because the disposable runner lacked generated
TEST JWT/OTP secrets; the runner was corrected before the successful full run.
An overbroad `pytest tests` invocation was correctly refused by the integration
guard. These infrastructure failures are retained in evidence, not reported PASS.

## LIVE and provider observations — read-only

At 23:01 ICT, fresh guarded Unix-socket SQL verified LIVE provenance, PostgreSQL
16.16, system identifier and P2 journal 14 entries. Migrator NOLOGIN and zero
sessions. #4/#5 retain delivered history; #6 remains READY with APPLIED payOS
receipt 292,000 VND, refund PENDING and cancel_unfulfilled=true. Two existing
positive Customer wallets total 97,600 VND; their provenance is not assumed
approved for spending. Owner states cash/advance #4/#5 and external refund #6
are not fully verified: **REVIEW_REQUIRED**, no status/balance edits performed.

Existing #6 payOS collection GET returned PAID 292,000 VND, verified signature,
matching payment link and bank reference. This is not bank-statement or refund
confirmation. Current KYC and webhook registration are not exposed by that
GET. The documented `/confirm-webhook` API changes registration and sends a
sample; it was not called as a read-only inspection. Dashboard Computer Use
was blocked because URL policy enforcement is unsupported for the current
Windows browser; no browser workaround was attempted. Official API reference:
https://payos.vn/docs/api/ . No payOS connector is currently available.

At 23:01:50 ICT the narrow LIVE aggregate query found no PENDING/UNKNOWN order
attempts or PENDING/UNKNOWN/REVIEW wallet fundings. This is an observation at
one snapshot, not a guarantee about bank events or future callbacks. No full
PREP-01 replay was performed.

## Remaining release gates

1. Image certification BLOCKED: official Go vulnerability index embedded
   modified time is 04/12/2026 21:12:45 UTC. At 23:02 ICT age **66.833 hours**
   exceeds 48 hours. No CI dispatch, fake timestamp, ignore or policy exception.
   Existing every-30-minute LOCAL checker remains ACTIVE. W08's exact approved
   SHA stays frozen; it must not later replace these guards without parity
   qualification.
2. Independent review found the pending-link issue and the fail-open UI state.
   They now have before/after regression. A further independent reviewer completed source/evidence review of the
   corrected output/decision/ledger-read delta and explicit Browser provider-
   return paths: bounded LOCAL review PASS, final-delta-review.md outside Git.
   This is not hosted CI, image or LIVE release certification.
3. Hosted CI remains NOT_RUN. The local pipeline delta now admits only the
   exact operational branch alongside the existing hotfix branch, preserves
   every required gate and manual Owner publication, and tests the operational
   flag against the exact bound pair before scanning/sealing. No push, registry
   publication or new certified image digest has occurred.
4. COD still requires a qualified closed cash/advance/review/return lifecycle,
   concurrent assignment/acceptance checks under transaction locks and a
   service-level fence excluding unresolved historical parcels. An earlier
   unaccepted COD draft is retained outside Git; it is not this release.
5. Current merchant/KYC/webhook proof is missing for payOS activation. Keep
   payOS closed independently; do not infer provider approval from one payment.
   Public Wallet remains LEGAL/PAYMENT-PROVIDER BLOCKED.
6. Before any LIVE activation: certified immutable pair, fresh encrypted
   checkpoint and restore, protected-history/media/stock comparison, safe
   rollback, actual flags/digests and private role smoke. No maintenance was
   started while certification remains blocked.

No official-commercial GO, COD GO, payOS GO or Public Wallet GO is claimed.
W07 LIVE remains stable at the certified pair in Demo Read-Only. The Owner's
commercial objective remains active; these are actual release blockers, not
requests for repeated approval of routine fixes.


## Final review and diagnostic disposition

Independent reviewer `final_critical_review` completed the bounded final review
with current Browser output at 16:14:06 UTC and the 77-check PostgreSQL/HTTP
report. No additional source finding remained in that reviewed delta. An earlier
reviewer's quota interruption is retained in the history; it did not become an
unperformed PASS. Retention pause, existing 30/min financial-read budget, missing
hosted certification, COD lifecycle and merchant proof stay open as listed above.

A failed local Playwright Node API probe used the Node resolver instead of the
Browser host mapping and printed a synthetic TEST session in its transient error.
Subsequent real TEST logins rotated that session; no LIVE session was involved.
The launcher now fetches through the Browser and exports only sanitized error
kind/step, never the original request error/header. No cookie, token or password
is included in repository artifacts or screenshots. Failed TEST infrastructure
runs are distinguished from business assertions; successful evidence is retained
separately. No assertion or rate-limit policy was weakened to achieve PASS.


## Pipeline readiness delta, 08/12/2026 ICT

Checkpoint `codex/w07-operations-qualified-003c094` preserves the independently
reviewed application commit. Subsequent changes are CI/release tooling, disposable
fixtures and Browser tests only; application, dependencies, Dockerfiles and SQL
remain byte-identical to that checkpoint.

The exact branch `codex/w07-official-commerce-test` inherits the existing Final
RC gates and opts into the populated-baseline rehearsal with Final RC settings.
That rehearsal has no continue-on-error. The OS scan fails the job on this
branch as on the hotfix; previous OS scan behavior on other branches is retained.
The certification job installs its own lockfile/Chromium dependencies and pulls
an immutable PostgreSQL fixture, rather than relying on another runner's state.
Operational acceptance runs after binding the Backend/Frontend daemon IDs and
before scan/seal. It uses those same image IDs, a fresh TEST-only P2 database,
positive Customer balance/receipt, pending refund, Customer/Seller pending links,
actual four-role HTTP and HTTPS Browser, independent inventory writes and replay.
Media placeholders are generated on the newly allocated mounted TEST volume;
this seed is not a public/private media byte certification. That remains part of
the existing mandatory runtime/health/ingress contract. Driver Browser scope is
dashboard smoke, not acceptance of dispatch or money movement.

Publication remains default false and requires manual Owner event, exact repo,
actor, approved flag, successful prerequisite jobs and unchanged post-pull
certification. No paid service, deployment hook, Railway mutation or migration
LIVE is introduced. Sanitized diagnostics now retain the operational step's
actual outcome. Workflow contracts passed 112 tests on Linux (normal and -O,
no skips); Windows reports 109 passes plus three POSIX/Bash privilege-specific
skips covered by Linux. Actionlint with ShellCheck passed. These are LOCAL
results, never a hosted Actions or GHCR PASS.

Independent source review identified and corrected fresh-runner npm/Chromium
and PostgreSQL prerequisites and the seed's missing media mount. Detailed local
pipeline evidence is kept outside Git with the original application evidence.
The bounded full-stack acceptance is paced across the unchanged financial-read
budget to isolate deliberate network failure from rapid reload rate limiting.
Failed 429 attempts are retained; no server budget was raised or disabled.


The final LOCAL clean-fixture operational run completed successfully: PostgreSQL
P2 up/down/up, pre-deploy schema/ACL denial, real private-role startup, 75 HTTP
checks, 89 combined inventory checks, and eight four-role Browser cases. Browser
asserts no unexpected HTTP >=400 response (the initial auth/me 401 is expected),
no page error, no overflow and no automatic funding reconciliation. The deliberate
mode outage keeps financial forms disabled. Test-image layers were explicitly
labelled LOCAL/UNCERTIFIED; they are not the future hosted release artifacts.
Their result does not substitute for the new commit's hosted clean builds,
scanner freshness, sealed pair, GHCR post-pull or Railway runtime qualification.
