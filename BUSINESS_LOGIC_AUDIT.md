# Sổ kiểm tra bàn giao AI Flower

## Tiền kiểm khôi phục website · 25/12/2026 ICT

| Mức | Phát hiện đã xác minh | Trạng thái |
| --- | --- | --- |
| P0 | Origin TEST không nghe cổng `127.0.0.1:18089`, metrics connector TEST không nghe `20242`, Docker Desktop đang dừng. HTTPS từ ngoài tới /ready, API sản phẩm, cổng đăng nhập và yêu cầu WSS Upgrade cùng trả 530/1033. Apex /ready vẫn trả 200 Public Read-only. | **BLOCKED**. Origin và connector TEST cần môi trường tin cậy. |
| P0 | 132 test PostgreSQL và 48 test payOS fixture chạy trong `AIFlowerRuntime` WSL2 trên cùng Windows đang Security Hold. Bằng chứng này là chẩn đoán, phạm vi nguồn chạy qua mount của Windows. | **BLOCKED** cho build và chứng nhận candidate hiện tại. |
| P1 | Railway staging còn hai volume và bốn service Offline. PostgreSQL Academic Sleeping, ứng dụng Academic Offline. Danh mục backup Railway trống. Media backend staging cấu hình `sleep 900` cho mục đích export. | **BLOCKED** làm origin thay thế. Giữ trạng thái dịch vụ và volume. |
| P1 | Chẩn đoán Assistant với catalog snapshot và biến thể fixture. Yêu cầu 20 bông với tổng dưới 450.000 ₫ vẫn nhận lựa chọn 550.000 ₫ và 590.000 ₫ vì kiểm giá một bó. | **FAIL** chẩn đoán nghiệp vụ. Chưa sửa runtime trong lượt tiền kiểm hạ tầng. |
| P2 | Assistant hiểu “dịp 8/3” là ngày giao đã qua và bỏ sản phẩm có nhãn phù hợp. | **FAIL** chẩn đoán nghiệp vụ. Cần tách dịp tặng và ngày giao trong ca này. |

SigLIP2 Q4 với 100 ảnh truy vấn mới thuộc năm loài của TF Flowers đạt 77/100 Top-1 ở gallery 18 ảnh và 94/100 ở gallery 58 ảnh đã cố định. Kết quả cùng miền dữ liệu với tập đối chiếu. Camera, crop, ảnh hỗn hợp, ảnh ngoài miền và tìm trên catalog thật chưa được nghiệm thu.

Restore checkpoint lịch sử đã kiểm 97 bảng, 55 sequence, 57 media và 11 bất biến tài chính trên đích cô lập. Khóa khôi phục độc lập, diễn tập máy thứ hai và đối soát toàn bộ sổ merchant/hàng đợi webhook còn mở. Giữ cutover và giao dịch payOS thật ở trạng thái **NO-GO**.

## Tích hợp handoff AI và payOS vào cây phát triển

Đã xác minh CRC của handoff, SHA256 của patch và ZIP PARTIAL, rồi kiểm cả sáu đường dẫn trước và sau khi áp patch thuận/ngược trên preimage. Hai tệp khác preimage được đối chiếu và tích hợp có chọn lọc từ ZIP FINAL. SHA256 của ZIP FINAL được đối chiếu lại sau tích hợp.

| Mức | Phát hiện và xử lý | Bằng chứng |
| --- | --- | --- |
| P1 | Tìm ảnh LIVE cần giao dịch chỉ đọc độc lập với operational guard. Cấu hình AI nay cho phép profile Commercial LIVE đã đủ điều kiện chạy tìm ảnh và public payOS. Profile có operational guard tiếp tục chặn public payOS. | Agent độc lập rà diff quyền, middleware và validator. PostgreSQL 16.16 + pgvector 0.8.7 trên fixture cô lập đạt 132 test và 42 subtest. Rerun hai chế độ guard đạt 2/2. Khách ẩn danh 401, Seller/Driver/Admin 403, Customer hoạt động 200. PostgreSQL báo `READ ONLY` và `REPEATABLE READ`, từ chối UPDATE và giữ số đếm đơn/giao dịch ví. |
| P2 | Assistant từng có thể gợi ý sản phẩm sai dịp và trả mẫu giá cao trước trong câu hỏi so giá ở đường semantic. | Assistant Commercial lọc theo nhãn dịp trên catalog, ưu tiên yêu cầu mới nhất và xếp theo giá thấp nhất của biến thể đã lọc ở API. Sáu mô-đun fixture đạt 144 PASS, gồm tám ca mới về dịp, ngữ cảnh, ngân sách, giá và tồn kho thay đổi. |
| P1 | Top-1 trên benchmark 10 truy vấn từng đạt 40%. Q4, FP16 và FP32 đạt 4/10 trên cùng tập đối chiếu, Q8 đạt 1/10. | Với Q4 và cùng truy vấn, thêm 40 ảnh đối chiếu sau khi loại ảnh trùng và kiểm tra ảnh gần trùng nâng Top-1 cùng loài lên 10/10. Phạm vi chỉ gồm năm loài. Giữ model production và chờ kiểm trên catalog. |
| P0 | Protected TEST vẫn trả HTTP 530 / Cloudflare 1033. Apex trả 503 ở các đường dẫn bốn vai trò, bộ lọc danh mục, MIS và đăng nhập. | TLS apex hợp lệ và catalog snapshot trả tám sản phẩm. Cổng phục hồi connector/origin TEST và UAT website còn **BLOCKED** trong Security Hold. |

Hồi quy cuối trên 152 tệp test ngoài thư mục integration đạt 2.011 PASS, 0 FAIL, 538 SKIP và 54 subtest PASS ở hai nhóm SQLite fixture cô lập. Suite payOS trên PostgreSQL riêng đạt 48 PASS, gồm 16 ca PostgreSQL về webhook, đồng thời, đối soát, hủy và giải phóng tồn kho. Provider dùng fixture và container chỉ có loopback. MIS qua ASGI fixture đạt 5/5 ca phân quyền, bao gồm guest, Customer, Seller, Driver và Admin. Cổng payOS thật và UAT MIS trên website còn mở.

## Lịch sử bản nộp FINAL

Phạm vi là bản sao bàn giao của `AI-FLOWER-UNIFIED-SOURCE-20261226`. [Kết quả kiểm thử](TEST_REPORT_FINAL.md)

| Mức | Phát hiện và xử lý | Trạng thái |
| --- | --- | --- |
| P0 | Tên miền chính phục vụ catalog snapshot. Bộ lọc danh mục, API readiness đầy đủ và đăng nhập không hoạt động trên profile hiện tại. Protected TEST trả 530/1033. | **BLOCKED** cho website đầy đủ. Cần connector TEST trên môi trường tin cậy và phê duyệt riêng trước cutover LIVE. |
| P1 | Standalone image search LIVE cần operational guard. Guard cấm public payOS. Cấu hình bật đồng thời trước đây nhận lỗi guard tổng quát. Backend nay từ chối trực tiếp tổ hợp và tắt capability tìm ảnh nếu nhìn thấy tổ hợp lỗi ở runtime. | Rà tĩnh độc lập xác nhận các rào tài chính giữ nguyên. Regression có cả hai trạng thái operational guard. |
| P2 | README bản nền dẫn tới thư mục patch đã loại khỏi gói, báo cáo cũ và đường dẫn tuyệt đối trên máy đóng gói. | Đã cập nhật hướng dẫn cài từ thư mục giải nén và liên kết tới bằng chứng hiện hành. |
| P2 | Hai test phân công tuyến dùng `RouteDB` thiếu thuộc tính `Session.info`. Ca kiểm ảnh pickup cũ tạo sự kiện sau phân công hiện tại nên fixture mô tả ảnh của lần phân công mới. | Đã bổ sung `info` cho fixture và đặt sự kiện ảnh trước phân công mới. Giữ các assertion gốc, mã vận hành giao hàng và guard tài chính. Agent độc lập đã đối chiếu diff. Hồi quy trực tiếp 146 PASS, toàn bộ suite offline 1.988 PASS. |

Agent độc lập rà cấu hình và payOS trên diff. Hash của `production_policy.py`, `payos_routes.py`, `payos_orders.py`, `limited_payos.py` và `payment_attempts.py` trùng bản nền. Agent riêng kiểm HTTPS và giao diện public snapshot. Phạm vi review chưa bao gồm release, credential custody hay giao dịch đã xác nhận bởi merchant.

Gate nghiệm thu phát hành, PostgreSQL 16 + pgvector, kiểm AI nối catalog trên trình duyệt, payOS thật và UAT bốn vai trò qua Protected TEST còn **BLOCKED**. Đã thực hiện chẩn đoán SigLIP2 offline bằng ảnh độc lập. Security Hold chặn build/chứng nhận trên máy hosting và chặn dùng credential tại đó. [Tình trạng website](docs/WEBSITE_STATUS.md)


## Rà soát độc lập bản bàn giao phát triển 25/12/2026

Phạm vi: bản sao 1.042 tệp được xác minh bằng manifest SHA256 của Owner. Không sửa bản nộp hoặc ba ZIP nguồn gốc. Không kết nối dữ liệu thật, không chạy migration, không gọi provider thật.

| Mức | Phát hiện | Trạng thái / bằng chứng |
| --- | --- | --- |
| P1 | Bản source-only thiếu `.github/scripts/w07_contract/hold.caddy`, làm test `test_complete_runtime_fixture_is_tracked_and_readable` thất bại. | **TESTED** ở phạm vi hợp đồng tệp. Khôi phục đúng Git blob `2f510cbe7cb16466bc3f5e820587854f4c1929fb` từ commit `fcad32bffeb3324fa3fa17ea9ee11d716e876e5a` đã đọc qua GitHub. W08 6 PASS / 1 FAIL trước sửa, 7 PASS / 0 FAIL sau sửa. Chưa chạy Caddy thực tế. |
| P0 | `app/config.py` yêu cầu private DB host hậu tố `.railway.internal`; `app/commercial_runtime.py` kiểm danh tính Railway và mount thật. Chuyển sang host tự quản cần hợp đồng runtime được phê duyệt và chứng nhận, không giả metadata Railway hay bỏ guard. | **BLOCKED** cho chuyển origin thương mại tự quản. Giữ nguyên mã bảo vệ. |
| P1 | Thiếu `docs/DEVELOPMENT_ACCEPTANCE.md` và `docs/DEPLOYMENT_RUNBOOK.md` trong gói source-only. | **BLOCKED** cho nghiệm thu vận hành theo runbook đầy đủ; không suy diễn tài liệu hiện hành từ nhánh cũ. |
| P0 | Container kiểm tra không có Docker, PostgreSQL, passlib, psycopg, pgvector; không phân giải được registry npm/GitHub/PyPI, npm cache trống. | **BLOCKED** cho build, chứng nhận OCI và kiểm thử tích hợp độc lập. Chưa push hay deploy. |

Kiểm độc lập: 455 tệp Python hợp lệ AST; package-lock frontend khớp package.json, 136 entry có integrity; mọi đường dẫn COPY local trong Dockerfile tồn tại; 31 test frontend AI/checkout đạt; W08 7, full-release profile 5, operational workflow 3, commercial UI workflow 2, review regression 5 đạt sau khôi phục fixture. Tổng 53 test đạt trong phạm vi đã chọn; không phải full regression hoặc chứng nhận phát hành. Kiểm sơ bộ mẫu secret không phát hiện chữ ký khóa riêng/token GitHub/AWS; 18 mẫu URL chứa thông tin xác thực nằm tại tệp fixture/test/CI, chưa phải Gitleaks hoặc kiểm lịch sử. Không coi kết quả này là phê duyệt đưa nguồn lên repository public.

Bản nguồn giữ SigLIP2 Q4 và Assistant đã sửa. Tập gallery benchmark 58 ảnh và embedding catalog production không có trong bàn giao source-only, vì vậy chưa chứng minh chất lượng 94/100 trên website. Giữ nguyên logic payOS, COD, webhook, đối soát và guard. Pilot payOS giới hạn Owner có sẵn trong source, nhưng chưa cấu hình hoặc kích hoạt. Railway staging còn backend/frontend/pgvector FAILED; migration chưa có deployment; commercial-live chưa có service. Cần trusted runner, origin phù hợp, dữ liệu và đối soát được chứng nhận trước pilot và cutover. Không phát sinh chi phí, không thay đổi DNS, secret, volume hay LIVE.
