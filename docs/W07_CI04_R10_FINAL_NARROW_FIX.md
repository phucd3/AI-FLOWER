# W07 — Final narrow certification fix / CI04-R10

LOCAL/TEST ONLY, 06/12/2026. Branch codex/w07-security-hotfix. Baseline e818b70a7186e5b2911b56343060276c25157cdf. Image source remains adc42cc1022e228fc798db06dc0eb9b3708a9acd; this task changes certification tooling/tests/audit/docs only. Full handoff SHA, ancestry and clean status are stored after commit in C:/AI-FLOWER.tmp/w07-ci04-r10/final-metadata.json. No image rebuild, publish, push, deploy, migration or LIVE access.

## R10 result

PASS LOCAL for the narrow syntax/equality gate. The previous len-only condition accepted a common64-character z string, list64 and uppercase hex in all three profiles. None/integer caused TypeError rather than controlled ValueError. Before.log records5tests with3failed subcases and2errors. Tests for63/65characters and a differing valid hex in each stage were already rejected; no claim these previously failed.

The fix adds import re and requires isinstance(otp_hash,str) followed by re.fullmatch(r'[0-9a-f]{64}',otp_hash). Exact lowercase ASCII hex only; fullmatch rejects trailing newline. Short-circuit type guard rejects list/null/integer safely. Existing equality across legacy/candidate/rollback is preserved. No broad input parser refactor or contract loosening.

Negative coverage:64nonhex characters;64-element list;63/65characters;uppercase;trailingnewline;null;integer. Each bad value is substituted into the same row in every one of the three profiles, ensuring equality cannot hide malformed data. A valid lowercase64hex substituted separately in legacy/candidate/rollback is rejected by stage equality. After:targeted5PASS; all workflow64PASS on Windows/Linux, normal and Python-O (four runs). No test skipped or expected result weakened.

Digest scope review:otp_hash is the only locally defined digest field in the timezone row schema. Other digest-bearing fields are image identities inside backend/legacy objects, compared with the supplied observed subjects; the enclosing verify_pair uses independent inspect/export, revision/platform, canonical config digest, orderedDiffIDs, receipt hashes and sealed archive checks. No other len-only digest validation exists in this new validator. R10 does not alter those identity contracts.

Limit:format validity plus three-profile equality does not prove authenticity if someone fabricates the same syntactically valid lowercase digest in all profiles. The fixture computes real OTP digests in exact images; evidence collection/binding is separate from format validation. No secret or retained OTP is introduced, and this report does not claim the regex authenticates an arbitrary fully fabricated evidence set.

## Limited regression and certified evidence

Evidence root:C:/AI-FLOWER.tmp/w07-ci04-r10/.

- targeted-after.log:5PASS. before.log/.exit retained unchanged.
- unit-windows.log, unit-windows-optimized.log, unit-linux.log, unit-linux-optimized.log:64PASS each,0skip. Windows controller Python3.14, isolated Linux tool imagePython3.12; networknone/read-only/cap-dropALL/no-new-privileges/finite resource limits on Linux.
- real-evidence.log and real-evidence-optimized.log:validate_timezone and verify_pair both PASS on the existing certified directory C:/AI-FLOWER.tmp/w07-ci04-evidence/cert-r09-adc42cc1022e/. Docker image/context and GITHUB_SHA remain the certified sourceadc42cc; this is revalidation by current code, not a newly built release or a GitHub run.
- Existing actual Backend/Frontend image IDs, configs, sealed archives, scanner receipts and SBOM are unchanged. No scanner results or evidence files rewritten. certified-evidence-unchanged.json compares every existing certification file against the prior SHA-256 evidence manifest and confirms they are unchanged. HostedCI must build/scan/certify the future Owner-approved full SHA; no claim of hostedCI or registry certification here.
- Actionlint/ShellCheck NOT_RERUN:no workflow, shell or Dockerfile changes. Previous results remain evidence for unchanged files. git diff --check clean.

## Commit identity

Chain:adc42cc1022e228fc798db06dc0eb9b3708a9acd -> e818b70a7186e5b2911b56343060276c25157cdf -> current handoff SHA in final-metadata.json.

adc -> e818 is exactly two documentation files (+106/-0):W07_CI04_R09_TARGETED_REVIEW.md and superseded note in W07_CI04_RUNTIME_HARDENING.md. The new delta contains only timezone certification validator, its regression tests, BUSINESS_LOGIC_AUDIT.md and this requested report. No backend/,frontend/,application,Dockerfile,Caddyfile,SQL or business logic delta. Ancestry verified with git merge-base --is-ancestor; full step patches/stat and cumulative image-to-handoff diff exported outside Git. Two Docker context trees remain byte-for-byte identical to adc42cc in Git; no build required or attempted.

## Final Owner disposition — no new exception

All decisions below retain their prior status; no acceptance is inferred from silence or from tests passing. Owner fields are requests for explicit disposition, not approvals already granted. Raw Gitleaks history3 (exit1), existing-policy0 (exit0), and source2 (exit1) are separate scopes. The existing ignore file and every warning source are unchanged. No new ignore, severity reduction, Vite threshold change or supply-chain waiver.

The retained table references the ownership plan in [R09 section D](W07_CI04_R09_TARGETED_REVIEW.md#d-volumerollback--chỉ-kế-hoạch-chờ-duyệt); that separate plan remains unexecuted and requires Owner approval.

| ID/warning | Root cause và bằng chứng | Mức ảnh hưởng/blocker | Phương án | Quyết định Owner |
|---|---|---|---|---|
| R09 timezone | Dockerfile thêm TZ; old/regressed profiles/gate FAIL trước sửa | P1 release blocker đã sửa; cần new image certification | Gỡ override, mandatory cross-image gate | Duyệt SHA/image evidence mới trước push |
| Gitleaks source2 | Empty OTP template và Boolean Markdown; source log exit1 | Reviewed false positives; không phải exit0 | Đọc source, giữ redacted findings, không sửa ignore | Chấp thuận disposition; chưa tự miễn |
| Gitleaks raw history3 |213commits, không load repo ignore khi mount bare object store; ba fingerprint idempotency fixture/Boolean | Không credential thật; khác scope source2 | Đọc đúng3 commit/file/line; giữ raw redacted; rerun với nguyên .gitleaksignore đã tồn tại từa9de | Xem mapping; không thêm ignore |
| History policy0 | Cùng213commits +exact baseline ignore =>exit0; log/ignorehash | Không được báo raw history0 | Ghi rõ hai lượt khác policy, không tái dùng câu206/207commits0 thiếu context | Duyệt hồ sơ đối chiếu |
| Trivy cache ERROR fallback | Offline skip-check-update, cache policy chưa có; dùng embedded checks pin0.76.2; reportDS0002/0026thực thi | Không chứng minh online latest checks; coverage thực đã kiểm; warning giữ mở | Lưustderr/check inventory; muốn cập nhật checks cần chứng nhận lại | Chấp thuận dùng pinned embedded rules hoặc yêu cầu cập nhật |
| Vite map chunk >500kB | commercialMapFallback~1073.61kB, unchanged source; build logs trước | Nợ hiệu năng, chưa có Owner disposition, release review còn mở | Đo budget và code split ở nhiệm vụ riêng; không tăng threshold | Duyệt scope/budget hoặc yêu cầu sửa trước phát hành |
| Python hash graph | requirements transitive chưa khóa hash toàn graph; pip-audit --no-deps warning | Supply-chain debt; audit package không thay hermetic build, Owner gate mở | Lock/hash graph ở scope riêng, không đổi dependency ngoài R09 | Quyết định bắt buộc trước release |
| APK floors | Pinned base nhưng APK >= có thể thay phiên bản; inventory artifact lưu | Không cam kết bit-for-bit build tương lai | Chứng nhận byte image hiện tại; riêng artifact supply-chain plan | Chấp thuận contract hoặc yêu cầu pin snapshot |
| pip root BUILD | Installer chạy root rồi pip bị gỡ; runtime10001 | Không phải root runtime, không phải tự miễn lỗ hổng | Giữ minimal immutable runtime, scan actual packages | Xem evidence non-root; không tắt warning |
| legacy-certs flag | Build dùng CA system/pinned installer; giữ từ baseline | Technical debt/deprecation, không đổi TLS trong R09 | Có task đổi installer theo CA contract nếu cần | Duyệt scope riêng; không coi đã giải quyết |
| Go cache read-only fail trước | Compiler source scan cần writable disposable cache, networknone | Infrastructure explained, report sau exit0; không dùng report fail | Giữ failed evidence lịch sử; scanner cache writable riêng | Không yêu cầu nới runtime quyền |
| BusyBox nc143 | Transport cleanup sau complete HTTP frame, timeout2 | Chỉ accepted nếu bytes/status/process đủ; negative tests PASS | Giữ bounded parser/29 health; không dùng143 một mình | Review evidence; không đổi policy |
| LF/CRLF Python | Gitautocrlf, Python hiểu CRLF; shell có eol=lf riêng | Không runtime defect; warning được giữ | Kiểm checkout LF shell; không normalize repo | Xem evidence |
| WindowsCP1252 lần trước | In Unicode log; test chưa hoàn tất trước lỗi | Harness infrastructure, rerunUTF8exit0 cũ có lưu | Controllers mới explicit UTF8; không sửaassert | Không gọi lần lỗi PASS |
| Docker mất pipe/adapter fail lịch sử | Desktop chưa chạy/missing env/tag vsdigest/basename; guards từ chối | Không evidence release, incomplete report bị loại | Chỉ dùng fresh receipts/exit đủ; khôngprune/sửaLIVE | Không có miễn trừ scan |
| Test443-only unhealthy | Browser harness thay Caddyfile chỉ443, inheritedprobe8080không có | Giới hạn fixture, không phải prod dual8081 | Readiness HTTPS riêng, dedicated actual runtime health test | Không gọi Dockerhealthy cho fixture này |
| Volume ownership | Root750/private600 không thuộcUID10001 | Target deployment BLOCKED | Inventory/checkpoint/Owner plan dưới đây | Phê duyệt riêng; chưa có |
| Root rollback private media | OldrootcapdropALL không đọcUID10001private600 | Rollback BLOCKED nếu mapping không được kiểm | Giữ metadata mapping, restore/forward plan | Phê duyệt riêng; không tăngcapability tự động |
| HostedCI/GHCR/Railway | Không được phép chạy | NOT_RUN/BLOCKED | Sau Owner duyệt SHA/diff mới | Phê duyệt riêng |

Final status:local R10 regression/evidence PASS. Owner warning disposition, hostedCI/GHCR and actual Railway volume/rollback remain BLOCKED/NOT_RUN. Public Wallet money NO-GO and LEGAL/PAYMENT-PROVIDER BLOCKED remain effective.

## Independent critical review

Final read-only review by a separate reviewer PASS LOCAL: exact regex/type guard, malformed shared replacements, stage mismatch, before/after logs, all64-test runs and sealed evidence verification under the original image revision checked. Canonical formatting does not authenticate a commonly forged valid-format digest. No new finding in this narrow delta. Full evidence/ancestry/docs reviewed before handoff; no claim that scanner0 or this narrow validation proves the whole system defect-free.
