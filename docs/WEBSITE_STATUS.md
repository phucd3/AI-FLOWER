# Protected TEST và phương án dùng tên miền chính

## Kiểm tra trong lượt bàn giao cuối

HTTPS tên miền chính hợp lệ. `/` và `/ready` trả 200 ở chế độ Public Read-only. `GET /api/v1/products` trả 200 với tám sản phẩm snapshot. API và trang chi tiết của một sản phẩm đều trả 200. API lọc danh mục dùng `/api/v1/products?category=...` và trả 503 ở profile hiện tại. `/login` và `/api/v1/ready` cũng trả 503. `/api/v1/auth/me` trả 401.

Chrome desktop 1440 px và giả lập mobile 390 px hiển thị banner, sáu sản phẩm nổi bật và trang chi tiết. Hai kích thước kiểm tra đều không tràn ngang. Kiểm trên điện thoại thật và đăng nhập bằng fixture còn mở.

Protected TEST trả HTTP 530, Cloudflare Error 1033, trên `/ready` và cổng đăng nhập. Chưa có connector được xác minh cho tunnel TEST. Khôi phục cần một môi trường tin cậy có quyền connector và origin TEST. Phiên này chỉ gọi HTTPS ẩn danh trên các đường dẫn đã biết.

## Bằng chứng trước đó

Ngày 25/12/2026 ICT, yêu cầu HTTPS ẩn danh tới `https://test.aiflower.id.vn/`, `/api/v1/products`, `/media/` và đường dẫn kiểm tra WS đều trả HTTP 530 có Cloudflare Error 1033. Bài kiểm tra đường dẫn WS là HTTPS thường. Chưa có WebSocket handshake, kiểm ảnh cụ thể hoặc bằng chứng chặn truy cập ở lớp ứng dụng.

Windows có một tiến trình cloudflared, nhưng chưa có bằng chứng liên kết tiến trình đó với đúng tunnel TEST hoặc phiên kết nối Cloudflare đang hoạt động. Bản ghi trước/sau reboot ngày 23/12 xác nhận có lần boot mới và chứa phép đếm DB/media. Hai bản ghi không có fingerprint cấu hình ingress hoặc log kết nối đủ để kết luận nguyên nhân 1033. Hồ sơ restart connector ngày 21/12 là kết quả lịch sử. Security Hold giữ nguyên.

## Quyết định triển khai để trình Owner

Giữ chế độ đang phục vụ tại apex trong khi chạy bản học thuật trên Protected TEST với database và media tổng hợp. Khi có môi trường tin cậy, kiểm identity của tunnel và origin rồi nghiệm thu HTTPS, API, ảnh, WebSocket, chặn truy cập ẩn danh và các luồng của bốn vai trò trên cùng bản build.

Phương án cho `aiflower.id.vn` là đưa bản thương mại đã nghiệm thu lên apex sau khi đối chiếu restore database và media cũ, kiểm COD/payOS sân thử, reconciliation, rollback và có phê duyệt triển khai đúng phạm vi. Nếu đến hạn báo cáo mà TEST còn 1033, dùng bản học thuật cô lập để trình diễn và trình bày apex theo phạm vi thực tế. Chưa có đề nghị đổi DNS, chuyển apex sang Academic hoặc mở checkout thật.
