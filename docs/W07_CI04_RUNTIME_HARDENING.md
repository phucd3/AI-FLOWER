# W07 CI-04 — Runtime hardening & healthcheck certification

**Superseded for release by confirmed CI04-R09 timezone regression.** Các kết quả dưới đây là evidence lịch sử e0; xem W07_CI04_R09_TARGETED_REVIEW.md và certification mới. Không dùng PASS cũ để phát hành Backend e0.

06/12/2026, LOCAL/TEST ONLY. Nhánh codex/w07-security-hotfix. Baseline d90fba06d52b73cec6f31d99aca0f0bee66dadc4.

## Kết luận và danh tính

Runtime/image source: e0e9ca5af4a8f3e383f3739e57719f4bf790d582. Ba image build sạch bằng --no-cache, linux/amd64, source sạch khi build. Hồ sơ bàn giao cuối chỉ thêm tài liệu và sửa fixture CI (minimal BusyBox không có httpd, dùng nc sẵn có cho listener giả lập); không thay Backend/Frontend hoặc Docker build context sau SHA này. Full SHA bàn giao, git status, diff/stat và hash bằng chứng được ghi ngoài Git trong final-metadata.json sau commit. Không gọi SHA bàn giao là SHA đã build image.

**Image/runtime certification PASS LOCAL. Full-stack harness PASS, exit0 sau lượt UTF-8. Owner/push/publish/deployment gate BLOCKED.** Không có GitHub CI run mới, registry manifest digest mới hoặc xác minh Railway mới. Không push/publish/deploy/LIVE migration. Public Wallet tiền thật NO-GO; LEGAL/PAYMENT-PROVIDER BLOCKED. Không truy cập LIVE; không tái xác minh journal/media/hồ sơ LIVE #4–#6 trong nhiệm vụ này.

Bằng chứng duy nhất cho image cuối: C:/AI-FLOWER.tmp/w07-ci04-evidence/cert-e0e9ca5af4a8/. Context run_id=2026120604 là số tổng hợp LOCAL, không phải GitHub Actions run. Các image be64/7aae/3c và thư mục final cũ là lịch sử bị thay thế, không dùng cấp chứng nhận image cuối.

- backend: daemon ID sha256:79c5d1e029149efef0cd7454d795ea44f0452ca6aba0f21f19a07995b6430baa; OCI config sha256:331a1331345aa81da94990461793d1036209834ddc84409b3955b21b130a3fdb; 12 ordered DiffIDs; USER 10001:10001.
- frontend: daemon ID sha256:50ad687eae4d04d34d8a860787a5a723b77f054a881e3c82525415daf8364e10; OCI config sha256:9dcb7b6f0d1c5f162808d277d5d8b3644b56f1a9bd3fd0f1d622c1ef5094c586; 8 ordered DiffIDs; USER 10001:10001.
- academic: daemon ID sha256:6ba1ed45595e359d31e17d33a5e9b160a4ba59115c863d9cc6a6fcad13dc5206; OCI config sha256:045e8a7b232b856936cc73e3b08698b1d5c549fb30576e770e8e1bb99f82f701; 8 ordered DiffIDs; USER 10001:10001.

Không đồng nhất daemon ID với config digest. Registry digest: NOT_ISSUED (không publish). w07-image-bindings.json lưu inspect/export độc lập; w07-artifacts.json lưu sealed archive checksum. Hai archive Commercial đã load lại thành công và verify_pair thường/-O đạt. Academic archive được kiểm config/layer độc lập. Image layer bytes và revision được đối chiếu qua Trivy/SBOM/Go/runtime/P2/seal; không chỉ so tag.

## Thay đổi và lỗi tái hiện

Backend chạy UID/GID10001, giữ application/migrations/CA root-owned/readable, pip đã gỡ; không compiler, sudo, startup chown hay chmod777. Chỉ home và các thư mục media dự kiến được cấp quyền ghi. HOME riêng, zoneinfo Việt Nam, Python không ghi bytecode. Docker build context riêng allowlist40 SQL (28 P2 +12 bootstrap), manifest và health probe; loại wallet overlay SQL. Nội dung migration không đổi. migration-integrity.json xác minh manifest14 bước và28 SQL bằng SHA-256 LF, khớp baseline; schema revision giữ6a2c62b, độc lập application SHA.

Backend health probe dùng stdlib, numeric loopback8000, Host healthcheck.railway.app, timeout2s, HTTP200, JSON status=ok và complete finite HTTP frame <=1024 bytes. Không import app/DB. Frontend probe dùng đúng executable Caddy duy nhất, đọc PORT ở tiến trình đó kể cả shell/init giữ PID1; kiểm starttime/exe trước/sau. Env nhiều dòng không tạo PORT giả. Request không proxy/DNS/follow redirect; FIFO riêng giữ TCP send side; response phải đúng200, một Content-Length2, không encoding, đúng bytes ok và không dư byte. PORT thiếu hợp lệ mặc định8080, rỗng/sai/mơ hồ từ chối.

Cả hai HEALTHCHECK: interval30s, timeout3s, start-period30s, retries3. Liveness tách /ready. Frontend đọc app PORT thực tế; không coi cổng hold8080 là app8081.

Các finding có nguyên nhân/bằng chứng ở BUSINESS_LOGIC_AUDIT.md, nhóm CI04-R01–R08:

- R01 P1: build context thiếu manifest/SQL/probe, COPY thất bại; sửa allowlist.
- R02 P2: wget theo15 redirect trước khi từ chối; probe raw chỉ một request, target count0.
- R03 P2: rglob bỏ thư mục không đọc được dẫn tới rollback PASS rỗng; dùng exact paths + metadata.
- R04 P2: proof thiếu trường/matrix vẫn qua; yêu cầu đủ health, timing, identity, directories và rollback binding.
- R05 P3: autocrlf có thể phá executable shell; thuộc tính LF riêng, không normalize toàn repository.
- R06 P1: PID1 PORT8080/Caddy child8081 làm healthy giả khi chỉ hold sống; tái hiện trước sửa tại pid1-port-before.json.
- R07 P2: nc EOF sớm làm proxy trả499 trong khi clientHTTP nhận200; FIFO và kiểm framing sửa đúng nguyên nhân.
- R08 P2: Backend nhận JSON hợp lệ trong frame CL99 chỉ có15byte; backend-framing-before.log có regression FAIL; kiểm length/framing mới PASS.

Không sửa công thức tiền, ledger, API/RBAC, cấu hình LIVE, W08 hoặc SQL. Fixture init chỉ tạo metadata trên named TEST volume mới có nhãn, không tự sửa volume đã có.

## Ma trận HEALTHCHECK

ci04-health-volume.json: 29/29 PASS trên đúng hai image; http-framing-regression.json:10/10 PASS, parser trích từ probe thực tế trong image.

- Mỗi Backend/Frontend:200 hợp lệ;404;500;302;body sai;body một byte CL99;JSON/body hợp lệ nhưng CL99 thiếu frame;timeout;port sai;startup chậm. 20 ca.
- Frontend: hold200 nhưng app chết =>unhealthy; process stopped =>stopped; default app8080=>healthy; non-exec wrapper giữ PID1 PORT8080 nhưng child8081=>healthy; PORT sai/rỗng/nhiều dòng, hai Caddy, listener không phải Caddy=>unhealthy. 9 ca.
- Framing riêng: HTTP1.0/1.1 và header thường/chữ nhỏ hợp lệ; short body, inflated length, duplicate length, extra CRLF, Content-Encoding, Transfer-Encoding, redirect, thiếu length=>từ chối.
- P2 socket thật: /health200, /ready200; Recovery /ready503 + callback503; DB outage /ready503 trong khi liveness200. Docker health thực sự healthy. Caddy và Backend graceful exit0, restart, dual listeners và maintenance headers được kiểm trong runtime-contract.json.

Docker test override interval/start-period để giảm thời gian diễn tập; image config vẫn giữ30s/3s/30s/3. Không dùng start-period0 (Docker sẽ kế thừa30s); negative fixtures dùng1ms, slow-start8s. BusyBox nc có thể chờ stdin sau response hoàn chỉnh; outer timeout2 kết thúc143 là transport cleanup, chỉ được chấp nhận sau complete frame, exact bytes và process identity. Không coi143 tự nó là PASS.

## Ma trận media và rollback

Mỗi named TEST volume mới: snapshot trước/sau gồm SHA-256, UID/GID/mode của tệp và directory. 3 tệp seed cho mỗi nonfresh fixture, public0644/private0600; không sửa byte hoặc metadata cũ. Test root chỉ là initializer/snapshot trên volume disposable mới; application mặc định UID10001, cap-drop ALL, no-new-privileges, không privileged.

- Fresh: copy-up thư mục image; UID10001 tạo/đọc/xóa media tổng hợp và private0600, PASS; không có seed cũ để tuyên bố đọc.
- UID10001, dirs0750: đọc cả3, tạo/xóa sản phẩm/private, restart thao tác lặp, hash/mode giữ nguyên, PASS.
- Root legacy, dirs0750: deny đọc/ghi UID10001, đúng kỳ vọng; deployment BLOCKED nếu gặp trên target.
- Root shared dirs0755/public0644: public đọc được, private0600 không đọc; ghi bị chặn. Không biến thành PASS tương thích.
- Owner20002 dirs0750: deny, đúng kỳ vọng; cần kế hoạch Owner.

Old W07 root image immutable42cf... chỉ dùng read-only rollback fixture, cùng cap-drop ALL: đọc root-owned fixtures được nhưng không đọc UID10001 private0600; không phải rollback phổ quát hoặc chứng nhận bảo mật cho image cũ. Cần rollback/forward recovery tương thích ownership; không tự cấp lại capability để làm xanh.

Ảnh giao hàng riêng tư còn được kiểm qua API/browser với quyền có/không có sở hữu và public exposure denied; filesystem test không thay thế RBAC. Full-stack giữ byte media khi thay Backend; không dùng media LIVE.

Phương án riêng nếu volume LIVE không tương thích (CHƯA THỰC HIỆN): Owner duyệt inventory owner/mode/ACL/path/symlink, checkpoint DB/media mã hóa + restore, xác minh mount và watermark; freeze; DBA/operator thực hiện mapping UID/GID trên đúng subtree đã duyệt, giữ private0600/dirs giới hạn và byte hash. Không chown toàn volume mù, chmod777 hoặc startup auto-repair. So hash/ACL trước/sau, thử quyền runtime và rollback metadata/forward recovery trước mở ingress. Cần phê duyệt riêng cho mọi thao tác LIVE.

## CI-01 đến CI-06

- CI-01 PASS LOCAL: daemon/config/orderedDiffIDs/revision/platform/context/Go/runtime/P2/Trivy/SBOM/seal bound trực tiếp; negative swaps/tamper/run mismatch bị chặn.
- CI-02 PASS LOCAL: Caddy upstream23ef0d17ecbf79da414e48e2918886d4d1356d34, Go1.27.4, binary SHA8a110cba...;162 module checksum/version; govulncheck1.10.0 source/binary exit0, DB30h tuổi trong ngưỡng48h khi scan. Compiler/source không nằm trong runtime.
- CI-03 PASS logic LOCAL, registry NOT_RUN: receipt/thư mục riêng, missing exit/file/stale output bị chặn; không tái dùng rc-policy làm scanner mới. Không được gọi post-pull thực tế PASS.
- CI-04 PASS LOCAL runtime/image: UID10001 + HEALTHCHECK, actual Trivy image-config và Dockerfile checks có DS0002/0026 PASS; đầy đủ volume/health failure matrix. Target Railway NOT_CHECKED.
- CI-05 PASS LOCAL: default8080 và dual8080/8081 với exec Caddy; các ca non-exec riêng kiểm child app8081 và hold-only8080, restart, Caddy/Backend graceful exit0, SPA/API/media/WebSocket/callback, health/readiness, hold503/Retry-After/Cache-Control, loopback isolated, không public port trong runtime contract; P214 không wallet overlay. Safety checks hoạt động dưới Python -O.
- CI-06 PASS LOCAL logic/review, release gate held: lint, trigger/dependency/permissions/cancel-in-progress=false, immutable tag collision and orchestration mock. Không có quyền push/publish trong lượt này; external Railway hooks không được truy cập lại.

## Kiểm thử và cách tái hiện

Lệnh/exit/log chi tiết trong evidence root. Các command Windows dùng PYTHONUTF8=1/PYTHONIOENCODING=utf-8 cho controller khi in tiếng Việt; không đưa credential LIVE vào env.

- python -m unittest discover -s .github/scripts/tests -p test_w07*.py:59 PASS (50 cũ +9 mới), Windows Python3.14.7 và Linux Python3.12, thường/-O. Lượt normal cuối sau fixture nc thay thế cũng59 PASS.
- Backend: pytest tất cả tests/test_*.py,1252 PASS,12 subtests,17 skip PG-only trong lượt không DB. Tất cả17 được kích hoạt bằng sentinel/GUC guard trên hai PostgreSQL disposable: payOS38 PASS; dispatch/Demo25 PASS, không skip. Danh sách17 ca (gồm4 tham số recipient/shop/revoked/legacy) và mapping suite nằm skip-closure.json; log gốc backend-full.log; không xóa guard/assertion.
- Frontend node --test test/*.test.js:94 PASS,0 skip.
- Linux Docker clean builds Backend/Commercial/Academic: PASS; npm ci từ lockfile; không share Windows node_modules vào Linux.
- P2 run: python .github/scripts/w07_p2_contract.py EVIDENCE: PASS14/14, candidate predeploy/check-schema không media/migrator credentials, runtime DDL denied, socket recovery và DB outage.
- Runtime: w07_runtime_contract.py; health/media: w07_ci04_contract.py; audit/bind/seal: w07_bind.py, w07_go_record.py, w07_seal.py và verify_pair/-O. LOCAL Windows scan adapter thực thi cùng pinned scanner/policy; không giả báo Linux shell script đã chạy trên Windows.
- Restore/rehearsal: run_commercial_release.py --reuse-staging --rehearsal, FINAL_RC_CLOSURE=1: PASS. a523128 tổng hợp, encrypted DB/media restore độc lập71 bảng/44 sequence;14up/down/up; concurrent runner denied; step3 fail rollback/resume; no financial/audit history down; callback503/replay một lần; two-shop finance/RBAC; runtime DDL denied. Không dùng backup LIVE trong lượt này.
- Browser: run_commercial_release.py --reuse-staging, FINAL_RC_CLOSURE=1 và FINAL_RC_DEMO_READ_ONLY=1. Full harness final exit0 (lượt UTF-8), gồm bốn vai trò Demo, browser QA02–06, session/replay, PostgreSQL finance/media/concurrency và Playwright QA07 Seller/Driver. Cả hai vai trò qua mất response sau commit, same key sau reload, một hold và một Admin paid trên fixture. browser-attempt-1-cp1252.exit1 được giữ, không ghi đè bằng PASS.
- Actionlint/ShellCheck: exit0; shell probe POSIX subset chạy bằng BusyBox ash, lint dialect dash, không disable warning. git diff --check sạch.

Full-stack dùng Chrome thật, FastAPI/PG/Caddy thật, payment/email/location mocks từ fixture; các luồng nghiệp vụ sử dụng API thật; riêng hai ca UI retry cố ý route.fulfill503 cho response Finance/read (commercial-release.mjs:201,281), không dùng response đó để chứng minh ledger. HTTPS TEST pilot.flower.test, loader chặn HTTP(S) ra ngoài hostname này. Playwright/core1.58.2 và jsqr1.4.0 được đối chiếu lock nhưng lấy từ cache worktree sẵn có: không gọi đây là clean install browser dependency. Viewports360/390/768/1024/1366/1440/1920; desktop/mobile screenshot trong screenshots/. Không chứng nhận thiết bị thật hay Railway thực tế.

Browser harness thay Caddyfile bằng HTTPS443-only và readiness qua HTTPS storefront-mode. Docker probe HTTP8080 kế thừa báo unhealthy đúng vì fixture này không mở listener8080; không che bằng health endpoint giả để làm xanh. Đây không phải cấu hình Railway. Default8080 và dual8081 thực tế đã healthy trong contract riêng. Tách rõ HTTPS browser acceptance với liveness production.

## Security, SBOM và cảnh báo

Scan Commercial: scan-pre-d624c60a4fc54885be4555cb79ba4d94/. SBOM Backend73 components, Frontend182; Academic182 tại scan-academic-0003e5cdbfbb4c2683e6155338c27538/. Backend inventory38 OS+34 Python; Frontend18 OS+162 Go.

Trivy0.76.2 CVE DB UpdatedAt2026-12-05T19:07:50Z, NextUpdate2026-12-06T19:07:50Z, còn hạn tại scan. Tất cả3 image full/OS/config/secret có0 finding (CRITICAL/HIGH/MEDIUM/LOW/UNKNOWN đều0), không ignore hoặc hạ severity. Source/binary govulncheck0; Python audit34/34 installed dependency0; npm audit0. Runtime không có pip, auditor lấy importlib.metadata. Không dùng evidence image trước để cấp kết quả này.

Cảnh báo/giới hạn không giấu:

- Trivy ghi ERROR cache policy không có rồi dùng embedded checks của version pin (do offline --skip-check-update). Reports có actual target, successful check inventory và DS0002/0026; không phải scanner lỗi bị bỏ qua. CVE DB riêng còn hạn. Không thêm ignore.
- Gitleaks dir exit1,2 kết quả baseline đã đọc và che dữ liệu: template OTP trống backend/.env.academic-demo.example:7–8 và Boolean docs/COMMERCIAL_PILOT.md:36. Đã đối chiếu source không đổi; không phải credential thực, không gọi scanner exit0, không thêm ignore. Cần Owner xem hồ sơ false-positive khi duyệt push. Ancestry baseline206 commit/0 finding được tái sử dụng; source delta chỉ runtime/CI/docs, không thêm credential.
- Vite cảnh báo bundle bản đồ1,073.61kB (>500kB) ở cả build; unchanged source/lock, nợ hiệu năng cũ, không tăng threshold hoặc refactor UI ngoài scope. Chưa có chấp thuận Owner cho việc đóng nợ này.
- pip warning root khi BUILD/cài package và gỡ pip; runtime UID10001, không pip. --use-deprecated=legacy-certs dùng CA system được pin, giữ nguyên hợp đồng build trước đó; không thêm workaround TLS mới.
- pip-audit --no-deps nhắc thiếu hash toàn dependency graph; inventory tất cả34 đã audit, không đồng nghĩa build hermetic. Base digests/Go checksum giữ nguyên; APK vá tối thiểu dùng floor phiên bản nên clean build tương lai có thể lấy bản vá mới. Chứng nhận gắn artifact byte hiện tại; không tuyên bố reproducible bit-for-bit toàn image hoặc tự miễn nợ supply chain.
- BusyBox timeout nc có thể in Terminated sau valid frame; exit143 chỉ chấp nhận qua complete-frame/process checks. Timeout/no body vẫn fail. Đây là diagnostic cleanup đã phân tích.
- Windows warning LF sẽ thành CRLF cho Python healthcheck khi Git checkout; Python chấp nhận, narrow shell eol=lf đã kiểm. Không sửa line ending toàn repo.
- Lượt browser trước exit1 vì CP1252 in ký tự mũi tên dù fixture đã thành công; giữ browser-attempt-1-cp1252.log/.exit, rerun UTF-8. Không sửa assertion để xanh.
- Local adapter initial failures: thiếu CI04_ROLLBACK_IMAGE, truyền tag thay daemon ID, target Dockerfile có basename khác /source path; safety guards từ chối đúng. Đã sửa adapter/fixture, giữ log/history; không coi các lần lỗi là PASS.
- Docker Engine tạm mất pipe trước candidate cuối, lần scan cũ không có receipt đã bị loại. Không restart/delete tài nguyên ngoài scope; không prune. Final scans dùng thư mục mới, đủ exit/hash receipt. Disk lúc kiểm còn~179GB, chưa dọn cache/volume khác.
- Ruflo MCP không khả dụng trong tool catalog; không tuyên bố đã dùng Ruflo. Review độc lập dùng reviewer riêng theo phê duyệt Owner và lưu bằng chứng trực tiếp.

## Review độc lập và cổng còn mở

Reviewer riêng final_critical_review kiểm source theo vòng riêng, đối chiếu bằng chứng tái hiện R08 và xác minh nguyên nhân từ http.client, đọc config và hash mọi ordered layer byte của3 archive, probe bytes, Go162 module, Trivy/SBOM,29health/5volume/10framing, P2/finance. Kết quả: local artifact/runtime PASS; full harness UTF-8 sau đó đạt exit0; review cuối đã đối chiếu kết quả và các giới hạn, không mở lại source feature. Đây là review bởi agent khác trên LOCAL, không giả kiểm toán pháp lý hay provider.

Owner gate vẫn BLOCKED cho push/GHCR/Railway: cần duyệt full handoff SHA/diff, quyết định nợ/warning trên, hosted CI trên SHA mới và registry post-pull certification thực tế, kiểm metadata/ownership target và rollback riêng. Không thay source release LIVE, volume, journal P214, Demo Read-Only, #4–#6 hoặc refund lịch sử. Không dùng snapshot tổng hợp để tuyên bố dữ liệu LIVE đã đối soát.
