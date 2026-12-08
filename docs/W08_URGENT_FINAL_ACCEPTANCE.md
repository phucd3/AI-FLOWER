# W08 — Urgent completion evidence

Ngày 06/12/2026. Nhánh `codex/w08-urgent-final-test`, checkpoint `codex/w08-pre-urgent-4a1e08d` tại `4a1e08dea43d536b7c9a6e52b2b9f7695feed28a`. W07 đã đóng; không chạy lại CI W07 và không thay đổi Railway/LIVE. Báo cáo này là backlog và bằng chứng chung, không thay thế chứng nhận artifact.

## Các lỗi đã sửa

- W0846-02: profile dùng menu/menuitem nhưng thiếu hợp đồng ARIA menu. Chuyển sang disclosure với group, phím Tab/Escape và focus trả về nút mở. Ca browser trước sửa FAIL; sau sửa PASS. Thử nghiệm trung gian dùng nav gây CSS layout sai đã bị account regression phát hiện và sửa bằng group.
- W0846-03/04: badge đơn hàng loại thông báo tin nhắn/sự cố; Việt hóa drawer và trạng thái EXPIRED/RETURN_PENDING/RETURNED. Unit trước sửa FAIL và sau sửa PASS.
- W0846-06: đưa checklist được AGENTS tham chiếu vào Git, không chỉ giữ bản cục bộ.
- W0846-07: real API404 đơn không tồn tại vẫn giữ retry, bổ sung heading và đường về lịch sử đơn; browser xác nhận trạng thái thực tế.
- BL-120/121/122: sửa các lỗi tương phản đã đo, vùng bảng CRM cuộn bằng bàn phím và mã phương tiện Driver chưa dịch; giữ mô tả phương tiện tùy chỉnh.
- Harness: volume seed media chưa gắn đúng mount; thiếu Cart của Customer seed; mock provider chỉ nhận AFV/AFS; fixture TLS thiếu listener liveness; console Windows không in được ký tự Unicode. Đã sửa đúng fixture và giữ nguyên guard TEST. Các lỗi harness không được coi là lỗi tài chính LIVE.

## Bằng chứng thực tế

Evidence cục bộ: `C:/AI-FLOWER.tmp/w08-urgent-final-evidence/`. Không commit manifest chứa credential tổng hợp, archive, database, screenshot hoặc log thô.

- `frontend-unit-final.log`: 99 PASS; `npm-audit-rc.json`: không có finding npm tại thời điểm chạy.
- `backend-unit-rc-complete.log`: 1259 PASS, 17 PostgreSQL-only skip trên SQLite và 12 subtests PASS sau thay đổi cuối. Lượt chọn file bằng chuỗi loại `integration` trước đó thiếu hai module có chữ integration trong tên, chỉ đạt 1109; không dùng nó thay full suite.
- `payos-postgres.log`: 38 PASS; `dispatch-demo-postgres.log`: 25 PASS. 17 ca skip trên SQLite đã được thực thi trên PostgreSQL disposable; không sửa marker hoặc assertion.
- `crm-ai-postgres.log`: 2 PASS; `seller-finance-postgres.log`: 3 PASS.
- `commercial-fullstack-final.log`: actual Browser → FastAPI → PostgreSQL PASS: đăng ký/auth/RBAC, catalog/giỏ, COD, Seller chuẩn bị, Driver/GPS/OTP/ảnh TEST, sự cố, hủy/hoàn, voucher/loyalty, MIS/CSV, kho, callback đến muộn, race và tài chính Seller/Driver mất response. AI text/image fault cases mock response để kiểm UI, không phải chứng nhận provider AI thật.
- `wallet-finance-fullstack.log`: restore mã hóa sang PostgreSQL độc lập + full-stack bốn vai trò/two Financial Admin PASS. Source gắn read-only trên runtime mới; chưa phải chứng nhận app đóng gói trong image.
- `review-controls-postgres.log`: BL-101/102 PASS, expiry/version/reapproval, khóa mặc định đóng, transaction rollback, callback/receipt vẫn được ghi nhận đúng nghĩa vụ, runtime ACL/history guard.
- `order-payment-acceptance.json`: hai Customer cùng 189.000đ, hai AFD/two APPLIED receipts, đúng hai chủ đơn, signature sai bị từ chối, callback đảo thứ tự/đồng thời/replay không ghi trùng. Ban đầu harness kiểm nhầm `variant.stock_quantity` thay vì batch available đã FAIL sau commit; chạy tiếp chỉ replay dữ liệu đã commit, không tạo lại đơn/chuyển tiền hoặc giả baseline.
- `screen-audit-final.json`: 46 route/tab states với viewport 320/360/390/768/1024/1440, actual API + axe + geometry + JavaScript + HTTP status: axe0, overflow0, pageerror0, không HTTP lỗi ngoài các401 guest/404 âm tính dự kiến. Không thay full dynamic-state/manual accessibility/device acceptance bằng số điểm axe.
- `screen-evidence-spa/`: ảnh fixture tổng hợp. Báo cáo trước sửa lưu riêng `screen-audit-before-contrast.json` và `screen-audit-spa.json`.

## Phạm vi release

- Không thay đổi application Backend tài chính hoặc SQL/migration manifests trong delta này. Runtime kế thừa UID/GID10001, liveness và UTC compatibility đã được W07 sửa; W08 image mới vẫn phải được chứng nhận riêng.
- Sáu cặp SQL W02–W05/W08.4 được đưa đúng allowlist image để TEST rehearsal; không tự chạy lúc startup hoặc trên LIVE.
- Commercial P2 và Wallet TEST là hai cấu hình riêng. LIVE chỉ giữ P2 14/14 + Demo Read-Only; không mở Public Wallet hoặc cờ TEST trên LIVE.
- Các file CRLF lịch sử giữ nguyên line ending để tránh diff hàng nghìn dòng. Git whitespace attributes nhận diện CRLF, vẫn kiểm trailing spaces/tabs; Linux executable healthcheck cố định LF.

## Cổng còn mở

- Artifact certification **PENDING**: clean Commercial/Academic image build, SBOM/full-image vuln/secret/config/Go scan, exact packaged runtime contracts và registry digest certification cho SHA mới. Không dùng image W07 hoặc host-bound source evidence để thay.
- Hosted W08 CI **NOT RUN**; không gọi kết quả LOCAL là GitHub CI PASS.
- Vite MapLibre/worker bundle-size warning **OPEN**; không tăng ngưỡng để giấu warning. Full touch/keyboard/zoom/error/permission states ngoài các ca đã lưu chưa được coi là đã kiểm toàn bộ.
- Thiết bị Android/iOS thật và BFCache `pageshow.persisted=true` **NOT VERIFIED**; không nới no-store trên trang tài chính để tạo PASS.
- Hạn chế Python dependency hash graph/APK floors/legacy CA installer giữ trạng thái OPEN, cần xác minh bằng scanner hiện tại; không thêm ignore.
- Dữ liệu #4–#6 và nghĩa vụ ngân hàng/provider: dùng hồ sơ trước, vẫn REVIEW_REQUIRED khi chưa có chứng từ ngoài; không truy cập LIVE trong lượt này.
- Tiền thật: **LEGAL/PAYMENT-PROVIDER BLOCKED**. COD/payOS có cổng merchant/Owner và nghĩa vụ riêng; Public Wallet không tự cho phép hoặc tự cản một nghiệp vụ đã đủ điều kiện.

## Final Critical Review

Reviewer riêng `/root/final_critical_review` rà hẹp delta provider/runtime TEST: xác nhận operator chỉ được cài trong fixture Commercial TEST, không có trong router hoặc image app thường; sáu cặp SQL đúng allowlist; immutable runtime validation giữ nguyên target guards. Import uuid4 mất trong bản trung gian đã được khôi phục và full Commercial harness đạt. Reviewer chưa chứng nhận packaged image, toàn bộ UI hay LIVE. Release vẫn chưa được coi là hoàn tất khi artifact gates còn mở.

Hướng dẫn Owner: [W08_OWNER_TEST_GUIDE.md](W08_OWNER_TEST_GUIDE.md).


## Checkpoint sản phẩm và pipeline W08

- Checkpoint code đã commit: `d8cc52fad6a30de22df05186ebd12031bc9f536b`; bản này có 37 file delta và được reviewer độc lập rà trước commit. Working tree của checkpoint sạch.
- Ba image LOCAL từ clean Git archive của checkpoint đã build PASS. `images/image-manifest.json` phân biệt daemon ID, config digest và DiffIDs; không phải registry digest. Trivy0.76.2 với DB cập nhật2026-12-06T13:05Z: Backend72/Frontend180/Academic180 package records, không vulnerability/secret/misconfiguration. SBOM từng image riêng. pip-audit2.10.1 trên34 dependency Backend thực tế:0 vulnerability; warning hash graph giữ OPEN.
- Exact packaged images LOCAL đạt P2-only14/14/Demo/Recovery, health/readiness, routing/UID/restart/shutdown,29health cases/5volume fixtures và UTC/OTP cross-upgrade/rollback. `images/runtime-local/LOCAL_SCOPE.json` ghi run_id0 chỉ dành cho LOCAL, không phải hosted run.
- AI retrieval thêm một PostgreSQL test PASS: pgvector/filter/quyền/địa điểm/tồn kho trên catalog tổng hợp, embedding provider giả lập. Không chứng nhận Gemini/provider AI thật.
- Pipeline W08 tái sử dụng strict certification tooling từ commit48d5498, không thay đổi branch/ref W07 và không chạy lại CI W07. Giữ tên module/hợp đồng w07_* để tái sử dụng negative tests và receipt binding; GitHub workflow hiển thị W08, chỉ push nhánh `codex/w08-urgent-final-test` hoặc Owner dispatch, publish mặc định false, concurrency riêng.
- Dùng workflow path đã được GitHub đăng ký `checkout-address-release-regression.yml`, không yêu cầu merge default/main để dispatch. Chỉ nhánh W08 có phiên bản workflow mới. Registry guard chỉ chấp nhận nhánh W08, tag `w08-sha-<full SHA>`, không ghi đè tag W07. Không có lệnh deploy Railway.
- Reviewer phát hiện và đã sửa hai coverage omission: chạy đủ99Frontend tests, bắt buộc manifest check + populated-history wallet rehearsal cho W08. Thêm W06Browser/W084, ảnh bốn vai trò và PostgreSQL AI/CRM/Seller suites. 113workflow tests thường và Python-O PASS Linux không skip, actionlint/ShellCheck PASS; Windows113 tests PASS với3Bash-only skip đã chạy trênLinux.
- Pre-push metadata chỉ đọc: GitHub hooks HTTP200/count0, branch W08 mới chưa tồn tại;5environment Railway không có service theo nhánh W08. App/automation ngoài phạm vi quan sát được phân biệt với Owner attestation, không tuyên bố độc lập kiểm toàn bộ OAuth.
- Trivy có thông báo phiên bản0.77.0 mới hơn; giữ scanner0.76.2 theo policy đã pin và DB mới, không ẩn warning. Go source/binary, fresh hosted image/security evidence và registry post-pull vẫn là mandatory gates chưa được thay bằng kết quả LOCAL này.

- Evidence-label correction: W06 wallet/forward probes use the **candidate** image. An old log marker incorrectly called it “old immutable Backend”; only the marker was corrected, no assertion or transaction logic changed. Those probes do not certify W07 old-image startup against wallet-overlay schema. Rollback for a future wallet migration remains a separate gated operation.

- Secret policy integration: giữ nguyên đúng3 fingerprint lịch sử đã được chứng nhận ở48d5498:.gitleaksignore (SHA25653cbc8b3876fd85836b533eaf37d8656963f46f9e7c6daf268e8623700a2b6ed), không thêm trường hợp miễn trừ. Raw history3/current approved policy0/source2 ví dụ đã đối chiếu; canary exit23. Unit mới khóa chính xác policy này. 34Python runtime dependencies pip-audit0, warning hash graph OPEN.


## BL-123 — Academic startup regression

Fresh Academic bootstrap/seed qua nhưng readiness yêu cầu bảy bảng CRM chỉ dùng Commercial. Đã giữ evidence FAIL, dừng run47667609037 trước publication (ba job tiền đề PASS, cert job chưa hoàn tất), sửa explicit inventory chỉ cho Academic và thêm năm unit tests. Commercial thiếu CRM, Academic thiếu bảng/cột lõi hoặc bảng ngoài set vẫn fail closed. Không thêm SQL/migration hoặc thay đổi Academic LIVE.

Academic source-fix + dependency image ứng viên qua HTTPS/PG: bốn vai trò, AI catalog fallback, checkout DEMO, CSRF/cookie/logout/role isolation và restore PASS; CRM404. Bộ Backend sau sửa đạt1264 PASS/17 PostgreSQL-only skip và12 subtests. Kiểm tra này dùng bind readonly một file guard và SQL fixtures, chưa phải chứng nhận image đóng gói.

Harness hiện dùng private API/DB network, TLS-only host loopback, liveness riêng và negative schema probes. Hai lỗi harness do reviewer tìm thấy đã sửa: chỉ xuất allowlisted failure categories thay vì raw log tail có thể chứa API key; cleanup phải xác minh bằng listing thành công theo label của chính run và từ chối khi daemon lỗi. Không coi unknown/inspect error là đã dọn. Packaged-image regression và hosted CI trên SHA mới còn PENDING tại commit này.

## 30ce35d và BL-124

- Academic exact packaged Backend/Frontend LOCAL qua HTTPS, bốn vai trò, schema-negative probes, AI fallback và logical restore; không source/SQL bind. Full Backend1275PASS/17PG-only skip/+12subtests;16focused safety/schema testsPASS;114workflow tests normal/-O LinuxPASS.
- Ba image LOCAL30ce35d được quét đầy đủ lại: Backend72/Commercial180/Academic180 package records, vulnerability0/secret0/misconfiguration0, SBOM riêng; pip-audit34dependency0. Runtime P2/Demo/Recovery/routing/29health/5volume/timezone-OTP contractsPASS.
- Hosted run47675932116 trên đúng30ce35d: secret scan và1275Backend testsPASS; Commercial/Academic build, Academic HTTPS, populated migration+encrypted restore, Commercial four-role/browser, payOS/voucher concurrency, W06wallet full-stack và W08.4controlsPASS. PostgreSQL AI semantic stepFAIL vì BL-124; hai suite CRM/Seller sau nó trong cùng shell chưa chạy ở lượt này. Image certification bị prerequisite gate từ chối, registry publication không được thực thi. Không gọi run này là RC PASS.
- Root cause BL-124: test dùng ngày hostUTC thay cho ngày nghiệp vụUTC+7. Tái hiện deterministically hai phía00:00ICT và chuyển năm: PostgreSQL trước2FAIL/1PASS, sau3PASS; Linux parser/business-clock3casesPASS trong runtimeUTC. Lượt Linux đầu thiếu MEDIA_ROOT writable đã thất bại ở fixture read-only; dùng tmpfs riêng củaTEST, không nới quyền image hoặc sửa app. Chỉ sửa fixture/oracle, không đổi application, Dockerfile, SQL hoặc chính sách. Build context ứng dụng không thay đổi; hosted image certification vẫn phải gắn SHA cuối sau remediation. Reviewer độc lập đã xác nhận oracle mới đúng hợp đồng, giữ nguyên assertions nghiệp vụ.
- CI warnings từ artifact Actions gồm Node20target được GitHub chạy bằngNode24, punycode/url.parse deprecation; ghi OPEN trong evidence, không hạ policy hay che log. Cùng các warning đã có trong logs W07run47643108519 của đúng Action SHA đang pin, không phải phát hiện dependency ứng dụng mới. Artifact đã tải có SHA256 khớp metadata GitHub. Các warning Vite/hash graph/APK/CA nêu trên vẫn giữ nguyên trạng thái.
- LIVE vẫn W07DemoReadOnly, chưa maintenance/checkpoint/deployW08. Công cụ checkpoint cục bộ đã bổ sung freeze proof strict/fresh, truy vấn staged patch thực tế, guard W08.4+journal, xác thực metadata mediaAEAD và mapping tar/permissions trước restore;10nhóm unittest thường/-OPASS, reviewer độc lập đã rà. Đây không phải checkpoint LIVE mới đãPASS.

## BL-125/126 — Wallet presentation closure

Hosted run47679996585 trênab26a86 đạt4job đầu: secret,1275Backend/+12subtests/17PG-onlyskip, full regression và exact-image certification. PostgreSQL AI boundary3PASS; CRM2PASS; Seller3PASS; Commercial/Academic build, actual four-role Commercial, W06wallet/restore vàW08.4controlsPASS. Khi kiểm ảnh, xác nhận thêm BL-125/126, nên dừng run trong post-pull job trước khi chấp nhận release. Hai tag immutable củaab26 có thể đã được push; readback đã xác nhận chúng tồn tại nhưng trạng thái **NOT_CERTIFIED_SUPERSEDED**, không dùng choLIVE. Không xóa hoặc đổi tag cũ; SHA mới cần build/scan/post-pull riêng.

Delta sản phẩm chỉ một import formatter có sẵn, một renderer thời gian và nowrap cho badge trongWallet.jsx. Không sửa Backend, SQL, financial timestamp hoặc nghiệp vụ. Unit103PASS; Chromium component13PASS gồm9timezone/encoding cases và4account/privacy/RBAC/logout cũ. Before timestamp7FAIL/2PASS; before badge9FAIL. Commercial vàAcademic buildsPASS; Vite large-bundle warning giữOPEN. Hai Linux lượt workflow114tests thường/-OPASS; Actionlint/ShellCheckPASS. Lượt lint đầu chọn nhầm tools image không có actionlint đãFAIL; dùng đúng binary đã có provenance từW07 qua container cô lập để xác minh, không sửa policy hoặc bỏ lint. Invocation unit từGitroot thiếu CWD củanotification fixture và một lần preview dùng nhầmdist đãFAIL; bản chạy đúngfrontend CWD/distriêngPASS. Các log FAIL giữ riêng, không thay bằng kết quả PASS.

Browser suite mới tự quản lý preview loopback và đóng cả browser/server; URL cung cấp chỉ chấp nhận127.0.0.1, chặn external requests, dùng fixture tổng hợp. Đây là cổng component có mock API; không thay full-stack Browser→FastAPI→PostgreSQL đã có. Workflow thêm suite và upload ảnh trước các bài regression khác, giữ toàn bộ cổng cũ, publish mặc địnhfalse và không có deploy Railway.

Reviewer riêng `/root/critical_review` đã rà delta Wallet/formatter/fixture/workflow và13caPASS, xác nhận sửa presentation đúng hợp đồng, giữ nguyên4ca account/privacy/RBAC cũ, không có blocker trong phạm vi. Không coi review này là chứng nhận digest mới. Ảnh trước/sau đã xem trực tiếp; fixture dùng dữ liệu tổng hợp, không có dữ liệuLIVE.

Tools cutover cục bộ sau review có28nhóm normal/-OPASS: freeze lại trên mixed image pair; khóa start/pre-deploy command theo cấu hìnhW07 đã phát hành; xác minh một replicaRUNNING (không đếm rowREMOVED lịch sử); đối chiếu config ngay trước mutation; rollback riêng khi deployment thất bại đã kết thúc, giữRecovery/Demo/hold, không restoreDB/downSQL. Restore chứng minh DB/media bytes/liên kết và metadata quyềnAEAD được xác thực, **không** tuyên bố đã replay UID/GID/mode lên filesystem extractor cô lập. W07 vàW08 cùngUID10001 nên không lập lại ownership mapping. Chưa thực thi các công cụ này trênLIVE.

## Hosted e533c146 và remediation BL-127

Run47685697749 attempt1 dừng do Chromium ERR_NETWORK_CHANGED ở GET/products, trước assertion nghiệp vụ. Giữ log FAIL; một failed-jobs rerun cùngSHA đạt toàn bộ regression ởattempt2:103Frontend tests,13wallet-clock browser cases,Commercial/Academic build+Academic HTTPS, PostgreSQL/Commercial full-stack, populated encrypted restore/P2, W06wallet/W08.4controls vàAI3/CRM2/Seller3cases. Secret và1275Backend/+12subtests/17PG-onlyskip là các successful job cùngSHA được GitHub carry từattempt1; metadataattempt2 vẫn mang thời gian thực thi gốc18:30–18:34Z. Không gọi chúng là đã chạy lại mới.

Attempt2 image certification FAIL tại Go source: exit137/OOMKilledtrue, binary chưa chạy; registry jobSKIPPED. DiagnosticZIP đã kiểm SHA256; không có cặp imagee533 được chứng nhận/publish trong lượt này. BL-127 nâng hữu hạn memory cap scanner1500→3072MiB, giữ mọi giới hạn và security policy khác. LOCAL control cũ không tái hiệnOOM; profile mới source/binary đều hoàn tất0finding, không thay thế hosted certification. Docker build contexts backend/frontend và28SQL không đổi bởi delta tooling này. Cần CI chính SHA bàn giao mới; không chạy lại W07.

Sau gián đoạn Docker, hai DB TEST tạm cũ không còn; không tuyên bố đã restore dữ liệuTEST đó. Đã mở sáu tab Commercial fixture mới và wallet station riêng với hai Financial Admin, UIe533; smoke5tài khoản đạt1440/360 và0pageerror. Fresh Commercial mock acceptance tạo hai đơn189000đ, uniqueAFD, callback đảo/trùng và chữ ký sai:2APPLIED, giữ đúng2batch allocations, ledger/sốdưví không đổi. Evidence ngoàiGit `owner-replacement-20261207`; không có credential hoặc dữ liệuLIVE trong fixture. W07 LIVE vẫnONLINE/DemoReadOnly, P214/14; không maintenance/checkpoint/deploy/migrationW08.

Delta BL-127:116workflow tests normal/-O LinuxPASS khôngskip; Windows113PASS/3Bash-onlyskip. Reviewer riêng `/root/critical_review` tính lại SHA256 diagnosticZIP, rà cả5file vàxác nhận giới hạn hữu hạn khớp launcher/validator, không nới policy hoặc thay app/SQL. Reviewer không chạy tests hay truy cậpLIVE; đây là review delta, chưa phải hosted certification trên SHA mới.

Run47724934924/4d677429 bị chặn trước Go scan bởi demo-banner locator timeout sau dashboard. Không có evidence transporterror ởlượt này, không retry mù vàkhông sửaLayout/API theo suy đoán. BL-128 thêm sanitized observer vào chính assertionE2E cũ, ghi publicmode/status/DOM visibility vàảnhTEST khiFAIL; không đổi hợp đồng test, request hay timeout. Unit privacy/unchanged assertion/bounded pending-response vàLOCAL Demo HTTPS/PostgreSQL bốn vai trò đã chạy. Hosted nguyên nhân timeout vẫnUNKNOWN; không coi việc bổ sung logging là đã sửa lỗi sản phẩm. W07 LIVE tiếp tụcOnline/DemoReadOnly, không có cutoverW08.

Observer cuối:107Frontend testsPASS, gồm4ca diagnostics (privacy, assertion nguyên vẹn, bodypending, DOMpending). Reviewer riêng phát hiện probeDOM chưa có deadline; đã chặn1giây vàthêm regression, reviewer xác nhận đóng đúng lỗi probe. Screenshot tối đa5giây, lỗi lưu diagnostics không thay assertion gốc. Không dùng review/LOCAL để kết luận nguyên nhân banner trên hosted đã được giải quyết.
