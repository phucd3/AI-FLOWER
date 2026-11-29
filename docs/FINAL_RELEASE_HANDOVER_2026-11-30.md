# Bàn giao kỹ thuật và kịch bản bảo vệ AI FLOWER

## Trạng thái phát hành

- **LIVE PASS — thương mại trên Railway.** Backend và Frontend staging cùng chạy SHA `2bd6c40d5fca90bd6aa55d8b1e87d9d52742927c`. `/ready` và `/frontend-health` trả 200. Catalog công khai trả 7 sản phẩm, 9 biến thể. GET Range trả 206 cho 9 ảnh và 2 video công khai. [Website thương mại](https://ai-flower-frontend-staging.up.railway.app) · [Catalog](https://ai-flower-frontend-staging.up.railway.app/api/v1/products)
- **LIVE PASS — checkpoint và đối chiếu.** Checkpoint `checkout-2bd6c40-20261129T081309Z` chứa bản PostgreSQL và 21 tệp media đã mã hóa. Restore cô lập đối chiếu 66 bảng, 43 sequence, 11 bất biến và 18 tham chiếu media khác nhau. Migration được diễn tập hai lần trên bản cô lập rồi áp dụng, giữ hash dòng của 66 bảng hiện có. Đối chiếu sau phát hành khớp 22 bảng nghiệp vụ và toàn bộ hash media. [Quy trình Commercial Pilot](COMMERCIAL_PILOT.md)
- **TEST PASS — CI và AI.** CI Checkout baseline đạt trên đúng SHA ở trên. Bộ 131 ca AI cục bộ đạt với SQLite và transport fixture, gồm grounding catalog, quota, giới hạn payload, Vision, Semantic Search và regression tư vấn khi chưa có số lượng. Các sửa đổi ứng viên sau SHA đó cần bằng chứng CI riêng. [CI Checkout](https://github.com/phucd3/AI-FLOWER/actions/runs/46238346830) · [Regression AI thương mại](../backend/tests/test_commercial_ai_mis.py)
- **PENDING — tên miền chính thức.** `aiflower.id.vn` hiện phục vụ Academic. Cập nhật bản ghi tại P.A Việt Nam và xác minh TLS/cutover vẫn chờ thao tác Owner. Academic có hostname Railway riêng, đã xác minh `/ready` và `/frontend-health` 200. [Tên miền chính thức](https://aiflower.id.vn) · [Academic dự phòng](https://ai-flower-frontend-academic-demo.up.railway.app)
- **LIVE PASS — phản hồi VIETMAP trực tiếp.** Autocomplete, Place, Reverse và Route v4 trả dữ liệu với các địa điểm công khai. **PENDING — tích hợp storefront đầy đủ.** Bản ứng viên xử lý thêm `ref_id` dạng `vm:ADDRESS` quan sát được từ provider. Nghiệm thu checkout cần báo giá app và địa chỉ thật của Customer Pilot. [Kiến trúc định tuyến](ROUTING_TEST_EVIDENCE.md)
- **BLOCKED — COD, payOS và Gemini LIVE.** COD đang chờ địa chỉ giao thật của Customer Pilot. payOS cần xác nhận merchant thương mại, tài khoản nhận tiền, số tiền và phạm vi. Gemini thương mại đang dùng fallback, chờ cấu hình khóa, kiểm tra provider và hiệu chỉnh ngưỡng trên catalog thương mại. [Quy trình Pilot](COMMERCIAL_PILOT.md)
- **BLOCKED — đăng ký công khai thương mại.** API ghi nhận `email_public: true`, `commercial_email_public: false` và điều khoản `owner-pilot-2026-11-v1` tại lần kiểm tra. Resend đã xác nhận tiếp nhận yêu cầu hỗ trợ. Gửi OTP công khai thực tế và phiên bản `public-registration-2026-11-v1` vẫn chờ điều kiện mở. [Trạng thái đăng ký](https://ai-flower-frontend-staging.up.railway.app/api/v1/auth/social/registration) · [Toàn văn theo phiên bản](../frontend/src/pages/CommercialTerms.jsx)

## Kiến trúc

React/Vite phục vụ storefront và bảng điều khiển bốn vai trò. Caddy phục vụ tài nguyên tĩnh và chuyển tiếp `/api/v1`, WebSocket và media qua cùng origin. FastAPI xác thực phiên, thực thi phân quyền, điều phối giao nhận và xử lý giao dịch. SQLAlchemy làm việc với PostgreSQL 16. pgvector lưu embedding 1.536 chiều và dùng cosine similarity. Tệp ảnh, video và chứng từ nằm trên volume media của môi trường tương ứng. [Frontend và proxy](../frontend/Caddyfile) · [Ứng dụng FastAPI](../backend/app/main.py) · [Mô hình dữ liệu](../backend/app/models.py)

Môi trường thương mại dùng frontend và backend staging trong Railway `thriving-freedom`, cơ sở dữ liệu `ai_flower_commercial` và volume hiện tại. Backend, PostgreSQL và kết nối dịch vụ dùng mạng private. Academic dùng môi trường, cơ sở dữ liệu, bí mật và namespace AI riêng. Các tích hợp ngoài gồm Resend cho OTP, OAuth Google khi cấu hình, VIETMAP cho địa chỉ và tuyến xe máy, payOS cho thanh toán đơn hàng và Gemini cho AI. [Cấu hình Commercial Pilot](COMMERCIAL_PILOT.md)

### Use case

- **Customer** đăng ký và xác minh OTP hoặc đăng nhập, tìm theo từ khóa và bộ lọc, xem ảnh/video/biến thể, thêm giỏ hoặc mua ngay, áp ưu đãi, chọn địa chỉ và khung giao, theo dõi hoặc hủy đơn theo điều kiện, nhận hoàn và đánh giá sau khi xác minh đã nhận hàng. Trợ lý hỗ trợ chọn mẫu, tìm theo ảnh và soạn lời chúc.
- **Seller** xác minh email, chờ duyệt, thiết lập shop và giờ hoạt động, quản lý danh mục sản phẩm, SKU, biến thể, media, tồn và lô hết hạn. Seller xác nhận, chuẩn bị, bàn giao kiện, theo dõi doanh thu và yêu cầu rút số dư khả dụng khi tài chính được bật.
- **Driver** xác minh email, chờ duyệt, cập nhật trạng thái sẵn sàng, nhận chuyến, điều hướng, lấy hàng, ghi nhận trạng thái và COD, xác minh OTP và ảnh chứng từ, xem lịch sử và thu nhập.
- **Admin** duyệt Seller/Driver, quản lý người dùng, shop, danh mục, sản phẩm và đơn. Admin theo dõi SLA, điều phối, rà địa chỉ cần kiểm tra, xử lý hoàn tiền, rút tiền, khiếu nại và đối soát theo quyền. MIS tổng hợp và xuất CSV. [Tuyến giao diện theo vai trò](../frontend/src/App.jsx) · [API nghiệp vụ](../backend/app/api/routes.py)

### ERD rút gọn

```mermaid
erDiagram
    USERS ||--o{ CUSTOMER_ADDRESSES : saves
    USERS ||--o{ ORDERS : places
    USERS ||--o| SELLERS : manages
    USERS ||--o| DRIVER_PROFILES : drives
    USERS ||--o| WALLETS : owns
    SELLERS ||--o{ SHOPS : manages
    SHOPS ||--o{ PRODUCTS : lists
    PRODUCTS ||--o{ PRODUCT_VARIANTS : has
    PRODUCT_VARIANTS ||--o{ INVENTORY_BATCHES : stocks
    PRODUCT_VARIANTS ||--o{ AVAILABILITY_CALENDAR : schedules
    PRODUCTS ||--o{ PRODUCT_EMBEDDINGS : indexes
    ORDERS ||--o{ SELLER_ORDERS : splits
    ORDERS ||--o{ ORDER_ITEMS : contains
    ORDERS ||--o| PAYMENTS : bills
    ORDERS ||--o{ EXTERNAL_PAYMENT_ATTEMPTS : tracks
    SELLER_ORDERS ||--o| DELIVERIES : ships
    DELIVERIES ||--o| DELIVERY_JOBS : dispatches
    DRIVER_PROFILES o|--o{ DELIVERY_JOBS : accepts
    DELIVERY_JOBS ||--o{ DELIVERY_PHOTOS : proves
    SELLER_ORDERS ||--o| SELLER_SETTLEMENTS : reconciles
    WALLETS ||--o{ WALLET_TRANSACTIONS : records
    WALLETS ||--o{ SELLER_WITHDRAWALS : holds
```

ERD tập trung vào các bảng cần giải thích trong buổi bảo vệ. Product embedding phân biệt sản phẩm, model và phiên bản/namespace. Đơn hàng giữ snapshot sản phẩm, giá và địa chỉ để truy vết sau khi catalog thay đổi. [Mô hình SQLAlchemy](../backend/app/models.py) · [Schema và pgvector](../backend/app/schema_upgrade.py) · [Sổ giao dịch ngoài](../backend/migrations/20261122_external_checkout.up.sql)

### Activity — mua hàng và giao nhận

```mermaid
flowchart TD
    A[Chọn sản phẩm và biến thể] --> B[Giỏ hàng và mã ưu đãi]
    B --> C[Chọn địa chỉ, ngày và khung giờ]
    C --> D[Backend kiểm tra giá, tồn, lịch, điểm giao và báo giá tuyến]
    D --> E{Báo giá và điều kiện hợp lệ?}
    E -->|Cần cập nhật| C
    E -->|Đạt| F[Tạo đơn và tách kiện theo shop]
    F --> G[Seller xác nhận và chuẩn bị]
    G --> H[Admin điều phối, Driver nhận chuyến]
    H --> I[Lấy hàng, giao hàng, OTP và ảnh chứng từ]
    I --> J[Hoàn thành và đối soát]
    J --> K[Customer đánh giá sau xác minh nhận hàng]
```

Autocomplete, Place và Reverse v4 hỗ trợ gợi ý địa chỉ, GPS và kéo ghim. Backend đánh giá dữ liệu vị trí, trạng thái xác minh, vùng giao và công suất. Admin xử lý hồ sơ cần rà soát. Express theo biểu phí hiện có. Standard bằng 60% Express trên từng kiện, làm tròn VND, tối đa ba kiện mỗi tuyến. SLA 120 phút tính từ xác nhận đơn. Báo giá hiệu lực 5 phút. Backend kiểm tra lại token, giỏ, giá, voucher, tồn kho, lịch và dữ liệu tuyến trước khi chốt. Màn hình giỏ hàng có thể dùng phí dự kiến, còn số tiền chốt dùng báo giá xác minh. [Báo giá](../backend/app/services/delivery_quote_service.py) · [Biểu phí](../backend/app/services/delivery_tariff_service.py) · [Điều phối Driver](../backend/app/services/driver_service.py)

### Sequence — chốt đơn và thanh toán

```mermaid
sequenceDiagram
    actor C as Customer
    participant B as FastAPI
    participant R as VIETMAP
    participant P as payOS
    participant D as PostgreSQL
    C->>B: Yêu cầu báo giá với địa chỉ và khung giờ
    B->>D: Đọc giỏ, tồn, lịch và vị trí đã lưu
    B->>R: Route v4 motorcycle cho từng điểm lấy
    R-->>B: Khoảng cách và thời lượng
    B-->>C: Phí từng kiện, ETA và token báo giá
    C->>B: Chốt đơn với token và khóa idempotency
    B->>D: Khóa dữ liệu cần kiểm tra, ghi đơn và kiện
    alt payOS được phép
        B->>P: Yêu cầu link với số tiền từ đơn
        P-->>B: Link và QR thanh toán
        B-->>C: Trả thông tin thanh toán
        P->>B: Webhook có chữ ký
        B->>D: Kiểm tra số tiền, chống lặp và ghi nhận
    else Wallet hoặc COD
        B-->>C: Kết quả ghi ví hoặc xác nhận đặt COD
    end
```

## Thanh toán, ví và đối soát

payOS tạo QR từ số tiền backend, kiểm tra trạng thái, hết hạn, hủy và đối chiếu biên nhận. Webhook xác minh chữ ký, đúng đơn/attempt/số tiền và tránh ghi trùng. Sai số tiền và giao dịch cần làm rõ giữ dấu vết đối soát. Chỉ đăng ký webhook `https://aiflower.id.vn/api/v1/payments/payos/webhook` sau khi tên miền thương mại có HTTPS và xác nhận kênh merchant. [API payOS](../backend/app/api/payos_routes.py) · [Xử lý đơn payOS](../backend/app/services/payos_orders.py)

Ví Customer hiển thị số dư và lịch sử, thanh toán nội bộ và nhận hoàn tiền theo chính sách. Nạp tiền vào ví bằng luồng hiện hành chỉ có ở DEMO/TEST. Rút về ngân hàng chỉ thuộc luồng Seller. Ví và ledger khóa các thao tác đồng thời, kiểm soát idempotency và đối chiếu khoản hoàn với số tiền đã thanh toán. COD được ghi nhận thanh toán theo chứng từ thu và quy trình đối soát. COD trực tiếp có thể phát sinh nghĩa vụ hoa hồng với nền tảng. [Ví và hoàn tiền](../backend/app/services/wallet_service.py) · [Đối soát tài chính](FINANCIAL_RECONCILIATION_READINESS.md)

Seller xem khoản chờ đối soát và số dư khả dụng. Yêu cầu rút dùng tài khoản ngân hàng đã xác minh và giữ số dư ngay khi tạo. Admin theo quyền xử lý theo nguyên tắc maker-checker. Chuyển khoản thủ công theo chính sách 1–3 ngày, ghi chứng từ khi thực trả. Từ chối hoặc thất bại giải phóng khoản đã giữ. [API Seller Finance](../backend/app/api/seller_finance.py)

## AI, MIS và bảo mật

- **Assistant.** Parser tiếng Việt giữ ngữ cảnh gần nhất, ngân sách, loại hoa, màu, dịp, tham chiếu mẫu và số lượng. Backend kiểm tra dữ liệu catalog trước khi gửi các thuộc tính chuẩn hóa và thứ tự ứng viên cho Gemini Flash-Lite. Gemini chọn trong danh sách có thật hoặc soạn lời chúc theo ngữ cảnh cho phép. Ứng viên mới giữ khả năng gợi ý khi khách chưa nêu số lượng và hỏi lại trước khi xác minh đặt hàng. Thẻ dùng ID, ảnh, biến thể, giá và tình trạng từ máy chủ. [Dịch vụ Gemini](../backend/app/services/academic_gemini.py)
- **Semantic Search.** `gemini-embedding-2` tạo vector 1.536 chiều, namespace `gemini-retrieval-commercial-v1`, pgvector và HNSW cosine. Reindex theo lô nhỏ ở quyền Admin trên catalog thương mại đủ thuộc tính đã chuẩn hóa. Hiệu chỉnh cosine bằng các truy vấn có và không có kết quả phù hợp. Hybrid bổ sung khớp từ khóa/bộ lọc, kể cả tiếng Việt có dấu, không dấu và bí danh loại hoa. Backend loại biến thể hết hàng hoặc không đáp ứng ràng buộc. [Luồng embedding](../backend/app/services/embedding_service.py) · [Truy xuất vector](../backend/app/services/vector_search_service.py)
- **Vision và Copilot.** Vision kiểm tra kiểu/kích thước file. Ảnh mẫu đúng hash của Customer Owner đã duyệt có thể gửi sang Gemini sau khi chuẩn hóa. Kết quả là ước lượng thuộc tính và đối chiếu với catalog. Ảnh khác và lỗi provider dùng phân tích tông màu tại chỗ. Seller Copilot có mẫu mô tả và gợi ý có kiểm soát. Admin Logistics Copilot chỉ ưu tiên các cảnh báo tổng hợp có sẵn. [Ghép thuộc tính ảnh](../backend/app/services/vision_retrieval.py) · [Quotas và điều kiện cấu hình](COMMERCIAL_PILOT.md)
- **MIS.** Chỉ Admin truy cập dashboard/CSV. Bộ lọc tính theo giờ Việt Nam, ngày kết thúc loại trừ. Số đơn, giá trị đơn trước hoàn, tiền thu đã ghi nhận và hoàn ví là các chỉ số riêng. Hệ thống giữ nguồn `TEST`, `LIVE OWNER PILOT`, `LIVE CUSTOMER` và tách lịch sử thiếu nguồn. Đơn ghi provenance trong cùng transaction checkout. [API MIS thương mại](../backend/app/api/commercial_mis.py)
- **Bảo mật.** Backend kiểm tra vai trò, quyền sở hữu và trạng thái hồ sơ. Phiên thương mại dùng cookie Secure/HttpOnly, origin cho phép xác định rõ và bí mật proxy riêng. OTP dùng một lần, hiệu lực 10 phút, gửi lại sau 60 giây. Khi mở đăng ký công khai, cấu hình tối đa 80 OTP tổng/ngày và 50 OTP đăng ký/ngày theo quota xác minh. Customer kích hoạt sau OTP, Seller/Driver chờ Admin duyệt, Admin tạo qua quy trình quản trị. Google Signup chỉ dành cho Customer khi cờ riêng bật. [Cấu hình backend](../backend/app/config.py) · [Checklist mở đăng ký](COMMERCIAL_RELEASE_CHECKLIST.md)

## Deploy, xác minh và rollback

1. Ghi lại SHA, deployment ID, cấu hình DNS/TTL, domain liên kết và trạng thái provider. Chốt cửa sổ dừng ghi. Xác minh database `ai_flower_commercial`, media mount hiện tại, checkpoint mã hóa và phục hồi cô lập trước migration. Rà mọi bảng tham chiếu media, gồm ảnh/video catalog, hồ sơ, review và chứng từ. Đối chiếu ID, số lượng, hash, schema, sequence, ACL, ledger và liên kết file. [Checklist phát hành](COMMERCIAL_RELEASE_CHECKLIST.md)
2. Triển khai Backend trước với `/ready`, sau đó Frontend cùng SHA với `/frontend-health`, target port 8080. Kiểm tra catalog, ảnh/video, phiên đăng nhập, dữ liệu và trạng thái công tắc đăng ký, thanh toán và AI. Dùng tài khoản Admin và Customer Pilot đúng phạm vi khi nghiệm thu luồng cần ghi. [Quy trình Railway](RAILWAY_DEPLOYMENT_RUNBOOK.md) · [Commercial Pilot](COMMERCIAL_PILOT.md)
3. Khi đủ điều kiện, giữ hostname Academic hoạt động và chuyển `aiflower.id.vn` đến Frontend thương mại. Dùng đúng record do Railway cấp tại P.A Việt Nam, giữ MX, SPF, DKIM, DMARC và Resend. Xác minh TLS, origin, cookie, callback OAuth, điều khoản, `/ready`, `/frontend-health`, catalog và media. Sau cutover, đối chiếu lại ID, số lượng và hash với checkpoint. [Runbook chuyển tên miền](COMMERCIAL_PILOT.md)
4. Khi cần rollback, tạm đóng đăng ký hoặc checkout bị ảnh hưởng và giữ xử lý webhook/đối soát của giao dịch mở. Quay về SHA và cấu hình xác minh gần nhất nếu tương thích schema. Nếu lỗi ở DNS/TLS, phục hồi liên kết và DNS đã lưu, kiểm tra Academic và thương mại trên hai hostname Railway. Bảo toàn ledger và dữ liệu phát sinh. Dùng checkpoint để khôi phục cô lập trước mọi quyết định phục hồi dữ liệu thương mại. [Kịch bản rollback](COMMERCIAL_PILOT.md)

## Kịch bản bảo vệ

Mở hostname thương mại để trình bày catalog hiện hành và chỉ đọc. Dùng phiên riêng cho từng vai trò trong môi trường TEST/DEMO cô lập để trình diễn thao tác ghi. Các cấu hình provider giả lập của trình diễn dùng bộ dữ liệu riêng. Phiên thương mại của Owner được cấp qua kênh riêng. [Website thương mại](https://ai-flower-frontend-staging.up.railway.app) · [Academic](https://ai-flower-frontend-academic-demo.up.railway.app)

1. **Customer — trang chủ đến checkout.** Mở tìm kiếm và trang chi tiết. Chọn một biến thể, xem video tắt tiếng rồi ảnh và kiểm tra giá khi đổi biến thể. Thêm giỏ, áp mã hợp lệ nếu fixture có, chọn địa chỉ và khung giờ. So sánh Express/Standard, phí từng kiện và tổng tiền máy chủ. Dùng địa chỉ/quote TEST khi cần chốt đơn. [Hoa Hồng Đỏ Sofia, ID 1](https://ai-flower-frontend-staging.up.railway.app/product/1) · [Bó hoa Lily Mix – Nàng thơ, ID 4](https://ai-flower-frontend-staging.up.railway.app/product/4) · [Bó hoa hồng Nhật Mix – Pink Melody, ID 6](https://ai-flower-frontend-staging.up.railway.app/product/6)
2. **Seller — sản phẩm và chuẩn bị kiện.** Mở bảng đơn, xác nhận và đánh dấu chuẩn bị/sẵn sàng. Đối chiếu SKU, tồn kho lô còn hạn và trạng thái đơn. Mở công cụ viết nội dung sản phẩm, xem đề xuất trước khi cập nhật. Trình diễn doanh thu, giao dịch ledger và yêu cầu rút trên dữ liệu TEST.
3. **Admin — điều phối và MIS.** Duyệt hồ sơ TEST, kiểm tra đơn và chỉ số SLA, gán chuyến. Sau khi Driver giao, kiểm tra chứng từ và trạng thái đối soát COD. Mở MIS theo khoảng ngày Việt Nam, đối chiếu bộ lọc với CSV và nguồn dữ liệu. Trình diễn hoàn tiền hoặc yêu cầu rút với người duyệt độc lập trong TEST.
4. **Driver — nhận, lấy và giao.** Nhận chuyến đã gán, mở điều hướng, xác nhận lấy hàng và tiến trình giao. Dùng OTP của fixture và ảnh mẫu được phép. Hoàn tất COD TEST, mở lịch sử rồi quay lại Customer để theo dõi/đánh giá nếu hệ thống đã xác nhận nhận hàng.
5. **AI.** Hỏi “Gợi ý hoa hồng đỏ tặng mẹ khoảng 200k”, sau đó điều chỉnh ngân sách hoặc nêu số lượng theo bông/bó. Hỏi ý nghĩa hoa hồng và cách viết lời chúc sinh nhật. Dùng ảnh hoa mẫu, kiểm tra trạng thái loading, lỗi, thử lại và nhãn fallback. Trình bày kết quả Semantic/Hybrid và Gemini với bằng chứng TEST hoặc báo cáo benchmark đã có. Trên thương mại hiện tại, giao diện dùng tìm kiếm theo quy tắc và đối chiếu tông màu tại chỗ. [Tài liệu kỹ thuật tìm kiếm](../AI_SEMANTIC_SEARCH.md)
6. **Thanh toán.** Chọn COD trong TEST để đi đủ bốn vai trò. Với payOS trong TEST, trình diễn QR giả lập, chữ ký fixture, webhook trùng và sai số tiền bằng kết quả kiểm thử. Trình diễn nạp ví mô phỏng và một ca hoàn tiền trên môi trường riêng. Nghiệm thu COD LIVE chờ địa chỉ Customer Pilot. Nghiệm thu payOS LIVE chờ duyệt merchant, tài khoản nhận và số tiền thực. [Bằng chứng tài chính](FINANCIAL_RECONCILIATION_READINESS.md)

## Hạn chế và phát triển

Kiểm tra lại chất lượng Semantic và Vision trên catalog thương mại sau khi xác nhận model, quota và khóa Google AI Studio. Cắt ngưỡng cosine theo dữ liệu thương mại và đo tỷ lệ khớp trước khi mở Hybrid. Vision thương mại hiện giới hạn ảnh Owner đã duyệt, Seller Copilot dùng dữ liệu kiểm soát và Admin Copilot làm việc trên số liệu tổng hợp. Luồng ngân hàng thủ công và nạp ví mô phỏng theo chính sách hiện hành cần nghiệm thu riêng nếu mở rộng phạm vi. Bằng chứng hiện tại nằm ở CI baseline, checkpoint, bản restore, tài liệu benchmark và kết quả hồi quy. [Checklist các mục còn mở](COMMERCIAL_RELEASE_CHECKLIST.md)
