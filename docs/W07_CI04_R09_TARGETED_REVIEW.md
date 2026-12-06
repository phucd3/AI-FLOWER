# W07 CI04-R09 — Targeted final review remediation

06/12/2026. LOCAL/TEST ONLY. Baseline bàn giao0bc31d31284eb64e15b5114a577aa580de524c89. Image source mới adc42cc1022e228fc798db06dc0eb9b3708a9acd, nhánh codex/w07-security-hotfix. SHA bàn giao cuối trong final-metadata.json (ngoài Git, tạo sau commit); không đồng nhất SHA tài liệu với SHA image đã build.

## Kết luận

R09 PASS: tái hiện trên image cũ/mới và kiểm chứng tương thích sau sửa. Chứng nhận pair image mới PASS LOCAL (fresh scan/binding/seal thường và-O, load lại archive). Owner release gate BLOCKED: chưa duyệt warning disposition, target volume/rollback chưa được kiểm, chưa hosted CI hoặc registry post-pull. Public Wallet NO-GO; LEGAL/PAYMENT-PROVIDER BLOCKED. Không push/publish, truy cập Railway/LIVE, migration, đổi volume, tạo/gửi lại OTP hay giao dịch thật.

Bằng chứng R09: C:/AI-FLOWER.tmp/w07-ci04-r09/. Chứng nhận image mới: C:/AI-FLOWER.tmp/w07-ci04-evidence/cert-r09-adc42cc1022e/. Context run2026120604 là LOCAL tổng hợp, không phải GitHub Actions. Bằng chứng e0 không được dùng để chứng nhận Backend đã đổi.

## R09 trước/sau và timezone matrix

Nguyên nhân P1: naive UTC DeliveryJob.otp_expires_at được _otp_for gọi timestamp(), Python diễn giải theo timezone tiến trình. CI04 đã thêm TZ=Asia/Ho_Chi_Minh dù W07 cũ mặc định UTC. Điều này đổi đầu vào HMAC của OTP đã cấp; đổi secret không giải quyết việc lệch epoch.

Chỉ sửa production Dockerfile: gỡ TZ mới thêm, giữ HOME/PYTHONDONTWRITEBYTECODE/non-root/CA/tzdata. Không sửa driver_service.py, OTP hash/expiration, phiên thực, tài chính hoặc SQL. Giờ Việt Nam vẫn lấy explicit timezone(+07)/zoneinfo ở logic nghiệp vụ. Không chuyển timezone runtime nhằm sửa cách hiển thị.

| Image/stage | Runtime timezone quan sát | Epoch naive so UTC | OTP fixture cũ | Trạng thái |
|---|---|---:|---|---|
| W07 immutable42cf... /revision31ee38d | TZ absent; tzname UTC/UTC; time.timezone0 | 0s | 4/4 MATCH | PASS compatibility baseline LOCAL |
| e0e9ca5 bị lỗi | TZ=Asia/Ho_Chi_Minh; +07/+07 | -25200s | 4/4 OTP_KEY_MISMATCH | FAIL, superseded for release |
| adc42cc đã sửa | TZ absent; UTC/UTC | 0s | 4/4 MATCH | PASS |
| Rollback sang chính W07 immutable sau OTP candidate | UTC/UTC | 0s | 4/4 MATCH | PASS timezone only; không chứng nhận media rollback |

Reproduction old-profile.json/regressed-profile.json và timezone-before.json, regression-before.txt. Gate mới thất bại trước sửa. Profile dùng code thực trong image, fixture tổng hợp, không DB/provider/network. Secret TEST ngẫu nhiên qua stdin, không trên argv/env Docker metadata hoặc log; OTP chỉ giữ digest fixture, không lưu mã/secret. Image cũ được dùng offline, không khởi động worker/provider.

Bốn mốc2026-12-06T16:59:59,17:00:00,23:59:59 và2026-12-07T00:00:00 (naive UTC). Xác minh OTP ngay trước hết hạn và đúng hết hạn; JWT hợp lệ trước1800s, từ chối đúng1800s; voucher ends_at vẫn inclusive theo hợp đồng hiện có và sau1microsecond bị từ chối; không đổi hợp đồng để làm PASS. Business date đổi ngày lúc17:00UTC (00:00ICT), không đổi tại UTC midnight. Scheduled08:00–09:00 ngày07/12 là01:00–02:00UTC; Express deadline+120phút. Financial day/month explicit+07, legacy financial timestamp vẫn UTC naive, receipt UTC có offset. Cả profile legacy/candidate/rollback phải bằng nhau, không chỉ boolean tổng hợp.

62 workflow tests PASS Windows/Linux thường và-O (59 trước+3 timezone); targeted test_w07_timezone.py chạy riêng3PASS. Negative missing profile, field, TZ, epoch/expired proof và đồng thuận sai timezone đều bị chặn. TTL session có oracle độc lập UTC+1800, không chỉ so hai giá trị cùng fixture tự báo. Mandatory proof được gọi trong CI04 và verify_pair, không chỉ chạy thủ công.

## Rà toàn bộ API thời gian

TIME_API_INVENTORY.md và time-api-inventory.json liệt kê154 callsite AST backend/app; rg text độc lập lưu time-api-rg.txt. Phân loại:

-83 API now/astimezone có zone tường minh;8 alias now trong onboarding/social_auth đã đọc helper UTC;3 loyalty utcnow helper UTC naive.
-53 func.now() là clock của database, không phải datetime.now() Python. Không đổi DB session timezone, schema, timestamp hay server default. Bằng chứng P2 mới kiểm startup/DB roles; chưa đọc DB timezone LIVE.
-3 timestamp còn lại: routes recency gắn UTC trước convert; payOS attempt và wallet funding expiration lấy timestamptz/aware UTC theo schema/contract. Không đổi chúng. Existing PostgreSQL payOS/funding regression vẫn được tham chiếu đúng scope.
-1 timestamp naive legacy là OTP; giữ môi trường UTC tương thích thay vì rewrite lịch sử.
-2 date.today(): Academic seed và nhánh inventory noncommercial. Không chạy trong Commercial branch; không đổi Academic. Đây là local-date dependency còn tồn tại, cần quyết định riêng nếu muốn chuẩn hóa Academic, chưa miễn trừ bằng R09.
-1 fromtimestamp có timezone.utc. Không tìm thấy Python localtime/mktime/naive fromtimestamp trong application source. API datetime/time/calendar alias đã rà; strftime chỉ định dạng giá trị có sẵn, không tự lấy local clock.

Inventory_service.business_date, delivery_service.delivery_window, MIS+07 và commercial_runtime daily limit đều dùng zone tường minh. dispatch_cutoff chuyển aware về UTC naive, clock UTC, điều kiện active_from giữ nguyên. Auth JWT/finance approval/location proof dùng aware UTC; voucher dùng _legacy_utc_now; receipt yêu cầu offset hoặc gắn UTC cho dữ liệu legacy. Nguồn datetime naive đầu vào ngoài hợp đồng vẫn cần validation nghiệp vụ tương ứng; báo cáo không khẳng định mọi hàm generic nhận mọi kiểu datetime đều timezone-independent.

Timezone image không chứng minh runtime variables ở Railway: trước cutover riêng, Owner phải đọc TZ/env/start-command và effective clock của deployment cũ/mới. Không thiết lập TZ=+07 hoặc mount /etc/localtime thay đổi UTC trong kế hoạch này. Không truy cập LIVE để đóng cổng đó.

## B. Commit identity và Docker context

Full diff e0e9ca5af4a8f3e383f3739e57719f4bf790d582 →0bc31d31284eb64e15b5114a577aa580de524c89 trong e0-to-0bc.patch; stat3files,+124/-1:

- .github/scripts/w07_ci04_contract.py: negative fixture nc thay BusyBoxhttpd không có sẵn, thêm progress log.
- BUSINESS_LOGIC_AUDIT.md: closure record.
- docs/W07_CI04_RUNTIME_HARDENING.md: hồ sơ.

git diff giữa hai SHA cho backend/ và frontend/ rỗng. Hai Docker context unchanged, gồm ignore/Dockerfile/source/lockfile. Không có application/SQL thay đổi bị giấu. Remediation từ0bc đếnadc chỉ đổi production backend/Dockerfile.commercial và CI timezone regression/audit; app, migrations và toàn Frontend vẫn không đổi. Frontend image được rebuild từ cùng SHA để giữ pair contract, dùng cache các layer không đổi; không gọi là clean no-cache build mới. Backend --no-cache, đúng digest base pin.

## C. Warning disposition — không tự miễn trừ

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

Gitleaks mapping cụ thể: source backend/.env.academic-demo.example:7–8 và docs/COMMERCIAL_PILOT.md:36; raw history39b35a4..:commercial_history_rehearsal.py:295 (idempotency label),083d577..:test_crm_mis_qa09.py:71 (ticket idempotency label),2d92e2a..:COMMERCIAL_PILOT.md:9 (VITE Boolean). Cả3 raw history đã có chính xác trong .gitleaksignore từ commit a9de3be, file giữ nguyên. Không đồng nhất history3 với source2; không che raw result hoặc tạo ngoại lệ mới. Báo cáo cũ history0 chỉ đúng policy đó, không phải raw scan không ngoại lệ.

## D. Volume/rollback — chỉ kế hoạch chờ duyệt

Năm fixture đều test PASS không có nghĩa năm volume tương thích. Chỉ fresh và owner10001 đúng quyền tương thích. Rootlegacy750, rootshared755/private600 và owner20002 bị từ chối đúng, cần Owner plan. Mọi byte/metadata seed giữ nguyên. Cổng Railway giữ BLOCKED.

Kế hoạch inventory CHỈ ĐỌC, CHƯA THỰC HIỆN: Owner duyệt project/environment/service/volume/mount chính xác; snapshot deployID/digest/UID/GID/start-command và effective TZ; stat mount/root/subtree/parent, numericUID/GID/mode, ACL, symlink/hardlink, thiết bị mount và inode. Không follow symlink ra khỏi mount. Kiểm directory traversal/executable quyền, effective groups, cap/security options và runtime có thể stat/read hay không; không thử ghi/xóa. Hash media được phép đọc và so manifest đã duyệt, giảm thiểu tên riêng tư trong báo cáo. Không đọc token/env secret; chỉ metadata allowlist. Lưu inventory mã hóa/private, không GitHub.

Nếu không tương thích, dừng để Owner duyệt riêng mapping ownership trên đúng subtree và checkpoint DB/media đồng bộ/restore. Chuẩn bị inverse mapping metadata và symlink exclusion; tuyệt đối không chown/chmod toàn volume, startupauto-repair hay777. Rollback cần xác minh đọc private files với contractcapabilities thực, mapping đã duyệt/metadata restore hoặc forward recovery; không giả định image root đọc được mọi file. Không chạy down tài chính hoặc restore đè giao dịch mới. R09 chỉ chứng nhận timezone rollback, không chứng nhận ownership rollback.

## E. Regression, image và điểm dừng

New image certification PASS LOCAL:

- Backend daemonID sha256:bf71a17d559c88f43b3edfce772c0c557357d65c8918b33d146a113c52328e14; OCIconfig sha256:f4828307d3509e31ae945334c4e60db1055e081ada4e76950ce063b2a56f2fdc;12 ordered layers.
- Frontend daemonID sha256:57b0caa31ff8bc4712db9b8dfd55ac1736f326073ef855f7bc9a6cffcd9ec546; OCIconfig sha256:324c8a9538db61ced0f37085738a1e97f0546da4fe983ea32de4d3506d27f56f;8 ordered layers.
- Cả hai linux/amd64, sourceadc42cc, USER10001:10001. Không đồng nhất imageID với OCIconfig hoặc registrymanifestdigest. Registrydigest NOT_ISSUED; chưa publish.
- Scan mới scan-pre-62f65d32c2594be6913fc439ebe74e74, mọi scannerexit0. Trivy0.76.2 OS/full/config/secret:0 findings ở mọi severity; actual DS0002/0026PASS. SBOM73/182 components. Audit Python34 package và npm0finding. Go source/binary v1.10.0 cùng162module,0finding; lấy Caddybinary/buildinfo từ Frontend mới. DBUpdatedAt05/12T19:07:50Z/NextUpdate06/12T19:07:50Z còn hạn khi scan (metadata trong report); GoDB04/12T21:12:45Z còn trong48h khi scan.
- Package inventory so e0không thêm/bớt phiên bản, package-delta.json; base pin/CA/tzdata giữ nguyên. Backend clean no-cache; Frontend cache không đổigraph nhưng scan actualimage mới, không dùng reportimagecũ.
- w07-artifacts.json chứa SHA256 hai archive; đã load lại và verify_pair/-O PASS, ràng buộcdaemon/config/orderedDiffIDs/fullrevision/runtime/P2/Go/Trivy/SBOM/timezone. Không sử dụng rc-policy cũ.29health/5volume/P214/DBoutage/Recovery/dualrouter/restart/shutdown0 đều PASS trên cặp mới. Timezoneproof có4boundary x3stage; malformedproof bị chặn. Lệnh script .github/scripts/w07_ci04_contract.py tự kiểm timezone và29health/5volume; .github/scripts/w07_p2_contract.py kiểm14P2/DBoutage/Recovery/Demo; w07_runtime_contract.py kiểm dual listeners/routing/nonroot/restart/graceful. verify_pair thường/-O phải yêu cầu timezone proof mới, không dùng rc-policy cũ.

Đã chạy62 workflow, bốn lượt Windows/Linux thường/-O, Backend1252PASS+12subtests/17PGskip được chạy riêng38payOS+25dispatchDemo; Frontend94PASS. Application/frontend/SQL không đổi; tái dùng bằng chứng full-stack bốn vai trò/BFCache/OTP/GPS/finance của e0 đúng phần app không đổi, không gán image identity cũ cho image mới. Delta timezone/actualimage có test riêng; không chạy lại toàn QA hoặc diễn tập giao dịch LIVE.

Không thay28SQL, P2manifest/schema6a2c62b hoặc wallet migrations. Runtime bị đổi phải có packageinventory, SBOM/Trivy/secret mới và binding/seal mới. Chưa có registry manifest digest. Không tuyên bố an toàn tuyệt đối hay PublicWalletGO từ scanner0.

Final Critical Review độc lập PASS LOCAL: reviewer riêng đối chiếu source, hash byte toàn bộ12/8 layer hai archive, OCIconfig/revision/TZ,26file freshscanreceipt, Trivy/SBOM/Go, timezone3profile, P2 và29health/5volume; xác nhận warning/history/source được phân biệt đúng. Bằng chứng external independent-review.txt. Không phát hiện blocker mới trong phạm vi LOCAL đã review; không thay phê duyệt Owner hoặc kiểm toán pháp lý. Danh sách warning và cổng Owner chưa đóng vẫn ngăn phát hành; chỉ được commit cục bộ, dừng trước push.
