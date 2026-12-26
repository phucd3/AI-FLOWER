# Báo cáo kiểm thử bản nộp AI Flower

## Tính toàn vẹn và dependency

- Đối chiếu đủ 1.038 tệp nội dung với manifest và SHA256 của bản nền `AI-FLOWER-UNIFIED-SOURCE-20261226`. Kiểm tra có mã frontend/backend, 141 tệp SQL, các mô-đun AI, MIS, ảnh Academic và `locations.js`.
- Phân tích cú pháp 452 tệp Python theo ngữ pháp 3.12. Kiểm metadata của 17 dependency trực tiếp đã cài. Phiên bản thoả các ràng buộc khai báo và metadata có hỗ trợ Python 3.12. `pip check` của môi trường kiểm tra không ghi nhận phụ thuộc hỏng. Backend chưa có lockfile đầy đủ.
- Đối chiếu `package.json` và npm lockfile v3. 136 bản ghi package có URL npm registry và integrity SHA-512. Lượt `npm ci --offline --include=optional --ignore-scripts --no-audit --no-fund` cài 103 package cho Windows x64 từ cache.
- Rà danh mục tệp và các mẫu cấu hình. ZIP dùng danh sách nguồn cho phép, loại môi trường thực, dump, log, cache, dependency đã cài và artifact runtime. Biến khóa trong mẫu để trống hoặc dùng placeholder. Bản nền có ghi nhận kiểm secret-pattern trước đó trong [trạng thái tích hợp](INTEGRATION_STATUS.md). Lượt này không chạy scanner mới.

## Kiểm thử đã thực hiện

| Phạm vi | Lệnh hoặc bằng chứng | Kết quả |
| --- | --- | --- |
| Frontend | Node.js 24.21.0, `node --test 'test/*.test.js'` | **206 PASS**, 0 FAIL, 0 SKIP. |
| Backend | Python 3.14.7, toàn bộ 151 tệp pytest ngoài thư mục `tests/integration`, chia hai nhóm. Mỗi nhóm dùng SQLite fixture trong thư mục tạm và khóa phiên riêng. | **1.988 PASS**, 0 FAIL, 537 SKIP, 54 subtest PASS. Hai nhóm đạt 1.135/213 và 853/324 PASS/SKIP. |
| Hồi quy trực tiếp | 8 tệp điều phối, COD, payOS, full demo và cấu hình LIVE | **146 PASS**, 0 FAIL, 16 SKIP, 42 subtest PASS. Các ca này đã nằm trong tổng Backend. |
| Website | HTTPS ẩn danh và Chrome desktop/mobile emulation trên website đang phục vụ | Apex snapshot đạt đọc catalog và chi tiết. Bộ lọc, đăng nhập và Protected TEST chưa đạt. [Bằng chứng](docs/WEBSITE_STATUS.md) |
| Build/OCI | Vite production build và Docker release | **BLOCKED** theo Security Hold. |

Lượt Backend đầu chạm timeout 300 giây. Lượt khoanh vùng tái hiện hai lỗi fixture phân công tuyến do thiếu `Session.info` và một lỗi fixture ảnh pickup ghi sai thứ tự sự kiện. Sau khi sửa fixture và giữ nguyên assertion, lượt hồi quy trực tiếp và hai nhóm đầy đủ ở trên đều thoát mã 0. Các ca SKIP chưa có bằng chứng PASS, gồm các ca yêu cầu PostgreSQL.

## AI và thanh toán

- SigLIP2 Q4 ONNX chạy thật trên CPU cục bộ với trọng số khớp SHA256 ghim `03e61be280fb24114facd87a1e1e6b2b654aad49845686da2f930c72740914aa`. Mô hình tạo vector 768 chiều cho 18 ảnh độc lập. Trong 10 truy vấn leave-one-out có ảnh cùng loài để đối chiếu, 4 ảnh đứng đầu đúng loài. Precision@1 đạt 40%, Recall@5 đạt 70%, thời gian inference p50 244 ms và p95 263 ms. Mẫu nhỏ này chưa đạt cơ sở nghiệm thu nhận diện loài hoặc truy xuất catalog. Camera/crop, index pgvector và Assistant nối tồn kho trên Protected TEST vẫn chưa chạy. [Hợp đồng và benchmark trước đó](docs/AI_ZERO_COST_OPERATIONS.md)
- payOS có mã tạo link, webhook, đối soát và kiểm soát trạng thái đơn. Chưa xác nhận QR merchant thật, delivery/replay webhook thật hay concurrency trên PostgreSQL. Lượt này dùng fixture, không dùng credential vận hành và không phát sinh giao dịch.
- Source từ chối cấu hình bật đồng thời tìm ảnh standalone LIVE và public payOS. Hồi quy đã kiểm tình huống này với cả hai trạng thái operational guard. Phần thực thi tài chính và operational guard giữ nguyên, có review độc lập. [Sổ kiểm tra](BUSINESS_LOGIC_AUDIT.md)

## Cổng còn mở

Build trên runner tin cậy, migration thử và kiểm thử ghi trên PostgreSQL TEST đã xác minh, E2E bốn vai trò, điện thoại thật, kiểm camera/crop và truy xuất catalog, xác nhận provider sandbox và chứng nhận phát hành đều còn mở. Giữ Security Hold. Lượt bàn giao này không phát sinh chi phí, giao dịch, migration LIVE, thay đổi DNS hoặc reboot.
