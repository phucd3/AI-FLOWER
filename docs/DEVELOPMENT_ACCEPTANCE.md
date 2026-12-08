# Nghiệm thu thay đổi AI Flower

## Một lượt phát triển và phản biện

1. Ghi phạm vi, các vai trò và module bị ảnh hưởng, hợp đồng API, quy tắc nghiệp vụ và ngoại lệ. Xác định đích TEST bằng danh tính môi trường, DB, origin, tài khoản và tích hợp sandbox trước khi dùng dữ liệu thử. Dùng [runbook triển khai](DEPLOYMENT_RUNBOOK.md) cho kiểm tra đích và các bước vận hành.
2. Triển khai và kiểm thử luồng thành công, lỗi, biên và phân quyền liên quan. Ưu tiên các lệnh theo module trong [Backend README](../backend/README.md) và [Frontend README](../frontend/README.md). Chạy nhóm pytest liên quan từ `backend` bằng đường dẫn file test cụ thể. Khi cần PostgreSQL integration, dùng `python backend/tests/integration/run_disposable.py` từ Git root và giữ các rào kiểm tra danh tính đích.
3. Đổi vai sang phản biện. Đọc diff và hợp đồng liên quan, đối chiếu UI thật theo vai trò và kích thước màn hình bị ảnh hưởng. Gọi API trực tiếp trên TEST bằng fixture hợp lệ, không hợp lệ và tài khoản thử theo ma trận quyền. Kiểm mã phản hồi, trạng thái lưu và tác dụng phụ theo hợp đồng. Với tài chính, bảo mật và release quan trọng, ghi phạm vi, người hoặc agent thực hiện lượt review riêng và giới hạn của lượt đó.
4. Ghi lỗi xác nhận vào [sổ bằng chứng](../BUSINESS_LOGIC_AUDIT.md). Dựng ca kiểm thử hồi quy bằng fixture an toàn, sửa nguyên nhân và chạy lại. Kiểm cả ca thành công lẫn việc dữ liệu giữ đúng trạng thái khi bị từ chối hoặc khi thao tác thất bại.
5. Chốt từng kiểm tra liên quan với trạng thái `PASS`, `FAIL`, `CHƯA KIỂM` hoặc `KHÔNG ÁP DỤNG` kèm lý do. Ghi đích TEST, revision hoặc diff, lệnh/test ID, kết quả và liên kết bằng chứng đã che dữ liệu nhạy cảm. Chạy full regression trên TEST tại milestone và ghi các bước vận hành còn chờ.

## Checklist phản biện theo phạm vi

### Validation và API

- Kiểm tra input ở cả Frontend và Backend, gồm quan hệ giữa các trường. Họ tên hỗ trợ Unicode và cách viết hợp lệ, loại chữ số và ký tự vô nghĩa. Đối chiếu định dạng điện thoại, email, địa chỉ, số lượng, tiền và ngày tháng.
- Kiểm null, bỏ trống, chỉ khoảng trắng, chuỗi quá dài, âm, 0, thập phân, NaN, Infinity và giá trị cực lớn theo kiểu dữ liệu và quy tắc từng trường. Kiểm Backend từ chối input ngoài hợp đồng ngay cả khi gửi trực tiếp.

### Thương mại điện tử

- Giá khuyến mãi ≤ giá gốc. Voucher ≤ giá trị hàng đủ điều kiện và giảm tối đa 100%. Phân biệt giá trị đơn tối thiểu với tiền giảm tối thiểu. Khi có cả tiền giảm tối thiểu và tối đa, kiểm tối thiểu ≤ tối đa.
- Đối chiếu thời hạn, SKU, shop, nhóm khách, quota, ngân sách, kết hợp ưu đãi và nguồn tài trợ. Kiểm hết kho, giá thay đổi và điều kiện giao hàng tại thời điểm đặt.
- Kiểm Backend tự xác định giá và tổng tiền từ dữ liệu có thẩm quyền. Đơn mới dùng VND nguyên theo chính sách hiện có. Bảo toàn snapshot và dữ liệu tài chính lịch sử.

### Tài chính và giao dịch (TPS)

- Đối chiếu tổng tiền, hoa hồng, giá vốn, voucher, loyalty, refund và quyết toán với dữ liệu gốc. Kiểm tổng hoàn ≤ thực trả và số dư, ledger cùng trạng thái đơn sau thao tác.
- Kiểm giao dịch nguyên tử, xử lý đồng thời, idempotency, thử lại webhook trên sandbox và rollback. Xác nhận thanh toán, hoàn tiền, rút tiền và tích điểm chỉ ghi nhận một lần theo quy tắc nghiệp vụ.
- Kiểm mô hình một Admin, step-up authentication và audit. Chỉ dùng phương thức thanh toán và dữ liệu thử.

### UI/UX

- Mở giao diện thực tế và thao tác trên form, nút, bảng, popup và thông báo liên quan. Kiểm desktop và mobile, tràn chữ, nút bị khuất, nội dung bị che và dữ liệu cập nhật sau thao tác.
- Kiểm loading, empty, error, success và retry khi phù hợp. Hiển thị thông báo dễ hiểu, tiếng Việt có dấu, VND và thời gian Việt Nam nhất quán. Giữ raw JSON, lỗi nội bộ và dữ liệu nhạy cảm ngoài giao diện.

### Phân quyền và bảo mật

- Review phòng thủ cho RBAC, IDOR, cách ly giữa shop, XSS, SQL injection, session, CSRF, rate limit và CSV injection theo bề mặt thay đổi. Đối chiếu các kiểm soát phía server với nguồn danh tính và dữ liệu có thẩm quyền.
- Dùng tài khoản và đối tượng thử theo vai trò/chủ sở hữu để kiểm API trả đúng quyền và giữ nguyên trạng thái khi từ chối. Kiểm quyền ở API kể cả khi giao diện ẩn thao tác. Loại secret, token và dữ liệu cá nhân không cần thiết khỏi log và bằng chứng.

### MIS, CRM, DSS và AI

- Chỉ tính doanh thu từ giao dịch đủ điều kiện. Tách GMV, doanh thu, dòng tiền, lợi nhuận và công nợ. Đối chiếu dashboard, CSV và drill-down theo cùng kỳ, bộ lọc và nguồn dữ liệu.
- Đối chiếu dữ liệu và đề xuất AI với nguồn đã xác minh. Hiển thị “chưa xác định” khi thiếu dữ liệu. Giữ nghiệp vụ nhạy cảm dưới kiểm soát của người có quyền.

## Definition of Done

- Mọi lỗi nghiệp vụ hoặc validation đã xác nhận trong phạm vi đều đã sửa, có kiểm tra hồi quy phù hợp và chạy lại đạt. Xử lý cả lỗi nhỏ đã xác nhận.
- Ca biên và quyền truy cập liên quan đã được kiểm. Thay đổi UI đã được nghiệm thu trên giao diện thật. Các kiểm tra hồi quy liên quan đều đạt.
- Có bằng chứng thực tế cho từng kiểm tra bắt buộc. Hạng mục bắt buộc còn thiếu hoặc thất bại giữ thay đổi ở trạng thái chưa hoàn thành. Ghi nguyên nhân, kết quả thực tế và bước còn thiếu.
- Với migration LIVE, giữ Academic và LIVE nguyên trạng trong lượt phát triển. Áp dụng release gate trong runbook với bằng chứng backup, restore đã diễn tập trên đích cô lập, đối soát, phương án rollback và phê duyệt vận hành trước migration.

## Cổng CI Frontend

Workflow [Frontend quality](../.github/workflows/frontend-quality.yml) chạy trên pull request bằng Node.js 24 với `npm ci`, `node --test test/*.test.js` và `npm run build` từ `frontend`. Trạng thái tự động này cung cấp bằng chứng test và build. Dùng các mục ở trên để nghiệm thu trình duyệt, API, Backend, quyền truy cập và release theo phạm vi.

## Kiểm tra Codex nạp hướng dẫn

Trong worktree cần làm việc, mở phiên Codex mới. Với CLI có hỗ trợ `codex debug prompt-input`, kiểm trực tiếp ngữ cảnh được dựng từ Git root và thư mục con, chỉ in kết quả so khớp để tránh lộ cấu hình.

```powershell
$promptInput = codex debug prompt-input 'Kiểm tra hướng dẫn dự án AI Flower' | Out-String
if ($LASTEXITCODE -ne 0 -or -not $promptInput.Contains('Quy trình phát triển và phản biện AI Flower')) {
    throw 'Không tìm thấy hướng dẫn AI Flower trong ngữ cảnh Codex.'
}
```

Nếu thiếu hướng dẫn, xác nhận Git root/worktree, kiểm `AGENTS.override.md` và cấu hình tải hướng dẫn của phiên đó. Tài liệu checklist và sổ bằng chứng được mở theo liên kết trong hướng dẫn gốc.
