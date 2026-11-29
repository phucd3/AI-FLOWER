# Phát hành thương mại AI FLOWER

## Trạng thái ngày 29/11/2026, giờ Việt Nam

- **Website thương mại.** Backend và Frontend cùng chạy `3ad87ba` trên Railway staging. Dữ liệu thương mại và media dùng database và volume hiện có. Academic có hostname riêng. [Website thương mại](https://aiflower.id.vn) · [Academic](https://ai-flower-frontend-academic-demo.up.railway.app)
- **Hồi quy.** Chromium và PostgreSQL TEST đi qua COD đủ bốn vai trò, OTP giao, ảnh chứng từ, SLA Express 120 phút, MIS và ví. QR nạp ví được giải mã từ ảnh chụp giao diện LIVE với dữ liệu thử ở 360, 559 và 1.440 px. [CI bản phát hành](https://github.com/phucd3/AI-FLOWER/actions/runs/46274479178)
- **VIETMAP và COD.** Nền VIETMAP trả HTTP 200 ở 390 và 1.440 px. OpenFreeMap hiển thị ghim khi chủ động chặn nguồn ảnh nền. Seller và Customer xác minh hai điểm trên LIVE. Với cùng mẫu hoa 59.000 ₫, Express phí 12.000 ₫ và Standard phí 7.200 ₫. Tuyến Express báo 1,37 km và ước tính chạy xe 3 phút. Giao nhận COD tiếp tục được xác minh trong TEST.
- **Gemini.** Hai khóa có trên Backend. Kiểm tra model thành công với `gemini-3.1-flash-lite` và `gemini-embedding-2`. Namespace `gemini-retrieval-commercial-v1` chứa 7 vector 1.536 chiều. Cosine truy vấn hồng đỏ 0,806779, ly hồng 0,751700 và kết quả gần nhất của tulip vàng 0,688435. Semantic và Hybrid dùng 0,720. Hạn mức ứng dụng là 3 RPM/24 ngày cho nội dung, ngân sách input giới hạn hai lượt đặt chỗ quota/phút ở cấu hình đo, và 5 RPM/80 ngày cho embedding. Hạn mức tài khoản Google cần đối chiếu trong AI Studio. Seller Copilot chạy với dữ liệu mẫu sản phẩm chuẩn hóa. Admin Logistics đã gọi provider bằng số liệu fixture. Vision chờ ảnh mẫu có hash đã duyệt và Customer Owner đúng phạm vi.
- **payOS và MIS.** Đơn `ORD-00000001-5249` đã thu **66.200 ₫** và chỉ có một biên nhận. Khoản nạp Customer **10.000 ₫** ngày 29/11/2026 được xác nhận lúc 21:56:54 qua webhook HTTP 204. Tra cứu có chữ ký của payOS báo `PAID` và khớp biên nhận. PostgreSQL có đúng một dòng `PAYOS_TOPUP` hoàn tất, số dư tăng từ 0 ₫ lên 10.000 ₫. MIS theo dõi tiền nạp riêng với tiền thu đơn. [Đối soát](FINANCIAL_RECONCILIATION_READINESS.md)
- **Giao hàng và tài chính.** Đơn đã giao trên LIVE, có hai ảnh chứng từ. GPS kiểm tra bán kính 150 m quanh điểm giao. Ví Driver có 5.760 ₫ từ phí giao của đơn trả trước. Phần Seller chờ quyết toán là 56.050 ₫ và khả dụng 0 ₫ tại mốc kiểm. Mức rút tối thiểu của Seller và Driver là 50.000 ₫. Admin đối soát chứng từ chi phải khác Admin xử lý chuyển khoản.
- **Đăng ký và Google.** Đăng ký email công khai cho Customer, Seller và Driver đang bật. Customer trên LIVE đã nhận OTP, tạo tài khoản, liên kết Google trong Cài đặt và đăng nhập lại bằng Google. Google Signup cho Customer đã bật. Hồ sơ Seller và Driver mới vẫn qua Admin. [Trạng thái đăng ký](https://aiflower.id.vn/api/v1/auth/social/registration) · [Điều khoản công bố](https://aiflower.id.vn/terms)

Kiểm tra catalog LIVE trong phiên chỉ đọc. Hồng đỏ trả ID 1. Ly hồng trả ID 2, 4 và 6. Tulip vàng trả danh sách rỗng. Với yêu cầu “Gợi ý bó hoa hồng”, Gemini chọn ID 1 từ 6 lựa chọn, giá từ 350.000 ₫, tồn sẵn bằng 0 và nhắc khách nêu số lượng, ngày nhận vì mẫu làm theo đơn.

Ở lần kiểm ngày 29/11, giới hạn tối đa 200.000 ₫ cho hoa ly trả danh sách rỗng. Giới hạn 300.000 ₫ trả hai mẫu trong mức giá. Pink Melody có 10 bó có sẵn và bước kiểm kho từ chối số lượng 11. MIS kỳ ngày 29/11 ghi 66.200 ₫ thu đơn, 10.000 ₫ nạp ví Customer và 5.760 ₫ ghi có Driver theo ba chỉ tiêu riêng.

## Vận hành theo vai trò

- **Customer.** Đăng ký và xác thực OTP. Vào **Cài đặt → Đăng nhập liên kết** để liên kết Google. Trong **Ví AI FLOWER → Nạp tiền**, chọn số tiền, tạo VietQR và kiểm tra trạng thái khi trở về. Tại checkout, chọn biến thể, địa chỉ VIETMAP, khung giao và kiểm tra báo giá trước khi xác nhận. Customer dùng số dư để mua hàng.
- **Seller.** Lưu điểm lấy, giờ hoạt động, bán kính và công suất trong **Cửa hàng**. Cập nhật danh mục trong **Sản phẩm**. Vào **Đơn hàng** để chuẩn bị và bàn giao. **Ví doanh thu** có nạp qua payOS, tài khoản nhận tiền và yêu cầu rút khi số dư khả dụng đạt 50.000 ₫.
- **Driver.** Bật sẵn sàng và nhận chuyến trong **Giao hàng**. Khi đến điểm giao, cập nhật GPS, gửi hai ảnh và nhập OTP người nhận. Báo COD thực thu theo chuyến. Vào **Thu nhập → Ví thu nhập tài xế** để xem ghi có từ đơn trả trước, đăng ký tài khoản nhận tiền và yêu cầu rút.
- **Admin.** Duyệt hồ sơ Seller/Driver trong **Duyệt hồ sơ** và điều phối ở **Vận đơn & Tuyến giao**. Trong **Đối soát Seller → Xác minh thụ hưởng**, dùng dữ liệu đã đối chiếu từ chứng từ ngân hàng. Trong **Kiện hàng chờ quyết toán**, kiểm tra luồng tiền, chi phí giao và mã chứng từ. Chi phí giao khác số báo giá phải đi qua hồ sơ **Chênh lệch phí giao** và Admin khác duyệt. Sau chuyển khoản, Admin đối soát khớp số tiền, bốn số cuối tài khoản và mã chứng từ trước khi ghi **Đã chi**. Tải CSV trong MIS theo ngày Việt Nam.

## Railway và quay lui ứng dụng

Mở project **thriving-freedom → staging**. Backend `AI-FLOWER` dùng database `ai_flower_commercial` và volume media hiện hữu. Frontend `ai-flower-frontend` chứa biến công khai của bản đồ nền VIETMAP. Đặt khóa Services của VIETMAP, Resend, Google, Gemini và payOS vào **Variables** của Backend. Hạn chế referer cho khóa Tilemap. Kiểm SHA ở **Deployments** của cả hai service và gọi `/ready` cùng `/frontend-health` sau deploy.

Checkout và payOS đang mở công khai dưới trần tổng 1.000.000 ₫ của đợt mở. Hạn mức nạp Customer còn lại giữ chỗ cho số dư và link đang chờ. Theo dõi `COMMERCIAL_PILOT_TOTAL_VND`, `COMMERCIAL_PILOT_CUSTOMER_DAILY_VND` và `COMMERCIAL_PAYOS_MAX_ORDER_VND` trong Railway. Hai biến `COMMERCIAL_PAYOS_WALLET_FUNDING_ENABLED` và `COMMERCIAL_PAYOS_SELLER_FUNDING_ENABLED` điều khiển tạo link nạp. Nếu cần ngừng phát sinh thêm, tắt hai biến nạp và giữ webhook hoạt động. Đối soát link đang mở trước khi quay lui về bản chưa hỗ trợ ví. Giữ các bảng ví và chứng từ đã phát sinh, rồi kiểm lại SHA và health hai service.

## Nghiệm thu tiền thật

Trong **Ví AI FLOWER**, xem số dư trước khi tạo VietQR. Đối chiếu tên người nhận và số tiền trên payOS trước khi tự xác nhận qua ngân hàng. Khi về website, xem trạng thái và lịch sử. Nếu tài khoản đã bị trừ tiền mà ví còn chờ, dùng **Kiểm tra thanh toán** hoặc Admin tra soát giao dịch hiện có, giữ nguyên link nạp đang xử lý.

Đối với COD, Driver cập nhật số tiền thực thu và ảnh chứng từ trong chuyến. Admin duyệt chứng từ thu sau khi đối chiếu. Tài khoản Driver chỉ nhận ghi có ví cho phần phí giao của đơn trả trước đã hoàn tất. Ví Driver của đơn payOS hiện có 5.760 ₫. Quy trình COD có bằng chứng TEST và đang chờ chuyến thu tiền thật.

Đối chiếu một lần trong dashboard payOS gồm tên và mã kênh thương mại, ngân hàng, tên người nhận và 4 số cuối của tài khoản nhận. Owner xác nhận hạn mức và phạm vi thử thanh toán, hoàn tiền và rút doanh thu Seller. Chỉ dùng bằng chứng của nhà cung cấp hoặc chứng từ ngân hàng để ghi nhận tiền thực. Kênh đang dùng callback cho hệ thống khác cần được kiểm tra trước khi xác nhận URL mới. [Tài liệu payOS](https://payos.vn/docs/api/)

## Checkpoint, khôi phục và đối chiếu

Checkpoint `checkout-2bd6c40-20261129T081309Z` bắt đầu lúc 15:13:09 ngày 29/11/2026. Chế độ bảo trì của Backend thương mại chặn nghiệp vụ ghi và worker, health liveness trả 200 và readiness trả 503 trong cửa sổ sao lưu. Job migration không có replica hoạt động khi chụp. Chỉ sử dụng database `ai_flower_commercial` và thư mục `/srv/ai-flower-media/delivery_photos/commercial-live` đang phục vụ staging.

- `pg_dump -Fc` và manifest sử dụng cùng snapshot PostgreSQL đọc; archive toàn bộ cây media và tính SHA-256 trước/sau. Dùng CMS AES-256-GCM tại nguồn để mã hóa dump, archive và hai manifest. Bốn bản mã đã đối chiếu SHA-256 khi nhận trên máy Owner. Private key phục hồi dùng Windows DPAPI của tài khoản nhận, có kiểm tra ACL của kho lưu trữ.
- Khôi phục trong container PostgreSQL 16.16 với pgvector 0.8.7, network `none`, không publish port, PostgreSQL và thư mục giải mã lưu trên `tmpfs`. Kiểm tra 66 bảng về nội dung, 43 sequence, 11 invariant nghiệp vụ, ACL và quyền runtime. Đối chiếu tương đương các biểu thức CHECK được PostgreSQL chuẩn hóa khi đọc lại DDL.
- Khôi phục 21 tệp media và đối chiếu tất cả hash. 18 cặp tham chiếu nội bộ và kích thước hợp lệ gồm ảnh shop, ảnh sản phẩm/biến thể, video và các trường chứng từ nếu có bản ghi. Ảnh đánh giá lưu trong database được kiểm theo hash bảng.
- Chạy thử chính xác SQL `20261129_provider_location_verification.up.sql` hai lần trên bản clone. Sau khi đạt, chạy trên staging bằng role sở hữu schema thương mại trong một transaction. So số dòng và hash 66 bảng nguồn ngay trong transaction, giữ các trường sơ cấp của phê duyệt địa chỉ và kiểm tra quyền function chống sử dụng lại proof. Git blob SQL có SHA-256 `9f4d9b97e0ff78a2bc4eca4806329d44463741cda821ce5a6a161729cbccdbb3`.
- Đối chiếu sau cả Backend và Frontend `2bd6c40`, rồi chạy lại với hai service `e36ee0c`. 22 bảng nghiệp vụ giữ số dòng và hash, gồm tài khoản, hồ sơ, shop, danh mục, sản phẩm, biến thể, tồn kho và ví. Manifest toàn bộ media trùng khớp. Mốc kiểm tra gồm 4 tài khoản, 3 hồ sơ onboarding, 1 shop, 8 danh mục, 7 sản phẩm, 9 biến thể và 1 ví. Dataset thương mại chưa có đơn, khoản thanh toán, lô tồn hoặc biến động ví ở mốc đó.

## Chuyển tên miền và quay lui

`aiflower.id.vn` đã chuyển sang Railway `staging → ai-flower-frontend`, port 8080. P.A Việt Nam lưu bản ghi `ACNAME @ y9ktq1t9.up.railway.app` với TTL 360 giây. Hai nameserver `ns1.dotvndns.vn` và `ns2.dotvndns.vn` trả đích IPv4 khớp Railway. Railway xác nhận domain và TLS hợp lệ. Academic vẫn chạy tại hostname riêng. [Thương mại](https://aiflower.id.vn) · [Academic dự phòng](https://ai-flower-frontend-academic-demo.up.railway.app)

Mốc chuyển DNS trước bản cập nhật hiện tại dùng Backend `dd6c1418-ef2d-4199-9265-8dc23d6fd173` và Frontend `8baa3f1e-210e-439f-9a13-5053325439c3` ở commit `a21874a`.

- Bản ghi xác minh `_railway-verify` hiện hữu đã được Railway chấp nhận. MX, SPF, DKIM, DMARC, Resend, `www` và nameserver được giữ nguyên. Cấu hình CORS, same-origin proxy, cookie Secure/HttpOnly và URL điều khoản hướng về apex theo thiết kế. Phiên Customer Pilot cần đăng nhập để xác minh cookie và checkout đầu-cuối.
- Nếu tra soát tại P.A Việt Nam, mở DNS của `aiflower.id.vn`, tìm bản ghi `ACNAME`, host `@`, TTL `360` và đối chiếu đích `y9ktq1t9.up.railway.app`. Bản ghi này đã lưu thành công.
- Nếu cần trả apex về Academic, gỡ tên miền khỏi Frontend thương mại, rồi gắn lại đúng Frontend Academic port 8080. Lấy đích và TXT từ liên kết Railway mới. Giá trị cũ `6ejdm73x.up.railway.app` là dấu mốc đối chiếu. Chỉ dùng lại khi Railway phát hành đúng giá trị đó. Cập nhật đúng bản ghi web được cấp, rồi kiểm tra TLS, health và cả hai hostname Railway.
- Nếu chỉ lỗi code, giữ định tuyến và quay về deployment thương mại gần nhất đã xác thực. Baseline có Backend `b84734cd-df7d-4727-bc52-a1f63c844b41` và Frontend `4e277f55-6ba5-4209-991a-8ac43eb6576e` tại `b393613`. Kiểm tra health, cờ checkout, đăng ký và kết quả catalog sau quay lui.
- Đối chiếu 22 bảng nghiệp vụ và 21 tệp media với checkpoint khi phát hiện chênh lệch. Giữ giao dịch mới và dùng restore cô lập để kiểm trước khi cân nhắc phục hồi dữ liệu LIVE.

Tài liệu tham chiếu [Thiết lập custom domain Railway](https://docs.railway.com/networking/domains/working-with-domains) · [VIETMAP Autocomplete v4](https://maps.vietmap.vn/docs/map-api/autocomplete-version/autocomplete-v4/) · [VIETMAP Place v4](https://maps.vietmap.vn/docs/map-api/place-v4/) · [Chính sách gửi Resend](https://resend.com/legal/acceptable-use)
