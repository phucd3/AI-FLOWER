# Candidate cho SELF_HOSTED_TEST

Gói frontend và relay WebSocket cục bộ áp dụng riêng cho aiflower-protected-test. API, migration, media và dữ liệu dùng contract của baseline. Image ID phải khớp manifest trước khi chạy. Hosted CI và chứng nhận GHCR thuộc cổng riêng.

## Điều kiện trước khi đổi route TEST

- Soak tại 18088 đủ 24 giờ và có biên nhận cuối đạt. Owner cấp phép riêng cho public TEST và xác nhận cửa sổ. Reboot và cutover Production có phê duyệt riêng.
- Kiểm Docker context desktop-linux, Compose project aiflower-protected-test, provenance TEST, payOS và Visual AI v2 tắt. Edge duy nhất bind loopback 18089. Relay chỉ dùng transit và auth. Đối chiếu mount tuyệt đối, image ID, SHA, checksum và Caddy.
- Lưu DB/media synthetic, image ID gốc và cấu hình edge. Đặt FLOWER_TEST_WEB_IMAGE, FLOWER_TEST_WS_IMAGE và FLOWER_TEST_EDGE_FILE theo manifest. Duyệt Compose config trong bộ nhớ và chỉ công bố biên nhận đã che thông tin xác thực.
- Chọn base Compose ở C:/AI-FLOWER-HOSTING/protected-test cùng overlay của gói này. Khởi động relay và đợi health, sau đó cập nhật web và edge trong cửa sổ được duyệt. Bỏ bootstrap và migration. Kiểm 18088, readiness có phiên, 401 mặc định, camera policy, API/media và WSS có phiên. Phối hợp cơ chế khởi động protected TEST để tái sử dụng đúng Compose overlay sau reboot.
- Sau readiness và WSS, Owner dùng điện thoại thật thử camera trước/sau, kéo/cắt, nút xác nhận và chọn ảnh.

## Rollback TEST

Dùng base Compose và image đã xác minh của a046e5a. Khôi phục web và edge từ base, tháo relay sau khi edge gốc sẵn sàng. Giữ API, volumes, database, connector và tunnel. Kiểm readiness có phiên trả 200 và anonymous 401. Nếu rollback chưa đạt, giữ cổng TEST từ chối phục vụ đến khi cấu hình và image đúng. Production vẫn phục vụ trên Railway.
