# Railway Academic Demo · Final AI RC

Đích duy nhất là environment `academic-demo`. Bản đang phục vụ và Academic Demo Final RC ngày 27/11 là mốc rollback. Thay đổi Railway cần Owner duyệt sau khi đối chiếu gate. Giữ staging, production, DNS, private PostgreSQL, custom domain, Google OAuth, Google Registration allowlist, checkout DEMO và bốn vai trò theo baseline.

## Biến chính xác

Hồ sơ an toàn khi đóng gói và khi chạy regression dùng các giá trị sau ở backend. Các biến model/key/URL embedding và cosine để trống theo cấu hình hiện hành hoặc bỏ hẳn. Riêng cosine cần **bỏ hẳn** khi chưa có giá trị số đã nghiệm thu.

```dotenv
APP_ENV=academic_demo
AI_EMBEDDING_PROVIDER=openai_compatible
AI_GEMINI_EMBEDDING_ENABLED=false
AI_SEMANTIC_SEARCH_ENABLED=false
AI_HYBRID_RETRIEVAL=false
AI_GEMINI_LLM_ENABLED=false
AI_GEMINI_VISION_ENABLED=false
AI_GEMINI_SELLER_COPILOT_ENABLED=false
PAYOS_ENABLED=false
SOCIAL_FACEBOOK_ENABLED=false
```

Frontend build giữ `VITE_ACADEMIC_DEMO=true` và `VITE_API_BASE=/api/v1`. Giữ hai origin HTTPS đã duyệt, proxy secret, private DB binding, callback và allowlist. Giá trị allowlist dùng mảng JSON, ví dụ định dạng `["tester@example.com"]`. Ví dụ không thay địa chỉ được phép hiện có.

Profile thử embedding trong bản sao Academic sau khi Owner cho phép. Bật embedding trước để Admin reindex trong khi public search vẫn tắt.

```dotenv
AI_EMBEDDING_PROVIDER=gemini
AI_GEMINI_EMBEDDING_ENABLED=true
AI_EMBEDDING_MODEL=gemini-embedding-2
AI_EMBEDDING_VERSION=gemini-retrieval-academic-v1
AI_EMBEDDING_DIMENSIONS=1536
AI_EMBEDDING_TIMEOUT_SECONDS=5
AI_EMBEDDING_CANDIDATE_LIMIT=100
AI_EMBEDDING_DAILY_LIMIT=20
AI_GEMINI_EMBEDDING_RPM=5
AI_SEMANTIC_SEARCH_ENABLED=false
AI_HYBRID_RETRIEVAL=false
```

Ở backend service Variables, thêm `AI_EMBEDDING_API_KEY` bằng key hiện có, rồi chọn **Seal** trong menu của biến. `AI_EMBEDDING_URL` phải trống. Giá trị quota trên là trần pilot, giảm theo AI Studio trước khi thử. Cấu hình kiểm thử này dành cho một replica và một worker. Bộ đếm và cache runtime theo process, nên project quota vẫn là giới hạn chung gồm các runner và mọi thiết bị dùng key. [Railway Variables](https://docs.railway.com/variables#sealed-variables) · [Gemini quota](https://ai.google.dev/gemini-api/docs/rate-limits)

Sau khi có ngưỡng cosine được đo trên **namespace Academic mới**, nhập giá trị số vào `AI_EMBEDDING_MIN_COSINE` rồi thử `AI_SEMANTIC_SEARCH_ENABLED=true`. Giá trị 0,737284 của benchmark trước thuộc namespace và bộ câu khác. Nếu semantic qua gate, thử riêng `AI_HYBRID_RETRIEVAL=true`. Vision được giữ tắt trong cả hai bước.

Generation dùng một secret backend riêng `AI_GEMINI_API_KEY` được Seal theo cùng quy trình. Model runtime trong code là `gemini-3.1-flash-lite`. Giới hạn pilot `AI_GEMINI_GENERATION_RPM=3`, `AI_GEMINI_GENERATION_RPD=24`, `AI_GEMINI_GENERATION_INPUT_TPM=12000`; mỗi lượt dành 4.096 input token trong bộ đếm cục bộ. Bật từng cờ `AI_GEMINI_LLM_ENABLED`, `AI_GEMINI_VISION_ENABLED`, `AI_GEMINI_SELLER_COPILOT_ENABLED` sau gate riêng. Các cờ mặc định false. Runtime dùng socket timeout 4 giây text, 5 giây Vision, circuit breaker, cache và không retry trong request. Benchmark giữ timeout và retry riêng.

## Thứ tự gate và thao tác Owner

1. Đối chiếu SHA-256, chọn đúng environment `academic-demo`, ghi ID hiện hành của backend/frontend và xác minh hai ID rollback. Ghi biến hiện hành theo tên, giữ secrets trong secret store.
2. Trong private network, tạo fresh `pg_dump -Fc`, lưu bản mã hóa ngoài dịch vụ và ghi SHA-256. Restore vào PostgreSQL riêng. Đối chiếu bốn vai trò, Google identity, catalog, DEMO payments, schema và media. Rehearsal trên Docker đã qua. Backup mã hóa ngày 25/11 là lịch sử. Fresh Railway backup và restore của bản đó vẫn chờ Owner.
3. RC không có DDL mới. Kiểm tra `vector`, `product_embeddings`, `vector(1536)` và HNSW. Xác minh role runtime đủ quyền cần thiết và sẵn sàng. Giữ dữ liệu hiện hữu.
4. Catalog website hiện có hai SKU có ảnh minh họa đã ghép. Draft 60 SKU có 60 ID duy nhất, 10 SKU tồn 0, giá 150.000–730.000 VND và ba shop dự kiến. Cả 60 SKU còn chờ ghép ảnh đúng sản phẩm, nội dung và quyền sử dụng. Chỉ import sau khi Owner duyệt manifest SKU–ảnh có hash, tác giả, giấy phép, kho lưu trữ và verification tải lại qua HTTP. Thử import và phục hồi trước trên DB riêng. Giữ tag demo, không tạo doanh thu hay đánh giá.
5. Trên bản sao Academic, bật embedding để reindex hai SKU đã được phép. Gọi Admin `POST /api/v1/admin/ai/product-embeddings/reindex?limit=5&offset=0`, lưu `next_offset`, dừng khi `remaining_after_batch=0`, kiểm coverage theo namespace và idempotency. Kỳ vọng 2/2 với seed hiện hành. Template chỉ nhận đúng shop và hai SKU. Duyệt catalog mới và mở phạm vi tài liệu trước mọi kế hoạch reindex 60 SKU.
6. Sau kiểm thử các gate, trình Owner duyệt deployment Academic và cờ muốn bật. Chạy checkout DEMO, Google allowlist, bốn vai trò, ảnh sản phẩm, giới hạn giá/tồn/giao và no-match trên desktop/mobile. Khi bật Vision, đăng nhập Customer và tải lên hai JPEG nguyên bản từ `/academic/vision/roses-09.jpg` và `/academic/vision/tulips-10.jpg`. Kiểm thuộc tính và sản phẩm đúng loài, kiểm ảnh khác trả HSV, kiểm timeout và no-match. Attribution nằm cạnh hai ảnh.
7. Nếu một gate lỗi, tắt riêng cờ đó hoặc rollback cặp deployment và bộ biến trước. Giữ dữ liệu và namespace vector cũ. Restore vào DB riêng để kiểm chứng khi cần. Việc ghi trở lại DB đang phục vụ cần quyết định riêng của Owner.

## Phạm vi dữ liệu và acceptance

Embedding tạo query từ giá trị loài/màu/dịp trong danh sách kiểm soát. Reindex dùng template tĩnh cho SKU demo. LLM thử từ enum và template, không gửi nội dung hội thoại, hồ sơ, ID, giá, địa chỉ hoặc thông tin thanh toán. Vision chỉ gửi đúng JPEG đã rà theo SHA-256 qua phiên Customer. Ảnh khác xử lý cục bộ. Kiểm quyền và phạm vi người dùng theo điều khoản Gemini trước khi bật. [Điều khoản Gemini](https://ai.google.dev/gemini-api/terms)

Để hoàn tất holdout hội thoại live trong môi trường kiểm thử, dùng PowerShell riêng và key hiện có. Sau khi so quota, lệnh xin tối đa 12 lượt Flash-Lite trên 12 ca văn bản mới. Thêm `--plan` để xem ca còn thiếu. Nhóm Vision đã xong được giữ nguyên.

```powershell
Set-Location 'C:\AI-FLOWER\.tmp\ai-intelligence-20261126'
$python = (Resolve-Path '../release-python-20261120/Scripts/python.exe').Path
$env:PYTHONPATH = @(
  (Resolve-Path 'source/backend').Path
  (Resolve-Path '../commercial-readiness-20261124.8/test-deps').Path
  (Resolve-Path '../academic-custom-domain-hotfix-20261124.5/test-deps').Path
) -join [IO.Path]::PathSeparator
$budget = [Math]::Min(12, [int](Read-Host 'So luot Flash-Lite con lai trong AI Studio'))
if ($budget -lt 1) { throw 'Chua co quota de tiep tuc.' }
& $python evaluate-phase3-generation.py --free-tier-confirmed --scope independent --requests $budget --pacing-seconds 12 --interactive
```
