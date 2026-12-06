# W08 — Owner kiểm thử song song

Chỉ dùng môi trường TEST tổng hợp. LIVE tiếp tục Demo Read-Only; không nhập credential, chứng từ hoặc thông tin khách hàng thật vào TEST.

## Truy cập

- Chrome riêng đã mở sáu tab: Customer A/B, Seller, Driver, Financial Admin và Admin nghiệp vụ. Bấm **Đăng nhập tài khoản TEST này**, sau đó **Mở workspace**. Mỗi tab có phiên riêng.
- Bảng điều khiển trong chính Chrome này: `https://pilot.flower.test/__owner_test`. Hostname/TLS được cấu hình riêng cho tiến trình TEST, không thay DNS hoặc hosts hệ thống.
- Trạm ví và phê duyệt kép riêng: `http://127.0.0.1:18580/__owner_test`. Không dùng nó để kết luận MIS Commercial đã đạt; cấu hình môi trường hai trạm khác nhau.
- Các trạm chỉ truy cập trên máy Owner, không phải URL công khai hoặc thiết bị Android/iOS thật. Không đưa manifest tài khoản TEST lên GitHub.

## Luồng mua hàng COD/payOS mô phỏng

1. Customer: tìm sản phẩm, kiểm tra giá và tồn kho; thêm giỏ, chọn địa chỉ và lịch giao hợp lệ. Thử mã giảm giá hợp lệ/không hợp lệ trước khi đặt.
2. Với payOS: mỗi đơn có mã AFD riêng. Không chuyển khoản hoặc mở link provider bên ngoài. Financial Admin quay lại bảng điều khiển TEST, tải link và bấm **Nhận tiền TEST / replay**. Đây là thông báo provider mô phỏng, được gửi qua webhook thật của Backend TEST.
3. Hai Customer có thể tạo hai đơn cùng số tiền. Kiểm tra mã AFD và chủ tài khoản trong tra cứu payOS; bấm replay không được ghi nhận thêm tiền hoặc giữ kho lần hai.
4. Seller: xem đơn đúng shop, chuẩn bị hàng, kiểm tra tồn kho/reservation và danh sách sự cố. Không tự sửa số dư để hoàn tất luồng.
5. Driver: xem công việc, nhận cuốc, đi qua các trạng thái giao và yêu cầu chứng từ/OTP. Chrome này có GPS giả lập tại shop, không chứng minh GPS trên điện thoại hoặc vị trí giao thật. Không bỏ qua kiểm tra vị trí nếu chưa tới điểm giao TEST.
6. Customer/Seller/Driver: gửi yêu cầu sự cố hợp lệ. Admin xem bằng chứng, yêu cầu bổ sung và xử lý theo quyền; thử thao tác sai vai trò phải bị Backend từ chối.
7. Financial Admin: tra cứu AFD/AFV/AFS, so sánh tài khoản AI FLOWER nhận tiền với chủ đơn/ví. Danh tính người chuyển ngân hàng không được suy ra từ chủ tài khoản AI FLOWER.
8. Đối chiếu MIS theo cùng kỳ và trạng thái đơn; đơn chưa giao/chưa đủ điều kiện không được tính thành doanh thu đã thực hiện.

## Ví TEST và hoàn tiền

Trạm ví riêng có schema W02–W05 + W08.4, mock provider và hai Financial Admin TEST. Kiểm tra funding, checkout, hoàn từng phần/kiện, đúng nguồn tiền, REVIEW, consent, ví khóa và phê duyệt độc lập. Người tạo không được tự duyệt. Hồ sơ hết hạn hoặc khóa quyết định đóng phải bị chặn. Không coi số dư mô phỏng là tiền thật hoặc bằng chứng pháp lý/provider.

## Ghi lỗi

Ghi vai trò, trang, thời điểm ICT, bước tái hiện, kết quả mong đợi/thực tế và mã đơn TEST. Ảnh chỉ chứa dữ liệu tổng hợp; không gửi mật khẩu, cookie, token hoặc signature. Nếu mạng lỗi sau khi gửi, tải lại và kiểm tra trạng thái trước khi gửi lại cùng khóa idempotency. Không tạo đơn/chi tiền mới chỉ để sửa một kết quả đã commit.

## Giới hạn còn mở

- Public Wallet tiền thật: **NO-GO — LEGAL/PAYMENT-PROVIDER BLOCKED**.
- Thiết bị thật, GPS thật, ngân hàng thật, email/provider thật chưa được nghiệm thu bằng các fixture này.
- #4–#6 LIVE tiếp tục REVIEW_REQUIRED; không có thao tác hoàn khoản 292.000đ hoặc thay đổi dữ liệu LIVE trong lượt W08 này.
