# M1-R11 — Go scan failure diagnostics remediation

Ngày 06/12/2026 ICT. **LOCAL diagnostics/regression: PASS trong phạm vi dưới đây. M1 hosted/GHCR: BLOCKED. Nguyên nhân hosted Go source failure: UNKNOWN.** Không push, dispatch/rerun CI, publish, đổi ruleset hoặc truy cập Railway/DB LIVE.

## Source và bằng chứng bất biến

- Baseline: `c0b55c84991f9bdcf0ea4a0d2668583f8893641f`; hosted failure giữ nguyên [47631393540 attempt1/job146032843059](https://github.com/phucd3/AI-FLOWER/actions/runs/47631393540/job/146032843059).
- Nhánh LOCAL riêng `codex/m1-r11-go-diagnostics`, worktree `C:/Users/Admin/.codex/worktrees/m1-r11-go-diagnostics/AI-FLOWER`. Full SHA sau commit và trạng thái cuối được đóng trong [candidate.json](C:/AI-FLOWER.tmp/w07-m1-r11/candidate.json); SHA không được tự nhúng vào chính commit chứa báo cáo này.
- Evidence ngoài Git: [C:/AI-FLOWER.tmp/w07-m1-r11](C:/AI-FLOWER.tmp/w07-m1-r11). Patch đầy đủ từ c0b55: `review.patch`; stat/file list: `diff-stat.txt`, `changed-files.txt`; hash manifest: `FINAL_EVIDENCE_SHA256.json`.
- Trước sửa: **236/236** file hosted lịch sử của run47621777337 và **88/88** file/báo cáo của lượt M1 thất bại khớp manifest. Không ghi đè logs/artifacts cũ. `evidence-preservation-before.json` và kiểm tra cuối giữ riêng scope cũ/mới.
- Remote hotfix vẫn c0b55; staging vẫn registration commit `9b63e6b323da88e1b4b4ea216cb2327d5ca720b8`. Ruleset **28860204 active**, không bypass; read-only GraphQL xác minh `updateAllowsFetchAndMerge=false`. Không gỡ/sửa ruleset.

## Finding đã xác nhận, nguyên nhân và bản sửa

### R11-F01 / P2 — wrapper làm mất exit gốc

Baseline shell với provisioning/scanner fixture trả42 ghi `go-source.exit=42` nhưng exit1 và chỉ in thông báo chung. Reproduction chạy nguyên baseline shell, chuẩn hóa LF như checkout Ubuntu; đây là **LOCAL simulated diagnostics failure**, không phải tái hiện hosted scanner failure.

Bản sửa ghi riêng Docker CLI exit, process exit quan sát từ State, signal, timeout và OOM indicator, giữ exit không-zero khi kết thúc. Docker create/start/inspect/remove là các thao tác riêng. `Created` chưa bắt đầu không có process exit; attach125 sau process0 được ghi là lỗi transport. Không gán nonzero thành CVE, không gán137 thành OOM.

### R11-F02 / P1 release-evidence — sanitized artifact thiếu Go

Baseline `w07_diagnostics.py` chỉ tổng hợp Trivy; fixture source thất bại tạo reports=[] mà không có actual exit. Bản sửa bổ sung envelope **DIAGNOSTIC_ONLY**: context/revision/run/attempt, stage/status, thời điểm/duration, selected frontend identity, immutable builder daemon ID, source-lock/binary/tool/DB hashes và DB timestamp, cấu hình tài nguyên, exit/lifecycle/signal/timeout/OOM, cleanup status, report validity/counts/advisory IDs và missing/context/image errors.

Provenance được thu dần sau build, tool, DB và extraction, không chờ source scan thành công. Stage hủy được ghi bền trước kill/wait/inspect/cleanup. Stderr giữ tối đa64KiB cộng1byte sentinel phát hiện vượt ngưỡng, nằm trong private work và bị xóa khi cleanup, **không nằm trong cây evidence được archive/upload**. Không export toàn bộ inspect, môi trường, exception text, trace, source hoặc stderr.

Chỉ giữ byte count/truncation và enum của stderr (none/unclassified hoặc message indicator về permission/read-only/disk/toolchain/memory). Message indicator không chứng minh root cause hay OOM; unknown stderr không được tự xem là warning vô hại. Các enum này là diagnostics, không thay policy chứng nhận.

### R11-F03 / P1 release-evidence — failure path không upload được thông tin Go

Hosted step Upload certification evidence thực tế SKIPPED sau Go failure. Giữ nguyên điều kiện success-only của certification/archives; không chuyển toàn bộ dữ liệu sang always(). Chỉ **Produce/Upload sanitized pre diagnostics** dùng always(), với duy nhất file `w07-diagnostic-pre.json`. Registry evidence vẫn riêng và registry cần certification thành công.

Generation lỗi có fallback tối thiểu DIAGNOSTIC_ONLY/generation_error và exit1; xóa output stale trước tạo. Upload thiếu file vẫn error. Không có continue-on-error mới hoặc quyền ghi mới. Soft cancellation được best-effort; hard kill/mất runner/Python/checkout hỏng có thể không tạo/upload được artifact và phải ghi thiếu evidence, không PASS.

## Parser và tính đúng của evidence

Parser dùng JSONDecoder cho stream các object JSON pretty-printed nối tiếp. Giới hạn16MiB/report,1MiB/record UTF-8,4096records,256advisory IDs; fixed-path regular-file reads có kiểm link/type/size/identity. Singleton/key/finding lặp, unexpected record, malformed/truncated/oversized, ID không hợp lệ và provenance/mode sai đều không biến thành zero findings. Parse lỗi trả finding_count=null; malformed so với truncated không thể luôn phân biệt nên truncation có thể unknown.

Chỉ export ID dạng GO-yyyy-nnnn hợp lệ và giá trị enum/numeric/hash/timestamp đã kiểm. Không copy mô tả OSV, progress message, module paths, trace, source snippets hoặc dữ liệu canary. Report VALID là hợp lệ cấu trúc, không chứng minh scan hoàn tất. Count là **OBSERVED_RECORDS_ONLY**; source thất bại với prefix config+SBOM vẫn scan_completion=UNKNOWN. DB binding có MATCH/MISMATCH/UNKNOWN.

**R11-Q06 / P2 — lỗi parser trung gian được scanner thật phát hiện:** govulncheck v1.10.0 thực sự phát361 OSV records,329 advisory bodies duy nhất và32 bản lặp giống hệt trên mỗi mode. Parser ban đầu bác toàn bộ duplicate OSV nên đánh dấu báo cáo thật INVALID. Giữ output trước tại `actual-and-samples.json`; sửa để đếm bản giống hệt, bác cùng ID khác nội dung và duplicate singleton/finding. Regression mới chứng minh cả hai hướng. Không thay expected để bỏ CVE: OSV inventory không phải finding; policy chứng nhận hiện có vẫn bác mọi finding và không đổi byte nào.

## Các lỗi review trung gian đã sửa

- **R11-Q01/P1:** stderr chưa lọc từng nằm dưới evidence root, có thể đi theo success archive. Đã chuyển sang private work; test duyệt toàn bộ cây upload không thấy stderr/canary.
- **R11-Q02/P2:** Docker attach lỗi trước start từng bị gọi là scanner failure/process0. Đã thu lifecycle/process_started, process exit null trước start, phân biệt attach125/process0 và actual nonzero.
- **R11-Q03/P2:** cleanup thất bại từng bị che khi create nonzero hoặc ghi đè lỗi scan. Ghi độc lập cleanup_status/cleanup_exit, giữ lỗi gốc; chỉ ABSENT_CONFIRMED khi exact-name Docker listing thành công và rỗng; unknown/failed cleanup không thể có stage SUCCESS.
- **R11-Q04/P2:** init gặp evidence stale từng có thể bị EXIT finish sửa state cũ. Chỉ finalize khi init thành công; cleanup trước finish; giữ nguyên failed exit và bytes cũ. Signal persistence được kiểm trước bước cleanup.
- **R11-Q05/P2:** prefix báo cáo hợp lệ với process fail không có nghĩa complete0finding; đã tách validity, observed counts, completion và DB binding.

Review trước sửa là source review độc lập; các regression sau sửa kiểm hành vi parser/helper/shell thật hoặc subprocess fault fixture, không chỉ comment/string tồn tại. Không tuyên bố từng review finding đã tái hiện trên hosted.

## Mandatory regression matrix

Các case dưới đây nằm trong hai file test mới, ngoài64 workflow tests cũ không thay đổi:

1. Source success — `test_source_pretty_stream_success`, telemetry source execution success.
2. Binary success — `test_binary_pretty_stream_success`, binary argument/state path.
3. Nonzero có finding — actual helper exit42 + advisory extraction + sourceFAILED/binaryNOT_RUN.
4. Nonzero không finding — SCANNER_NONZERO, observed0 không thành scan complete.
5. Docker invocation failure —125, không giả process result.
6. Signal — subprocess POSIX thật và durable handler trước cleanup.
7. Timeout — subprocess thật với controlled deadline và injected stage timeout; production scanner không được tăng/đổi deadline.
8. OOM indicator — selected-state fixture và container thật64MiB bị OOM, State.OOMKilled=true.
9. Exit137 không OOM — container thật sys.exit137, State.OOMKilled=false.
10–11. Missing/empty report — INVALID, finding_count=null.
12–13. Malformed/truncated JSON stream — INVALID/unknown completion, không xuất raw text.
14. Oversized file/record/count — bounded read và actual capped stdout drain.
15. Duplicate/unexpected — bác singleton/conflicting OSV/finding; đếm identical OSV theo actual stream.
16. Advisory ID không hợp lệ — không export input, không báo0.
17. Secret/PII canary — không có trong sanitized JSON hoặc recursive success upload tree.
18. Foreign context — CONTEXT_MISMATCH.
19. Wrong image — IMAGE_IDENTITY_MISMATCH.
20. SourceFAIL/binaryNOT_RUN — thứ tự thực thi không cho bỏ qua source.
21. Generation failure — stale report bị bỏ, minimal fallback/exit1.
22. Upload contract — execute summarizer rồi chọn đúng một file theo workflow path cho success/failure/skipped/cancelled/timeout; không chạy certified archive khi fail. Đây là mô hình LOCAL của subset expression, không phải hosted Actions.
23. Success certification — toàn64test cũ và verify_pair fixture hợp lệ tiếp tục PASS.
24. Publish blocked — nonzero/missing/malformed Go và prerequisite failure vẫn bị certification gate bác; registry dependency/condition không bị nới.

Các ca bổ sung bao gồm cleanup failure, stale init, context/types/digests, FIFO/symlink, signal cleanup, transport/process mismatch, private stderr, provenance trước lỗi binary và DB timestamp mismatch.

## Kết quả kiểm thử thực tế

- Baseline Linux Python3.12: **64/64 PASS** trước sửa.
- Cuối: Linux normal và `python -O`: **107/107 PASS mỗi lượt**, không skip.
- Native Windows Python3.14.7, normal và `-O`: **107 run,104 PASS,3 skip mỗi lượt**. Ba case POSIX-specific là FIFO/symlink privilege, POSIX process signal và Bash shell integration; cả ba chạy PASS trên Linux. Windows dùng bản sao source disposable, environment allowlist không credential và timeout120s; **không tuyên bố đây là OS-enforced network sandbox**.
- Actionlint1.7.7, ShellCheck0.11.0, `bash -n`, Python AST syntax và `git diff --check`: PASS. Tool archives kiểm checksum upstream; không sửa rule/threshold/ignore. Logs giữ riêng mọi lần lỗi tooling.
- Trước/sau shell reproduction:42→1 ở baseline, **42→42** sau sửa; sourceFAILED, binaryNOT_RUN, không `go-evidence.json`, không canary sanitized, không thư mục temp còn lại.
- Controlled actual OOM/explicit137 processes đều exit137 nhưng indicator lần lượt true/false; chỉ là fault fixture LOCAL.
- Gitleaks source scan exit1 với đúng **2 baseline false-positive locations**: example config và placeholder trong Commercial pilot doc, không finding mới ở delta. Không ignore. Giữ riêng lịch sử **source2/raw-history3/current-policy0** đã được Owner đối chiếu; không gọi đó là một scan mới hoặc xóa raw3. Hosted secret scan/publish phải chạy lại sau approval SHA.

Lệnh chính (dùng wrappers/harness ngoài Git để thiết lập network=none/read-only/cap-drop/resource bounds trên Linux):

```text
python -B -m unittest discover -s .github/scripts/tests -v
python -O -B -m unittest discover -s .github/scripts/tests -v
actionlint .github/workflows/checkout-address-release-regression.yml
shellcheck .github/scripts/w07_go_scan.sh
bash -n .github/scripts/w07_go_scan.sh
git diff --check
```

Logs/harness cuối: `unit-linux-handoff.log` (normal và -O), `unit-windows-*-handoff.log`, `windows_units.py`, `lint-handoff.log`, `before_diagnostics_repro.py`, `after_diagnostics_repro.py`; các lượt trước vẫn giữ riêng. Các assertions quan trọng không dựa vào Python assert có thể tắt bởi -O.

## LOCAL actual Go scan — không phải hosted recovery hoặc image certification

Một lượt thật mỗi mode, không retry: pinned govulncheckv1.10.0/Go1.27.4 trên source/binary Caddy đã pin, Docker offline/read-only/cap-drop, CPU2/RAM1500MiB/PIDs180; cache tmpfs512MiB, file bound64MiB, parent deadline180s chỉ cho diễn tập này. Production scanner vẫn không có per-process timeout mới, job65phút không đổi. Không tăng giới hạn để làm scan PASS.

- Source: exit0, State exit0/OOM=false, khoảng10.582s; binary: exit0, State exit0/OOM=false, khoảng18.238s. Strict Go policy hiện có xác minh **162 modules**,0 finding records cả hai mode. Đây không phải tuyên bố không có mọi vulnerability.
- Caddy binary SHA-256: `8a110cbac478ea547328c1942dc69f99176ef38dca5e97d1fe82aaee14801f49`.
- DB tải mới từ upstream, modified `2026-12-04T21:12:45Z`, archive SHA-256 `2852263518bdd713669e9933f20b63e6574d361ef7849c77df4038d806bdbe80`, metadata SHA-256 `221afcad677012a3f68ac331ec309dc9d1fe847647c6acf938c5680988e7da84`.
- Actual IDs, scanner hash, source-lock hashes, resource state, report hashes và timestamps: `real-go/actual-run.json`, `real-go/database-provenance.json`, `actual-and-samples-handoff.json` (parser cuối); output parser trước/sau vẫn giữ riêng. Sample success/failure có nhãn **SYNTHETIC / DIAGNOSTIC_ONLY**, không chứng nhận image.
- DB/source/binary trên LOCAL không được ràng buộc ngược với raw bytes bị mất của run47631393540. Không tuyên bố hosted failure là false positive hoặc đã tìm nguyên nhân.

## Invariants và file thay đổi

Chỉ CI diagnostics/orchestration, hai file regression, workflow failure path, audit và báo cáo này:

1. `.github/scripts/w07_go_scan.sh`
2. `.github/scripts/w07_go_run.py`
3. `.github/scripts/w07_go_diagnostics.py`
4. `.github/scripts/w07_diagnostics.py`
5. `.github/scripts/tests/test_w07_go_diagnostics.py`
6. `.github/scripts/tests/test_w07_go_workflow.py`
7. `.github/workflows/checkout-address-release-regression.yml`
8. `BUSINESS_LOGIC_AUDIT.md`
9. `docs/W07_M1_R11_GO_SCAN_DIAGNOSTICS.md`

Backend/frontend ứng dụng, Dockerfiles/dockerignore, Caddy locks, SQL/migration, registry script và `w07_certification.py`/verify_pair/w07_go_record.py giữ nguyên. Backend subtree **6e752af99d8a0fbf15914f696a2e09727efa5ba7**, frontend **685665c585b8f07e1425fa30b78678ddc07b8b76**. Không rebuild runtime pair hoặc tái dùng image LOCAL cũ để chứng nhận candidate.

Master Plan gốc chỉ append phụ lục R11 trong phạm vi Owner duyệt; prefix trước đó nguyên byte. Phụ lục nằm ngoài Git hotfix và có patch riêng để Owner review. W08 và root source/index changes không bị ghi đè.

## Warning, giới hạn và Final Critical Review

- HCI-W01, bundle/performance, Python dependency hash graph, APK floors, legacy CA và volume ownership/rollback vẫn OPEN; không thêm miễn trừ.
- Lint ở container PIDs60 từng báo fork/thread unavailable; lỗi được lưu và không coi PASS. CPU affinity0,1 giới hạn NumCPU của tool trong cùng quota/memory/PIDs, sau đó đầy đủ Actionlint/ShellCheck PASS. GOMAXPROCS một mình không đủ; thử GHC -N1 bị tool non-threaded bác và không dùng ở lượt cuối. Đây là lỗi tooling LOCAL, không là nguyên nhân Go hosted.
- Actionlint binary upstream1.7.7 có Go1.23.4 build info; chỉ dùng tool offline/read-only, không nằm trong runtime application, không tuyên bố security certification cho lint tool.
- Black25.1 CLI qua stdin trên Windows không thể spawn worker từ `<stdin>`; lượt đó không format file. Đã dùng API tuần tự có AST-equivalence check, sau đó chạy lại regression; không thay dependency ứng dụng hoặc cấu hình CI.
- Git autocrlf cảnh báo LF→CRLF cho Markdown mới khi stage. Không normalize file khác; đây không phải script thực thi và không thay Docker context. Source hashes được phân biệt Git blob LF-canonical với bytes worktree khi cần.
- Không có Ruflo/ToolSearch tool trong catalog phiên này; không tuyên bố đã dùng. Independent reviewer riêng thực sự được sử dụng theo Owner/AGENTS.
- Nhánh remote hotfix vẫn bị freeze tại c0b55; approval SHA LOCAL mới không tự cấp quyền sửa ruleset hoặc cập nhật ref đã khóa. Phương án ref/freeze cho hosted certification mới cần được Owner duyệt riêng; R11 không đổi trigger hoặc registration.
- Independent reviewer `final_critical_review` rà source/diff và các sửa Q01–Q06, không sửa file hoặc gọi hệ thống ngoài. Review report/evidence cuối lưu `independent-final-review.txt`; không gọi review source là rerun test.

**Điểm dừng:** bàn giao full SHA LOCAL/patch cho Owner duyệt. Hosted scanner root cause vẫn UNKNOWN; M1 vẫn BLOCKED tới khi candidate mới được duyệt, hosted certification và GHCR post-pull thực sự đạt. Không tự push, rerun/dispatch, publish hoặc sửa ruleset. Giữ W07 Demo Read-Only, P2 14/14 và #4–#6 REVIEW_REQUIRED; Public Wallet NO-GO, LEGAL/PAYMENT-PROVIDER BLOCKED.

## Tiếp nối theo URGENT FINAL PRODUCTION RELEASE — R11-Q07

Owner đã thay stop gate cũ bằng phê duyệt thực hiện liên tục remediation, commit, CI/GHCR và cutover khi đủ backup/rollback/security gates. Không cần duyệt lại từng SHA; không mở tiền thật hoặc migration chưa được phép. Các kết quả và quyền ở phần trên là lịch sử của 30bbf09.

R11-Q07 xác nhận trên đúng blob073d38e9595b240f837f63fd90151a7c0a52dc8b: thread.start nằm ngoài try/finally của subprocess. Fault ở reader đầu/reader thứ hai để child còn chạy/pipe mở; execute ghi IN_PROGRESS. Sửa để reader construction/start thuộc cùng lifecycle sở hữu Popen; failure reaps child, join chỉ reader đã start, đóng hai pipe unbuffered và phân loại CAPTURE_ERROR. Không đổi policy, Caddy, Docker contexts hoặc hạn tài nguyên.

Reproduction trước bằng Git blob thật: control42 đạt; các fault có lỗi mong đợi và được harness dọn. Sau sửa Linux110/110 normal và -O, Windows107/110 với3ca POSIX đã chạy trên Linux, Actionlint/ShellCheck đạt. Reviewer độc lập chỉ rà đúng Q07, không mở thêm audit giả định. Evidence mới ở `C:/AI-FLOWER.tmp/urgent-release/`; SHA/CI/digest và vận hành chỉ được ghi nhận theo kết quả thực tế tại đây, không dùng LOCAL PASS thay hosted hay registry certification.
