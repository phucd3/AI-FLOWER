# Bàn giao kỹ thuật và kịch bản bảo vệ AI FLOWER

## Trạng thái phát hành

- **Website thương mại.** `aiflower.id.vn` phục vụ Frontend staging port 8080, TLS hợp lệ (commit `c770d19`, Backend `82a7aa2a`, Frontend `0d12ac85`, CI `46254660435`). Hai healthcheck trả 200. Catalog công khai có 7 sản phẩm và 9 biến thể. 16 ảnh và 2 video MP4 trả 206 khi tải theo Range. Tìm kiếm tiếng Việt (không dấu và lọc ngân sách như `"dưới 500.000đ"`) hoạt động trực tiếp. Academic vẫn chạy trên hostname Railway. [Website thương mại](https://aiflower.id.vn) · [Catalog](https://aiflower.id.vn/api/v1/products) · [Academic](https://ai-flower-frontend-academic-demo.up.railway.app)
- **Checkpoint và dữ liệu.** Checkpoint `checkout-2bd6c40-20261129T081309Z` chứa PostgreSQL và 21 tệp media đã mã hóa. Bản khôi phục cô lập khớp 66 bảng, 43 sequence, 11 bất biến và 18 tham chiếu media. Hai lần chạy thử migration đạt. Sau triển khai `c770d19`, 22 bảng nghiệp vụ và toàn bộ media vẫn khớp. [Bằng chứng phát hành](FINAL_RELEASE_OPERATIONS_2026-11-30.md)
- **Gemini.** `gemini-embedding-2` lập chỉ mục đủ 7 sản phẩm, vector 1.536 chiều; bản `c770d19` bổ sung tự động cập nhật/xóa embedding khi sản phẩm thay đổi và mở rộng tìm kiếm bí danh thương mại (`Cành thông`, `Giáng sinh`, `Đồng tiền`). Semantic với Hybrid trả đúng kết quả cho hồng đỏ, ly hồng và bỏ qua tulip vàng. Gemini Assistant chọn mẫu thật với giá và tồn kho từ catalog. Seller Copilot trả 2 gợi ý và Admin Logistics Copilot xếp ưu tiên cảnh báo. Vision chờ ảnh mẫu được Owner duyệt.
- **COD.** Customer, Seller, Admin và Driver đã chạy hết luồng với PostgreSQL/Chromium TEST (`run_commercial_release.py` 19/19 PASS). VIETMAP v4 xe máy đo 923,3 m, 110,793 giây giữa hai điểm công cộng. Tính theo biểu phí ứng dụng, Express 12.000 ₫ và Standard 7.200 ₫. Nút `Mua ngay` đi thẳng checkout và hiển thị TTL báo giá 5 phút. Báo giá LIVE chờ hai điểm đã xác minh và khung giờ hoạt động của shop.
- **payOS và ví Seller.** Trang thanh toán render trực tiếp mã VietQR SVG từ `qr_payload` (`qrSvg.js`) và Admin có nút đối soát payOS. Kênh AI FLOWER đang hoạt động, có ngân hàng liên kết và chưa đặt webhook. Callback đã chuẩn bị, chờ xác minh khóa cùng kênh và giới hạn thử. Ví Seller có 0 ₫ khả dụng, chưa có tài khoản nhận đã xác minh. [Điều kiện nghiệm thu](FINAL_RELEASE_OPERATIONS_2026-11-30.md)
- **Đăng ký công khai.** Một Gmail do Owner chỉ định đã được mời làm Customer Pilot. Resend chấp nhận thư thử từ Backend (HTTP 200). Nút `Tiếp tục với Google` hiển thị thống nhất trên đăng nhập và đăng ký Customer, đồng thời hỗ trợ đăng ký Google công khai khi bật cờ mà không bị kẹt cờ pilot giao dịch. Cần xác nhận nhận thư, thực hiện OTP và duyệt điều khoản trước khi mở công khai; Google Login chờ OAuth client thương mại. [Trạng thái đăng ký](https://aiflower.id.vn/api/v1/auth/social/registration) · [Toàn văn chờ duyệt](PUBLIC_REGISTRATION_TERMS_2026-11-v1_OWNER_REVIEW.md)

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

Dùng khoảng 7 phút. Mở website thương mại để trình bày catalog. Dùng Academic và phiên TEST riêng cho thao tác tạo hoặc xử lý đơn. [Website thương mại](https://aiflower.id.vn) · [Demo TMĐT](https://ai-flower-frontend-academic-demo.up.railway.app/ecommerce-demo.html) · [Demo MIS](https://ai-flower-frontend-academic-demo.up.railway.app/mis-demo.html)

1. **Phút 0–1 · Mở đầu.** “AI FLOWER kết nối người mua, shop và tài xế. Bản thương mại đang có 7 sản phẩm, 9 biến thể. Em sẽ trình bày cách hệ thống tính phí, theo dõi đơn và tổng hợp dữ liệu cho Admin.” Mở Hồng Đỏ Sofia và chọn 35 bông để cho thấy giá đổi từ 350.000 ₫ lên 450.000 ₫. Mở ảnh sau video đầu trang. [Hồng Đỏ Sofia](https://aiflower.id.vn/product/1) · [Lily Mix](https://aiflower.id.vn/product/4) · [Pink Melody](https://aiflower.id.vn/product/6)
2. **Phút 1–3 · Customer và phí giao.** Mở giỏ TEST, chọn địa chỉ, điểm bản đồ và khung giờ. Trình bày cách Backend lấy khoảng cách và thời lượng từ VIETMAP, rồi tính phí theo kiện. Dùng ví dụ đã đo 923,3 m, Express 12.000 ₫ và Standard 7.200 ₫, bằng 60%. Chỉ bấm chốt đơn trong TEST. Báo giá thương mại chờ hai điểm giao/lấy đã xác minh.
3. **Phút 3–4 · Seller và Driver.** Seller xác nhận và đánh dấu kiện sẵn sàng. Admin gán chuyến. Driver nhận chuyến, lấy hàng, nhập OTP giao, đính kèm chứng từ và cập nhật COD trong TEST. Customer xem tiến độ. Giải thích SLA Express 120 phút bắt đầu sau khi xác nhận đơn.
4. **Phút 4–5 · MIS.** Đổi kỳ báo cáo, mở CSV và đối chiếu với đơn TEST vừa trình bày. “Giá trị đơn, tiền đã thu và tiền hoàn là ba chỉ số riêng. Dashboard thương mại hiện chưa có đơn để tính doanh thu hoặc tỷ lệ giao đúng SLA.”
5. **Phút 5–6 · AI.** Dùng truy vấn “hoa hồng đỏ”, “hoa ly hồng” và “tulip vàng” để trình bày kết quả và trường hợp thiếu khớp. Hỏi “Gợi ý bó hoa hồng”, sau đó nêu số lượng. Giải thích rằng mẫu làm theo đơn cần ngày nhận và kiểm tra khả năng nhận đơn, còn giá trên thẻ đến từ catalog. Seller Copilot đề xuất nội dung, Admin Copilot ưu tiên cảnh báo đã tính sẵn. Demo Vision chỉ dùng bộ ảnh đã duyệt trong môi trường thử. [Thiết kế tìm kiếm](../AI_SEMANTIC_SEARCH.md)
6. **Phút 6–7 · Thanh toán và kết luận.** Giải thích Backend kiểm chữ ký, đúng số tiền và chống lặp webhook. Dùng kết quả TEST cho QR, hoàn ví và rút doanh thu. “Đợt phát hành này đưa storefront lên tên miền chính thức, giữ dữ liệu thương mại, và cần Owner xác nhận báo giá COD, merchant, ảnh Vision và OTP công khai trước khi nghiệm thu các mục tương ứng.” [Bằng chứng tài chính](FINANCIAL_RECONCILIATION_READINESS.md)

## Hạn chế và phát triển

Ngưỡng cosine 0,720 mới được hiệu chỉnh trên ba truy vấn và cần đo trên tập tiếng Việt lớn hơn. Admin Logistics Copilot cần đơn thương mại hợp lệ để kiểm dữ liệu vận hành. Dùng báo giá Customer Pilot, OTP đến hộp thư thử và bằng chứng từ kênh payOS đúng merchant để nghiệm thu các phần tương ứng. [Checklist lại theo từng mục](COMMERCIAL_RELEASE_CHECKLIST.md)
