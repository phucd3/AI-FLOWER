# W07 COD qualification — held refund dispatch prerequisite

This is LOCAL/TEST work on `codex/w07-cod-qualification-test`, based on
`20658fc7d28ad3b00df4e6b3da47315158aa35ef`. The independently qualified
nonfinancial pipeline branch remains unchanged. Frozen W08 `5c3ae271` remains
unchanged. No LIVE configuration, data, migration or financial operation was made.

## Confirmed defect and correction

BL-136: assignment checked pending unfulfilled cancellation, but an already
issued offer could still be accepted or progressed through Admin override.
The live dispatcher could commit a route claim for the held parcel before the
assignment check. A shared FinancialCase predicate now excludes held candidates
before claim selection, blocks route preparation and blocks forward transitions.
The actual decision still uses the existing parent Order / Job locking contract.
It adds no schema or financial policy change. The existing Seller Finance and
Financial Reconciliation flags must remain enabled; their dependency is preserved.

BL-137: independent review caught an overbroad first implementation that also
blocked release to SEARCHING_DRIVER and safety return to RETURN_PENDING.
Regression reproduced five failures. Forward progression is now distinguished
from offer release and safety return. Individual dispatch/search entry points
refuse restarting a held parcel, without blocking rejection, Admin release,
expiration of other offers or return-to-shop completion.

## Evidence

All new financial cases are explicitly synthetic PostgreSQL TEST records,
not copies or modifications of LIVE #6. A first invalid fixture omitted a
required evidence_ref; it is retained separately and is not a business failure.
With the corrected fixture, the baseline had five assertion failures and two
positive passes. The initial fix passed seven; expanded race/regression passed
33 but did not cover the release issue found independently. The release tests
then reproduced five failures and eight passes; final targeted run passed 13.
The actual parent-lock race confirms that acceptance waits for a concurrently
created refund hold and rejects after that transaction commits.

Final wider guarded PostgreSQL: 46 passes for dispatch, Demo and cash-handoff
checks; separate mock payOS PostgreSQL: 38 passes. These counts overlap the
13 targeted cases and must not be summed as independent coverage.
Photo count is mocked only for the anomalous held-job safety-return state-machine
case; the existing handoff tests exercise real synthetic photo bytes separately.
No live bank, payout, cash or provider operation was performed.

Final full Backend regression: 1,275 passes, 18 PostgreSQL-only skips and 54
subtests passed. The skipped cases were exercised in the separate guarded
PostgreSQL groups above; a SQLite pass is never treated as a PostgreSQL pass.
The same 46-case PostgreSQL group also passed under Python -O. Its one standard
PytestConfigWarning states that non-test assert statements are disabled by -O.
It is recorded without suppression. The new production guards use if/raise;
normal-mode PostgreSQL evidence is primary, and the outer harness independently
allocates network-none disposable clusters. Optimized mode alone is not proof
that unrelated assert-based validation remains effective. Source Gitleaks: zero
findings. No assertion, skip condition, financial-read budget or scanner policy
was weakened. No new image was built, scanned, published or deployed for this
source delta; image and registry certification remain NOT_RUN.

Existing Frontend/API-allowlist/Docker/SQL behavior is unchanged by this delta.
Previous Browser evidence covers the nonfinancial source checkpoint; it is not
certification of a newly built or published image containing this fix.

Independent review: `cod-refund-review.md` outside Git, bounded LOCAL PASS after
correction. The initial BLOCKED review and unsuccessful tests are retained.

## Open COD activation gates

COD is still NOT_QUALIFIED. This patch is not an immutable cohort fence. Before
opening it, new COD orders need Backend-established cohort provenance and a
transaction-level fence across all enabled Order/parcel/job/cash writers; legacy
#4–#6 must remain protected. Existing middleware still rejects checkout and all
fulfilment writes in operational mode. Worker and retention remain stopped.

Read-only review identified these additional paths for targeted qualification
(COD-Q01 cohort fence; COD-Q02 status/GPS side effects; COD-Q03 cancellation
workload locking; COD-Q04 Financial Admin/limit; COD-Q05 evidence commit cleanup).
These are source-review findings awaiting their own reproductions, not accepted
exceptions or claims of corrected business behavior:
Driver status can synchronously initiate dispatch; GPS writes may touch all
assigned jobs; cancellation workload updates require Driver-lock verification;
COD review needs explicit Financial Admin/limit qualification; evidence commit
failure may leave an orphan file. Receipt correction, financial decisions and
failed-return wallet refund routes stay outside the operational allowlist.
These findings are not silently waived or declared fixed by this patch.

Hosted clean build, fresh security evidence, immutable registry pair, encrypted
LIVE checkpoint/restore, data/media/rollback gates and private role QA remain
mandatory before any activation. No LIVE checkout, payOS, Public Wallet or
commercial GO is claimed. Current merchant/KYC/channel/webhook proof and wallet
legal/provider approval remain unresolved independently of COD qualification.
