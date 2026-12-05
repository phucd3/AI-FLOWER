# W07 CI — Independent Review Remediation

Ngày 06/12/2026. LOCAL/TEST ONLY. Baseline 5e5d15ca2ffb58655b6146c6c738d709f12accb4, nhánh codex/w07-security-hotfix.

**Owner release gate BLOCKED.** Các gate đã sửa theo hướng fail-closed. Backend hiện có chạy root và cả hai image thiếu HEALTHCHECK. Không miễn trừ finding, không sửa Dockerfile, SQL hoặc nghiệp vụ trong phạm vi CI này.

## CI-01 — Image evidence binding

PASS kiểm thử cục bộ. w07_evidence.py đọc Docker inspect và export config độc lập, ràng buộc daemon ID, SHA-256 config, ordered DiffIDs, full revision và linux/amd64. Không suy ra config digest từ daemon ID.

verify_pair đối chiếu inventory, producer binding, runtime/P2/Go, scanner receipts và sealed archive. Archive được kiểm checksum, config và hash byte giải nén từng layer theo đúng thứ tự DiffIDs. Chuyển job chỉ được đổi daemon ID khi canonical config và toàn bộ các trường còn lại khớp.

Trước sửa, năm regression trên baseline đều FAIL vì gate nhận bằng chứng không hợp lệ. Sau sửa, fixture hoàn chỉnh PASS; các mutation image A/scan B, đổi cả binding/runtime, hoán đổi Backend/Frontend, DiffIDs/revision/platform sai và workflow run khác đều bị từ chối.

## CI-02 — Go evidence completeness

PASS kiểm thử cục bộ. Caddy binary và build-info được trích lại từ chính runtime đang kiểm tra, không chạy ứng dụng. Binary SHA-256 bắt buộc 8a110cbac478ea547328c1942dc69f99176ef38dca5e97d1fe82aaee14801f49. Upstream source giữ commit 23ef0d17ecbf79da414e48e2918886d4d1356d34, Go 1.27.4.

Kiểm main module Caddy, graph/version/checksum với go.mod/go.sum, build-info, actual frontend identity và workflow context. govulncheck phải là v1.10.0, protocol v1.0.0, scan level symbol, đúng source/binary mode và DB không quá 48 giờ. Hash report, scanner build-info, zip DB và metadata được ràng buộc; metadata được đọc lại trong zip.

Lượt source/binary offline mới trên LOCAL d57d43b đều exit 0, cùng đúng 162 module. Fixture inventory không liên quan, binary/checksum/build-info/toolchain sai và bằng chứng thuộc binary khác đều bị từ chối.

## CI-03 — Fresh post-pull evidence

PASS logic cục bộ và orchestration mock. Chưa chạy GHCR thực tế. Mỗi lượt tạo thư mục scan-pre hoặc scan-post UUID mới; xóa pointer cũ trước bước có thể thất bại. Pointer chỉ được công bố khi đủ report và exit status.

Receipt bắt buộc đúng context, phase, scan ID, thời gian, subjects, toàn bộ file hash và từng exit status bằng 0. Coverage Python được đối chiếu inventory importlib.metadata với pip-audit, không cần pip trong runtime. OS và Dockerfile report phải có coverage thực. Post-pull ràng buộc hai registry manifest digest; không đọc rc-policy.json thay scan mới.

Missing OS exit/report, request rỗng, stale report, timeout/cancel/incomplete output và từng nonzero exit đều bị từ chối. Post-pull tiếp tục kiểm Go/P2/runtime producer và canonical identity consumer.

## CI-04 — Misconfiguration

Gate implementation PASS kiểm thử; **image release BLOCKED**.

Đã kiểm tùy chọn thực tế của Trivy 0.76.2. Dùng image-config-scanners misconfig/secret và lượt config riêng trên Dockerfile. Kiểm đúng Class=config, Type=dockerfile, ArtifactName của image và basename Dockerfile tương ứng; yêu cầu DS-0002/DS-0026 thực sự chạy, summary và từng status PASS. Thiếu trường Misconfigurations không được xem là sạch.

Finding thực tế trên hai LOCAL image d57d43b:

- Backend: DS-0002 HIGH, default user root; DS-0026 LOW, thiếu HEALTHCHECK.
- Commercial Frontend: DS-0026 LOW, thiếu HEALTHCHECK.
- Trivy trả exit 0 khi có các finding này; policy mới đọc status và chặn đúng.

Trivy config không chứng minh quyền filesystem hiệu lực, capability hoặc security options của deployment. Những phần này được kiểm bằng runtime contract Docker TEST. Railway cần nghiệm thu riêng sau phê duyệt; không truy cập LIVE trong lượt này.

## CI-05 — Runtime contract

PASS LOCAL. Bắt buộc UID 10001, listeners 8080/8081, restart, graceful shutdown, SPA/API/media/WebSocket/callback, network isolation, maintenance headers, health/readiness, filesystem permissions, cap-drop ALL, no-new-privileges và không publish port.

P2 proof bắt buộc 14 bước, không wallet overlay, Demo chặn ghi và Recovery callback 503/retry. Critical gates/probes không dùng assert có thể bị tắt bởi Python -O. Negative test xóa/thay từng trường runtime đều từ chối.

Docker TEST mới: P2 14/14, candidate lifespan, ready, Demo checkout 403, callback 503, Recovery health 200/readiness 503 PASS; Caddy restart/shutdown/routing/permissions PASS. Đây là LOCAL loopback mô phỏng, không phải Railway certification.

## CI-06 — Final security review

PASS các kiểm tra cục bộ đã thực hiện; remote hooks/automation NOT_CHECKED và CI/GHCR chưa chạy.

- Workflow duy nhất đã được rà. Không có lệnh deploy Railway hoặc deploy hook. Giữ concurrency group checkout-location-release-regression, cancel-in-progress=false. W07 fail khi OS scan lỗi; nhánh khác giữ hành vi cũ.
- Chỉ registry Owner-dispatch nhận packages:write. Upload archive chỉ sau chứng nhận; job test không nhận quyền ghi.
- Hai Gitleaks dir finding là template OTP trống tại backend/.env.academic-demo.example:7 và ví dụ Boolean tại docs/COMMERCIAL_PILOT.md:36, đã đối chiếu source. Không thêm ignore. Git scan ancestry baseline: 206 commit, 0 finding.
- Tag full-SHA khác config bị từ chối trước push; retry cùng artifact dùng lại digest. Sau scan kiểm tag vẫn trỏ đúng manifest. Mock kiểm thành công, scan lỗi, tag xung đột và tag bị thay sau publish.
- Registry token chỉ qua stdin, Docker auth trong thư mục tạm; không truyền token cho scanner. Lưu attempted/observed digest dạng NOT_CERTIFIED bằng atomic replace để nhận diện publish một phần; không tự xóa artifact.
- Raw scan reports chỉ upload sau mọi gate thành công. Khi lỗi chỉ upload chẩn đoán allowlist ID/severity/context và từng stage outcome, không có log text. Regression kiểm không lộ config Env, code excerpts hoặc matched material; JSON attempt bị ghi dở vẫn có diagnostic.
- Export/load/push/pull/scanner có timeout và giới hạn archive/layer. Các thư mục tool/scanner/auth tạm được thu hồi. Container TEST được stop/remove. Runner ephemeral chịu trách nhiệm xóa archive dang dở khi job bị hủy cứng.
- GHCR không có compare-and-swap cho tag trong cơ chế này. Concurrency workflow ngăn hai run cùng repository; quyền publisher bên ngoài vẫn cần kiểm soát. Deploy chỉ được dùng digest đã chứng nhận.

## Kết quả và bằng chứng

Thư mục local C:/AI-FLOWER.tmp/w07-ci-review-remediation/. Không đưa archive, báo cáo LIVE hoặc credential vào Git.

Lệnh kiểm thử chính từ Git root:

- python -m unittest discover -s .github/scripts/tests -v
- python -O -m unittest discover -s .github/scripts/tests -q
- Cùng unittest chạy bằng Python 3.12.16 của image Backend với network none, filesystem read-only, tmpfs riêng.
- python .github/scripts/w07_p2_contract.py và w07_runtime_contract.py với immutable LOCAL image IDs và context TEST tổng hợp.
- actionlint với ShellCheck trên checkout-address-release-regression.yml; ShellCheck và bash -n trên ba Bash script bị ảnh hưởng.
- Gitleaks v8.30.0 pin digest, network none, redact=100; dir scan cây hiện tại và git scan ancestry baseline.

Tệp thay đổi gồm workflow, demo_public_images.sh, rc_security_scan.sh, các script w07_bind/certification/evidence/go_record/go_scan/scan/seal/registry/runtime_contract/p2_contract/diagnostics, hai runtime probes và bộ unittest/fixture W07. Danh sách đầy đủ nằm trong changed-files.txt và review.patch của bàn giao.

- before.log: 5/5 regression FAIL ở baseline, xác nhận lỗi gate.
- unit-final.log và unit-optimized.log: 50/50 PASS trên Windows thường và Python -O sau bản sửa cuối.
- unit-linux.log: 50/50 PASS trên Python 3.12.16 trong runtime Linux, network none.
- actionlint.log và shellcheck.log: exit 0, YAML/expression/shell syntax.
- independent-docker-observation.json: cả hai daemon ID khác config digest; actual Caddy hashes.
- real-seal.log: byte gzip layer/config/DiffIDs/revision/platform của archive LOCAL d57d43b khớp.
- go-source.jsonl, go-binary.jsonl, các file exit và go-and-config-validation.log: graph 162 module PASS.
- p2-contract.json/log và runtime-contract.json/log: Docker TEST thực tế.
- backend-config.json, frontend-config.json, config-policy-rejections.json: misconfiguration và policy từ chối.
- gitleaks-current.json, gitleaks-history.json và file exit: báo cáo đã redact.
- final-metadata.json, review.patch, diff-stat.txt: full SHA local, trạng thái và diff sau commit.

Các lượt Docker trên image d57d43b dùng context workflow tổng hợp, scope được ghi rõ. Không gán chúng cho GitHub run hoặc registry digest mới. Thay đổi chỉ CI/tooling/tài liệu; image cho SHA tương lai vẫn phải build, scan và chứng nhận đầy đủ.

Warning/giới hạn còn mở:

- Trivy dùng checks nhúng của bản pin khi skip-check-update; warning cache checks chưa tải có chủ đích, không bỏ check bắt buộc.
- Thử source scan với filesystem hoàn toàn read-only thất bại vì Go build cache không ghi được. Đã giữ bằng chứng fail; lượt disposable writable, network none sau đó exit 0. Production source scanner cần vùng cache ghi được.
- Pip thông báo có bản mới khi cài formatter tạm; không đổi dependency ứng dụng.
- Technical debt đã ghi trước gồm bundle bản đồ và Python dependency chưa khóa hash toàn graph vẫn mở, không được miễn trừ trong báo cáo này.
- Hook/auto-deploy bên ngoài repository chưa kiểm lại vì LOCAL/TEST ONLY. Báo cáo không cấp quyền push.
- Không có GitHub run ID, GHCR digest hoặc Railway certification mới.
- Nếu checkout lỗi trước khi có script hoặc run bị cancel, diagnostic script không chạy; GitHub step logs là bằng chứng cho lỗi runner/checkout/cancel.

## Final Critical Review và điểm dừng

Hai reviewer riêng đã kiểm diff production. Các lỗi phát hiện thêm gồm request envelope rỗng, scope misconfig, package coverage, HEALTHCHECK NONE, raw artifact exposure, chẩn đoán lỗi sớm và attempt JSON ghi dở đã được sửa, thêm regression. Kết quả review cuối được lưu trong bằng chứng bàn giao.

Reviewer cuối đã xác minh lại delta sửa chẩn đoán và không tìm thấy blocker mới. CI-04 vẫn BLOCKED; 50 test cục bộ không thay thế hosted CI hoặc registry certification.

Không đổi ứng dụng Backend/Frontend, Caddy source/Dockerfile, 28 SQL, provenance, schema hoặc dữ liệu nghiệp vụ. Không đưa W08 vào hotfix.

Commit cục bộ và full unified diff/stat được xuất sau commit vào thư mục bằng chứng. Không sử dụng SHA baseline làm SHA nghiệm thu.

**Kết luận BLOCKED trước push/publish.** Cần Owner duyệt sửa runtime DS-0002/DS-0026, nghiệm thu image trên SHA mới và kiểm trigger từ xa trước quyết định push. Giữ W07 Demo Read-Only, P2 14/14, #4–#6 REVIEW_REQUIRED. Public Wallet tiền thật NO-GO; LEGAL/PAYMENT-PROVIDER BLOCKED.
