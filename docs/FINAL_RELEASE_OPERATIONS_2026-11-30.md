# Phát hành thương mại AI FLOWER

## Trạng thái ngày 29/11/2026, giờ Việt Nam

- **Website thương mại.** Backend `c5070897` và Frontend `2c369e1f` cùng chạy `b45e786` trên Railway staging. `/ready` và `/frontend-health` trả HTTP 200. Catalog và media đọc từ cơ sở dữ liệu và volume thương mại hiện có. Academic có hostname riêng và `/ready` trả HTTP 200. [Website thương mại](https://aiflower.id.vn) · [Academic](https://ai-flower-frontend-academic-demo.up.railway.app)
- **Hồi quy.** Chromium và PostgreSQL TEST đi qua COD đủ bốn vai trò, OTP giao, ảnh chứng từ, SLA Express 120 phút và MIS. Thẻ Đăng nhập liên kết đã được kiểm tra ở 360, 390, 768 và 1.440 px với phản hồi tài khoản fixture. QR sau sửa được đọc lại từ ảnh chụp trình duyệt ở 360, 559 và 1.440 px. [CI bản phát hành](https://github.com/phucd3/AI-FLOWER/actions/runs/46269008866)
- **VIETMAP và COD.** Nền VIETMAP trả HTTP 200 ở 390 và 1.440 px. OpenFreeMap hiển thị ghim khi chủ động chặn nguồn ảnh nền. Seller và Customer xác minh hai điểm trên LIVE. Với cùng mẫu hoa 59.000 ₫, Express phí 12.000 ₫ và Standard phí 7.200 ₫. Tuyến Express báo 1,37 km và ước tính chạy xe 3 phút. Giao nhận COD tiếp tục được xác minh trong TEST.
- **Gemini.** Hai khóa có trên Backend. Kiểm tra model thành công với `gemini-3.1-flash-lite` và `gemini-embedding-2`. Namespace `gemini-retrieval-commercial-v1` chứa 7 vector 1.536 chiều. Cosine truy vấn hồng đỏ 0,806779, ly hồng 0,751700 và kết quả gần nhất của tulip vàng 0,688435. Semantic và Hybrid dùng 0,720. Hạn mức ứng dụng là 3 RPM/24 ngày cho nội dung, ngân sách input giới hạn hai lượt đặt chỗ quota/phút ở cấu hình đo, và 5 RPM/80 ngày cho embedding. Hạn mức tài khoản Google cần đối chiếu trong AI Studio. Seller Copilot chạy với dữ liệu mẫu sản phẩm chuẩn hóa. Admin Logistics đã gọi provider bằng số liệu fixture. Vision chờ ảnh mẫu có hash đã duyệt và Customer Owner đúng phạm vi.
- **payOS và MIS.** Kênh AI FLOWER đã lưu webhook `https://aiflower.id.vn/api/v1/payments/payos/webhook`. Xác minh API payOS và sổ cái cùng ghi **66.200 ₫** cho đơn `ORD-00000001-5249`, đúng một biên nhận `APPLIED`. MIS và CSV ghi một đơn và 66.200 ₫ tiền thu ngoài nền tảng dưới `LIVE_OWNER_PILOT`. Hạn mức đợt thử 71.000 ₫ và giới hạn một Customer vẫn có hiệu lực. Ví Customer có nạp mô phỏng trong DEMO/TEST. [Đối soát](FINANCIAL_RECONCILIATION_READINESS.md)
- **Giao hàng và doanh thu Seller.** Đơn đã sẵn sàng và có tài xế phân công. Khung giao là 09:00–10:00 ngày 30/11/2026. Ví doanh thu Seller đã bật, ghi 56.050 ₫ dự kiến và 0 ₫ khả dụng tại thời điểm đối chiếu. Sau giao, Admin đối chiếu chứng từ và quyết toán. Khi rút tiền, Admin đối soát phải khác Admin xử lý. Hệ thống đang có một Admin hoạt động.
- **Đăng ký và Google.** Đăng ký email công khai cho Customer, Seller và Driver đang bật. Customer trên LIVE đã nhận OTP, tạo tài khoản, liên kết Google trong Cài đặt và đăng nhập lại bằng Google. Google Signup cho Customer đã bật. Hồ sơ Seller và Driver mới vẫn qua Admin. [Trạng thái đăng ký](https://aiflower.id.vn/api/v1/auth/social/registration) · [Điều khoản công bố](https://aiflower.id.vn/terms)

Kiểm tra catalog LIVE trong phiên chỉ đọc. Hồng đỏ trả ID 1. Ly hồng trả ID 2, 4 và 6. Tulip vàng trả danh sách rỗng. Với yêu cầu “Gợi ý bó hoa hồng”, Gemini chọn ID 1 từ 6 lựa chọn, giá từ 350.000 ₫, tồn sẵn bằng 0 và nhắc khách nêu số lượng, ngày nhận vì mẫu làm theo đơn.

## Vận hành theo vai trò

- **Customer.** Đăng ký và xác thực OTP. Nếu đã tạo tài khoản bằng email, vào **Cài đặt → Đăng nhập liên kết** để liên kết Google bằng mật khẩu hiện tại. Tìm mẫu bằng trợ lý hoặc tìm kiếm, chọn biến thể, vào **Thanh toán** và lưu địa chỉ từ gợi ý VIETMAP. Chọn ngày và khung giờ rồi kiểm tra phí, ETA và thời hạn báo giá.
- **Seller.** Trong **Cửa hàng**, lưu điểm lấy đã xác minh, giờ hoạt động, bán kính và công suất. Trong **Sản phẩm**, cập nhật biến thể, tồn và media. Khi có đơn thật, vào **Đơn hàng** để xác nhận, chuẩn bị và bàn giao. **Ví doanh thu** chứa lịch sử, tài khoản nhận và yêu cầu rút khi tài chính được bật.
- **Driver.** Sau khi hồ sơ được duyệt, vào **Giao hàng**, bật sẵn sàng và nhận chuyến. Ghi nhận lấy kiện, giao đúng điểm và nhập OTP do khách cung cấp. Dùng ảnh chứng từ của chuyến và khai báo COD thực thu khi áp dụng.
- **Admin.** Duyệt hồ sơ Seller/Driver trong **Duyệt hồ sơ**. Dùng **Vận đơn & Tuyến giao → Xác minh điểm giao nhận** cho địa chỉ cần rà soát và điều phối theo SLA. Dùng **Đối soát Seller** với hồ sơ, chứng từ và người duyệt phù hợp. MIS và CSV nằm trong dashboard Admin.

## Railway và quay lui ứng dụng

Mở project **thriving-freedom → staging**. Backend `AI-FLOWER` dùng database `ai_flower_commercial` và volume media hiện hữu. Frontend `ai-flower-frontend` chứa biến công khai của bản đồ nền VIETMAP. Đặt khóa Services của VIETMAP, Resend, Google, Gemini và payOS vào **Variables** của Backend. Hạn chế referer cho khóa Tilemap. Kiểm SHA ở **Deployments** của cả hai service và gọi `/ready` cùng `/frontend-health` sau deploy.

Checkout và payOS có cờ mở công khai riêng. Giữ `COMMERCIAL_PUBLIC_CHECKOUT_ENABLED=false` và `COMMERCIAL_PUBLIC_PAYOS_ENABLED=false` trong khi nghiệm thu theo ID Customer được duyệt. Duy trì trần đơn, giới hạn theo ngày, xác minh điểm giao nhận và chống giao dịch trùng khi chuyển sang mở công khai. Nếu cần quay lui code, dùng deployment thương mại đã xác minh trong cùng environment, kiểm lại health và các biến sau khi quay lui. Nếu đã có giao dịch đang mở, tắt tạo link mới và duy trì xử lý webhook cho đến khi đối soát xong.

## Báo giá và xác nhận của Owner

Trong phiên Customer Pilot, chọn địa chỉ đã xác minh và một khung có thể giao. So sánh điểm giao với ghim GPS, kiểm tra điểm lấy của shop, rồi lấy báo giá Express và Standard cho cùng giỏ. Ghi thời điểm hết hạn báo giá, hạn giao dự kiến, khoảng cách, phí từng kiện, tiền hàng, giảm giá và tổng tiền. Đối chiếu Standard bằng 60% Express theo từng kiện, sau làm tròn. Gửi tổng tiền để Owner xác nhận trước khi chốt đơn.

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
