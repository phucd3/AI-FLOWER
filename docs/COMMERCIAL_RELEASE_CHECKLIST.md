# Checklist phát hành AI FLOWER

## Điều khoản cần Owner duyệt

Đề xuất công bố `public-registration-2026-11-v1`. [Toàn văn theo từng phiên bản](../frontend/src/pages/CommercialTerms.jsx).

- Email hợp lệ có thể đăng ký Khách hàng, Người bán hoặc Tài xế. Khách hàng được kích hoạt sau khi nhập đúng OTP. Người bán và Tài xế xác thực email rồi chờ Admin xét duyệt trước khi làm nghiệp vụ. Nếu mở đăng ký Google ở đợt riêng, chỉ tạo tài khoản Khách hàng.
- Đặt hàng và thanh toán thật tiếp tục giới hạn theo quyền và hạn mức Owner Pilot.
- Khi nhập địa chỉ, AI FLOWER gửi nội dung trường địa chỉ và khu vực cho VIETMAP để gợi ý và tra tọa độ. Tên và số điện thoại có trường riêng. VIETMAP nhận tọa độ cần thiết để định tuyến xe máy, tính khoảng cách và ETA.
- Khi mở bản đồ, trình duyệt truy vấn ô bản đồ OpenStreetMap theo vùng nhìn. Nhà cung cấp có thể nhận IP và dữ liệu kỹ thuật của yêu cầu. Trình duyệt chỉ yêu cầu quyền vị trí khi người dùng chọn dùng vị trí hiện tại. Người dùng có thể từ chối và ghim thủ công. AI FLOWER lưu tọa độ khi người dùng lưu địa chỉ hoặc hồ sơ cửa hàng. Điểm được xác minh trước khi chốt đơn.
- Giữ thời hạn đơn hàng 24 tháng, ảnh/chứng từ thông thường 12 tháng, hồ sơ thuộc diện lưu 10 năm là 120 tháng, GPS Driver thông thường 30 ngày, hồ sơ đăng ký chưa xác minh hết hiệu lực sau 24 giờ, ngoại lệ tranh chấp hoặc nghĩa vụ lưu giữ và thống kê MIS ẩn danh. Giữ thông tin liên hệ đã duyệt và email hỗ trợ `floweraimarket@gmail.com`.

## Bản phát hành chung

- [x] Đối chiếu chuỗi commit `782fea0 → 515c0dc → 2c0d5ab` và tích hợp trên nhánh riêng.
- [x] Tách cờ email công khai khỏi checkout, Google Signup, COD và payOS. Dùng ngân sách đăng ký riêng để giữ dung lượng cho OTP khôi phục.
- [x] Tích hợp Address Picker, tra địa chỉ, lưu ghim và GPS, đồng bộ trạng thái xác minh. Admin xác minh điểm giao và điểm lấy trước khi chốt. Kết quả Place v4 định vị địa chỉ. Quy trình xác minh vận hành còn kiểm tra điểm thực tế.
- [x] Tách phí dự kiến theo tuyến xe máy khỏi báo giá chốt đơn. Giữ token, TTL 5 phút, kiểm soát dùng một lần và tái kiểm tra tồn kho, công suất, giá và lịch.
- [x] Hiển thị khung giờ, lý do theo shop, tình trạng tồn kho và gợi ý ngày khả dụng trong bảy ngày tới. Tái sử dụng giờ hoạt động khi shop chưa định nghĩa lịch riêng. Giữ các cửa sổ đã đặt và các vùng giao đang có.
- [x] Nâng cấp UI Checkout, Assistant, chọn lại ảnh thư viện, chống trùng theo SHA-256 và video ưu tiên phát tắt tiếng. Sau video, ưu tiên ảnh biến thể đang chọn. Giữ file đang dùng.
- [x] Kiểm tra LIVE chỉ đọc healthcheck, đăng ký và catalog. Hai URL khác nhau ở từng sản phẩm ID 4 và 7 có cùng SHA-256. Chuẩn hóa tham chiếu khi đọc chi tiết hoặc khi Seller lưu sản phẩm bằng bản mới.
- [x] Build production thương mại và Academic. Chạy 81 frontend tests, 744 backend tests và 12 subtests. Tám ca payOS cần PostgreSQL cách ly, được theo dõi riêng ở mục tài chính.
- [x] Browser E2E với PostgreSQL TEST ở 360/390/768/1024/1440/1920. Xác minh OTP fixture, ba vai trò, IP/email rate limit, quyền ngoài pilot, Google fixture, định tuyến fixture, COD, MIS, chuyển chế độ trợ lý và video WebM.
- [ ] Triển khai riêng Backend rồi Frontend cùng SHA. Đối chiếu điểm phục hồi, kiểm tra schema chỉ đọc và healthcheck. Giữ patch staged và schema hiện có.

## Mở đăng ký sau khi điều khoản được duyệt

1. Chốt SHA đang ACTIVE cho cả hai service. Đóng email signup theo phạm vi Backend bằng `PUBLIC_REGISTRATION_ENABLED=false` và `COMMERCIAL_PUBLIC_EMAIL_SIGNUP_ENABLED=false`. Chờ deploy đúng SHA, `/ready` 200 và `/api/v1/auth/social/registration` trả `email_public=false`. Quản lý hồ sơ và phiên tài khoản đã xác thực vẫn hoạt động.
2. Trên Frontend, đặt `VITE_COMMERCIAL_PUBLIC_REGISTRATION_TERMS=true` và `VITE_COMMERCIAL_PUBLIC_REGISTRATION_TERMS_APPROVED=true` bằng thay đổi riêng service. Giữ biến tên, địa chỉ, email và thời hạn hiện có. Xác nhận `/frontend-health` 200 và trang `/terms` hiển thị đúng phiên bản cùng toàn văn đã công bố.
3. Resend Dashboard → chọn đúng team thương mại → **Usage**. Đối chiếu số đã dùng, hạn mức ngày/tháng, giới hạn request và ngân sách OTP khôi phục. Đặt `PUBLIC_REGISTRATION_OTP_DAILY_LIMIT` theo quota thực tế sau khi chừa lưu lượng ngoài AI FLOWER. Đặt `COMMERCIAL_PUBLIC_SIGNUP_OTP_DAILY_LIMIT` nhỏ hơn trần chung. Hai giới hạn theo ngày UTC và bao gồm lượt gửi lại.
4. Backend dùng `COMMERCIAL_TERMS_VERSION=public-registration-2026-11-v1`, URL cùng origin, `PUBLIC_REGISTRATION_ENABLED=true`, `COMMERCIAL_PUBLIC_EMAIL_SIGNUP_ENABLED=true`, `COMMERCIAL_OWNER_PILOT_ONLY=true`. Giữ ID/mapping Owner, Google và thanh toán hiện hành. Xác minh cùng SHA và patch staged vẫn chờ. Sau đó nghiệm thu Resend và ba vai trò bằng hộp thư Owner kiểm soát ngoài mapping cũ.
5. Đóng khẩn cấp bằng hai cờ ở bước 1. Nếu cần phục hồi code, đóng email trước rồi rollback Frontend và Backend về bản đã kiểm tra. Kiểm lại hai cờ và phiên bản điều khoản sau rollback vì cấu hình có thể trở về bản trước. Giữ nguyên dữ liệu đã phát sinh.

## Nghiệm thu nghiệp vụ sau đăng ký

- [ ] Google Login liên kết với Customer có sẵn và giữ ID. Google Signup có điều kiện nghiệm thu riêng và chỉ tạo Customer.
- [ ] Gemini thương mại với catalog thật. Lập chỉ mục Embedding, hiệu chỉnh Semantic rồi Hybrid, kiểm chatbot, Vision, Seller Copilot và Admin Logistics Copilot theo từng cờ. Giữ quota và fallback.
- [ ] VIETMAP LIVE Autocomplete v4, Place v4 và Route v4 xe máy. Đối chiếu điểm giao và điểm lấy đã xác minh, vùng giao, lịch, giá, ETA và SLA trên phiên Customer Owner.
- [ ] COD Owner Pilot từ Customer đến Seller, Driver, Admin. Đối chiếu tồn kho, sổ cái, OTP giao nhận, ảnh, đánh giá và MIS/CSV `LIVE OWNER PILOT`.
- [ ] Sau COD, payOS thật chờ Owner duyệt kênh merchant, tài khoản nhận và số tiền. Đối chiếu webhook ký, chống xử lý trùng, ví, hoàn tiền, doanh thu, rút tiền và hai Admin độc lập.
- [ ] Backup nhất quán PostgreSQL và media thương mại trong cửa sổ dừng ghi đã chốt. Restore offline và xác minh hash, ACL, schema, sổ cái, media trước khi chuyển `aiflower.id.vn`. Theo dõi healthcheck, rollback và giữ Academic dự phòng.
- [ ] Ghi kết quả theo bằng chứng, gồm LIVE, TEST và các điều kiện còn thiếu.

## Hạng mục Academic và bàn giao

- [x] Ghi nhận kết quả Owner đã báo cáo cho 12 ca holdout, Vision và Embedding. Không chạy lại benchmark trong đợt phát hành thương mại.
- [x] Giữ nguyên deployment Academic, nhánh rollback, cấu hình Google, Resend, vector, namespace, cutoff và các cờ Academic hiện hành.
- [ ] Khép các mục Academic còn thiếu bằng bằng chứng riêng, gồm nguyên nhân lỗi provider nếu còn thiếu artifact, OTP đăng ký LIVE, hành vi quản lý Seller/Driver và khôi phục database/media Academic. Bản restore staging được Owner xác nhận là PASS thuộc mục phục hồi staging cũ. Hai capture database và media staging chưa có bằng chứng dừng ghi liên tục.
- [ ] Bàn giao cuối dự án sau khi nghiệm thu thật các luồng còn mở. Xác nhận quyền quản trị, điểm phục hồi, tài liệu kỹ thuật và ma trận nghiệm thu theo môi trường.
