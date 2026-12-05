# Quy trình phát triển và phản biện AI Flower

- Áp dụng trong worktree hiện tại. Giữ thay đổi đang có và các quy tắc nghiệp vụ, phân quyền, vận hành đã được phê duyệt. Đọc [checklist nghiệm thu](docs/DEVELOPMENT_ACCEPTANCE.md) theo phần liên quan.
- Với mỗi chức năng hoặc nhóm thay đổi có ý nghĩa, lần lượt phân tích như kiến trúc sư, triển khai và viết test như lập trình viên full-stack, rồi phản biện như giảng viên khó tính, chuyên gia thương mại điện tử/TPS/CRM/MIS/DSS, kiểm toán viên nghiệp vụ, QA và reviewer bảo mật. Kiểm tra từ góc nhìn Customer, Seller, Admin, Driver theo phạm vi ảnh hưởng.
- Trước khi báo hoàn thành, rà diff và phụ thuộc, tìm lỗi dữ liệu, công thức, quyền, tiếng Việt và UI/UX. Kiểm giao diện thật khi đổi UI. Gọi trực tiếp API trên TEST với fixture hợp lệ, không hợp lệ và tài khoản có/không có quyền để xác nhận Backend tự thực thi hợp đồng. Xác nhận lỗi bằng test an toàn, sửa nguyên nhân, thêm regression test và chạy lại. Áp dụng Definition of Done trong checklist.
- Validation ở cả Frontend và Backend. Backend quyết định giá, giảm giá và tổng tiền. Đơn mới dùng VND nguyên theo chính sách hiện có. Bảo toàn dữ liệu tài chính lịch sử, mô hình một Admin, step-up authentication và audit.
- Thực hiện lượt review riêng cho tài chính, bảo mật và release quan trọng. Dùng reviewer riêng khi khả dụng và được phép. Ghi rõ tự review, review bởi agent khác hoặc kiểm toán độc lập theo bằng chứng thực tế.
- Ghi lỗi xác nhận, mức P0–P3 và bằng chứng đã che dữ liệu nhạy cảm vào [BUSINESS_LOGIC_AUDIT.md](BUSINESS_LOGIC_AUDIT.md). Ghi rõ kiểm tra còn thiếu. Giữ nguyên kết quả mong muốn của test trừ khi yêu cầu hoặc hợp đồng được duyệt thay đổi.
- Giữ nguyên Academic và LIVE. Chỉ thực hiện kiểm thử có ghi, migration thử và tích hợp trên TEST đã xác minh với fixture và dịch vụ sandbox. Tránh mọi giao dịch tiền thật. Migration LIVE cần backup, diễn tập restore đạt, release gate đạt và phê duyệt vận hành theo [runbook](docs/DEPLOYMENT_RUNBOOK.md).
- Giới hạn review theo diff và phụ thuộc bị ảnh hưởng. Chạy test liên quan trong lúc phát triển, chạy full regression ở milestone. Báo cáo ngắn gọn kết quả, bằng chứng và trở ngại.


## Cổng chất lượng bắt buộc — toàn dự án

- Chủ động tìm lỗi dù nhỏ. Kiểm cảnh báo, ca biên, giao diện, chính tả, logic nghiệp vụ và nợ kỹ thuật. Mỗi chức năng đang hoạt động vẫn cần đối chiếu với hợp đồng và dữ liệu.
- Kiểm ca thành công, ca từ chối, giá trị biên và xử lý đồng thời theo phạm vi ảnh hưởng. Đối chiếu Frontend, Backend, API, PostgreSQL và tài liệu. Rà bảo mật, phân quyền, hiệu năng, tính toàn vẹn dữ liệu và trải nghiệm người dùng.
- Sau mỗi bản sửa lỗi, chạy hồi quy phù hợp và lưu bằng chứng. Không sửa kỳ vọng, bỏ qua hay vô hiệu hóa test để che lỗi. Chỉ đánh dấu PASS khi có bằng chứng thực tế cho đúng phạm vi và phiên bản.
- Ghi nhận mọi lỗi, xác định mức độ, xử lý nguyên nhân và chạy lại kiểm thử. Nếu phải hoãn, ghi phạm vi, tác động, bằng chứng và lý do, rồi xin Owner chấp thuận. Khi chưa có chấp thuận hoặc thiếu bằng chứng, ghi rõ cổng còn mở.
- Phản biện như giảng viên khó tính. Đặt câu hỏi về kiến trúc, nghiệp vụ, bảo mật, dữ liệu và khả năng triển khai, rồi kiểm chứng các giả định có tác động.
- Trước khi kết luận mỗi giai đoạn, thực hiện Final Critical Review độc lập với lượt triển khai. Dùng reviewer riêng khi có thể và được phép. Báo cáo phạm vi, bằng chứng, vấn đề còn tồn tại và giới hạn xác minh. Nếu thiếu review độc lập hoặc bằng chứng bắt buộc, ghi BLOCKED cho cổng tương ứng.
- Tuân thủ mọi cổng phê duyệt. Chỉ thay đổi LIVE khi có quyền rõ ràng cho đúng thao tác và mọi điều kiện vận hành đã đạt.
