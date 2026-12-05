# W07 Security Hotfix — CI workflow remediation

## Phạm vi và kết luận

Baseline d57d43bb3a01a27cdc100e7630679f184f2166ef. Nhánh codex/w07-security-hotfix. Diff giới hạn trong .github và báo cáo này. Source ứng dụng, Dockerfile, Caddyfile, 28 SQL, manifest và chính sách tài chính không có diff.

**LOCAL workflow checks PASS. GitHub CI và GHCR certification NOT_RUN. Phát hành BLOCKED.** Public Wallet tiền thật NO-GO. LEGAL/PAYMENT-PROVIDER BLOCKED.

Full SHA cuối, diff thống nhất và danh sách tệp được xuất sau commit tại C:/AI-FLOWER.tmp/w07-ci-remediation/source-reference.txt và review.patch. Bằng chứng giữ cục bộ trong cùng thư mục.

## Workflow và phân quyền

- Thêm đúng trigger hotfix và điều kiện Final RC tương ứng. Job publish cũ giữ nguyên nhánh đích. Hotfix không mở Wallet rehearsal của nhánh W07 release candidate.
- Mặc định contents read. Certification kiểm đủ ba needs secret-scan, backend-unit và regression với result success. Skipped, cancelled, pending, thiếu job hoặc failure đều đóng cổng.
- Publish cần workflow_dispatch, publish_hotfix=true, đúng nhánh/repository và actor repository owner. Mặc định false. Chỉ job registry có packages write.
- Job đọc không upload archive image. Archive chỉ chuyển sau kích hoạt publish của Owner. Báo cáo dùng allowlist phần mở rộng, không bao gồm tar hoặc secret report thô.
- Không có lệnh deploy Railway hoặc hook LIVE trong workflow. Metadata auto-deploy phía dịch vụ cần xác minh riêng trước push.
- Actions official được đối chiếu git ls-remote trước khi ghim full SHA. Không thêm cơ chế cache image/scan. npm ci tiếp tục kiểm integrity của lockfile.
- Các export che lỗi command substitution được tách thành assignment/export. Biến vòng lặp không sử dụng đã đổi tên. .github/.gitattributes khóa LF cho shell, YAML và Python.

## Pre-publish

Clean build bằng Dockerfile Commercial, giữ điều khoản v2 và operator đã duyệt. Cổng bắt buộc gồm Backend/Frontend/PostgreSQL regression, Commercial/Academic build, P2 compatibility, Trivy full OS/library, SBOM, secret scan, source/binary govulncheck và runtime contract.

Trivy được tải theo checksum đã pin. DB phải tồn tại, chưa quá NextUpdate, không quá 24 giờ và không thuộc tương lai. Gate bổ sung từ chối mọi vulnerability/secret/misconfiguration chưa xử lý, thiếu OS/library inventory hoặc config/DiffID sai. npm total phải bằng 0. Script scanner lỗi không được tạo PASS.

Caddy source stage giữ upstream 23ef0d17ecbf79da414e48e2918886d4d1356d34, archive 49de1f8c7648455636cae3c02830307ff49a37cf5526a10ef7d4ce0f440601fa và Go image sha256:70bd7ddea8b6cbe5d6943cde279d6b67feb10cc924fb9100d1d8757c1575b280. Binary bắt buộc 8a110cbac478ea547328c1942dc69f99176ef38dca5e97d1fe82aaee14801f49. Module graph được xác minh bằng go mod verify. Govulncheck v1.10.0 provision qua GOSUMDB, ghi build-info. Source và binary phải scan exit 0, có module inventory, đúng mode/version và DB metadata không quá 48 giờ. Snapshot checksum được lưu. Scanner chạy không mạng sau provisioning.

P2 contract tạo PostgreSQL TEST với network none, role và DB mới. Kiểm 14/14, chưa có Wallet overlay, startup schema, Demo checkout denial, Recovery health/readiness và webhook 503 kèm Retry-After dương. Không giả mạo provenance. Credential TEST truyền stdin.

Caddy contract dùng lệnh hold lưu từ W07, kiểm UID 10001, listener 8080/8081, state/config/cache/autosave/CA, SPA/API/media/WebSocket/callback, restart và SIGTERM. Routing upstream là fixture. Backend guard được kiểm riêng trên image thật với P2.

## Post-publish thiết kế

1. Kiểm cả hai archive trước push đầu tiên bằng checksum, layer audit, full revision, config và ordered DiffIDs.
2. Tag riêng w07-sha-FULL_SHA. Tag đã tồn tại phải trùng nội dung, nếu khác thì dừng. Không ghi đè tag phát hành cũ.
3. Sau push kiểm raw manifest SHA, config và descriptors. Tải trực tiếp từng blob ẩn danh qua GHCR HTTP, kiểm hash và size để loại ảnh hưởng Docker cache.
4. Pull theo digest bằng Docker config trống. Kiểm linux/amd64, config và DiffIDs. Lưu manifest digest cùng thứ tự compressed layer descriptors.
5. Quét lại toàn bộ cặp image sau pull, SBOM và secret. Chỉ ghi certification PASS khi cả hai đạt. Lỗi sau khi push một phần không tạo cặp đủ điều kiện triển khai.

GHCR token giữ trong bộ nhớ, truyền stdin cho login với Docker config tạm, bị loại khỏi môi trường trước subprocess khác. Secret scan thô nằm trong thư mục tạm và được xóa. Artifact transfer dùng tên full SHA và run_attempt của cùng workflow run.

## Kiểm thử thực tế

| Cổng | Kết quả | Bằng chứng LOCAL |
| --- | --- | --- |
| YAML/expressions/job permissions | PASS | actionlint 1.7.7 exit 0, ShellCheck 0.11.0 |
| Bash syntax và ShellCheck | PASS | Cả ba shell script exit 0 |
| Positive/negative contracts | PASS | 14 unittest, không skip, ResourceWarning nâng thành lỗi |
| Job skip/hủy/lỗi và thiếu proof | PASS | Test đủ tập mandatory jobs, không publish khi thiếu evidence |
| DB/scanner/identity fail closed | PASS | DB quá hạn/tương lai, mọi severity, secret, thiếu library, config/layers/SBOM lệch |
| Registry giả lập | PASS | Đủ cặp thành công, digest/blob sai, branch sai và lỗi scan sau pull |
| Go source và binary thực | PASS | Hai exit 0, stream parser xác minh mode, inventory, freshness |
| Caddy runtime thật | PASS | Dual listener, UID, routing, restart và shutdown |
| Backend P2 TEST thật | PASS | 14/14, Demo, Recovery và Retry-After |
| Source secret scan | REVIEWED | Hai khớp baseline đã đối chiếu, không thêm ignore |
| GitHub CI trên SHA mới | NOT_RUN | Chờ phê duyệt push |
| GHCR thật và scan registry digest | NOT_RUN | Không publish trong nhiệm vụ này |
| Phát hành Railway | BLOCKED | Cần quyền và bằng chứng riêng |

Lệnh đã dùng gồm python -W error::ResourceWarning -m unittest discover -s .github/scripts/tests -v, actionlint với ShellCheck, bash -n, ShellCheck, w07_p2_contract.py và w07_runtime_contract.py. Log tại C:/AI-FLOWER.tmp/w07-ci-remediation. P2/runtime sử dụng image W07 d57d43b đã chứng nhận vì ứng dụng không thay đổi. Chưa có image mang revision commit CI mới. Không công nhận toàn bộ regression ứng dụng hoặc build clean GitHub đã PASS trên SHA mới.

## Supply chain và warning

| Action | Ref xác minh | Full SHA |
| --- | --- | --- |
| actions/checkout | v7.0.1 | 3d3c42e5aac5ba805825da76410c181273ba90b1 |
| actions/setup-python | v7.1.0 | 6d4fd22b20465ccc0f7354476588e8df7c9ca0e0 |
| actions/setup-node | v7.1.0 | 949feb2413d6458794dcd2491c4babbbce0c15c1 |
| actions/upload-artifact | v4 | ea165f8d65b6e75b540449e92b4886f43607fa02 |
| actions/download-artifact | v4 | d3f86a106a0bac45b974a628896c90dbdf5c8093 |

- Lint đầu tìm CRLF, export che return code và biến không dùng. Đã sửa, lượt cuối sạch.
- Nonce WebSocket mẫu bị Gitleaks nhận thành generic API key. Đã dùng nonce ngẫu nhiên đúng chuẩn và kiểm lại routing. Hai khớp cũ tại template OTP rỗng và tài liệu Boolean còn trong report đã che dữ liệu. Không thêm ngoại lệ scanner.
- HTTPError 404 trong mock từng gây ResourceWarning. Đã close response và chạy test với warning thành lỗi.
- Govulncheck trả stream pretty-printed, parser dùng raw_decode. Không giả định mỗi dòng là một object.
- Rerun riêng registry với run_attempt mới thiếu archive sẽ dừng. Sử dụng rerun all jobs hoặc dispatch mới để chứng nhận lại cặp.
- Cancel không tạo PASS. Nếu registry đã nhận một image thì cặp vẫn chưa đạt. Retry kiểm tag tồn tại và từ chối nội dung khác.
- Vite map chunk lớn, repo APK/Python biến động, Backend UID mặc định và toàn image chưa tái lập từng byte là giới hạn runtime đã ghi ở W08.4.5. Cổng scan đúng artifact mỗi lần build tiếp tục bắt buộc.
- Metadata auto-deploy Railway, registry thực tế và đầy đủ GitHub regression còn mở. Không tự miễn trừ.

## Final Critical Review

Reviewer riêng phát hiện upload archive khi chưa chọn publish, Docker cache che anonymous access, thiếu ràng buộc P2/runtime và assertion Retry-After. Đã sửa và kiểm thử lại. Reviewer chạy độc lập 14/14 test PASS, xác nhận không có diff backend/frontend và chấp nhận commit LOCAL. Không có bằng chứng CI/GHCR thực tế.

Owner cần kiểm full SHA và unified diff trước quyền push. Cutover Railway cần checkpoint và phê duyệt riêng. P2 14/14, Demo Read-Only, #4–#6 REVIEW_REQUIRED và LEGAL/PAYMENT-PROVIDER BLOCKED theo hồ sơ, không có thao tác LIVE trong nhiệm vụ này.
