# W08 — Urgent completion evidence

Ngày 06/12/2026. Nhánh `codex/w08-urgent-final-test`, checkpoint `codex/w08-pre-urgent-4a1e08d` tại `4a1e08dea43d536b7c9a6e52b2b9f7695feed28a`. W07 đã đóng; không chạy lại CI W07 và không thay đổi Railway/LIVE. Báo cáo này là backlog và bằng chứng chung, không thay thế chứng nhận artifact.

## Các lỗi đã sửa

- W0846-02: profile dùng menu/menuitem nhưng thiếu hợp đồng ARIA menu. Chuyển sang disclosure với group, phím Tab/Escape và focus trả về nút mở. Ca browser trước sửa FAIL; sau sửa PASS. Thử nghiệm trung gian dùng nav gây CSS layout sai đã bị account regression phát hiện và sửa bằng group.
- W0846-03/04: badge đơn hàng loại thông báo tin nhắn/sự cố; Việt hóa drawer và trạng thái EXPIRED/RETURN_PENDING/RETURNED. Unit trước sửa FAIL và sau sửa PASS.
- W0846-06: đưa checklist được AGENTS tham chiếu vào Git, không chỉ giữ bản cục bộ.
- W0846-07: real API404 đơn không tồn tại vẫn giữ retry, bổ sung heading và đường về lịch sử đơn; browser xác nhận trạng thái thực tế.
- BL-120/121/122: sửa các lỗi tương phản đã đo, vùng bảng CRM cuộn bằng bàn phím và mã phương tiện Driver chưa dịch; giữ mô tả phương tiện tùy chỉnh.
- Harness: volume seed media chưa gắn đúng mount; thiếu Cart của Customer seed; mock provider chỉ nhận AFV/AFS; fixture TLS thiếu listener liveness; console Windows không in được ký tự Unicode. Đã sửa đúng fixture và giữ nguyên guard TEST. Các lỗi harness không được coi là lỗi tài chính LIVE.

## Bằng chứng thực tế

Evidence cục bộ: `C:/AI-FLOWER.tmp/w08-urgent-final-evidence/`. Không commit manifest chứa credential tổng hợp, archive, database, screenshot hoặc log thô.

- `frontend-unit-final.log`: 99 PASS; `npm-audit-rc.json`: không có finding npm tại thời điểm chạy.
- `backend-unit-rc-complete.log`: 1259 PASS, 17 PostgreSQL-only skip trên SQLite và 12 subtests PASS sau thay đổi cuối. Lượt chọn file bằng chuỗi loại `integration` trước đó thiếu hai module có chữ integration trong tên, chỉ đạt 1109; không dùng nó thay full suite.
- `payos-postgres.log`: 38 PASS; `dispatch-demo-postgres.log`: 25 PASS. 17 ca skip trên SQLite đã được thực thi trên PostgreSQL disposable; không sửa marker hoặc assertion.
- `crm-ai-postgres.log`: 2 PASS; `seller-finance-postgres.log`: 3 PASS.
- `commercial-fullstack-final.log`: actual Browser → FastAPI → PostgreSQL PASS: đăng ký/auth/RBAC, catalog/giỏ, COD, Seller chuẩn bị, Driver/GPS/OTP/ảnh TEST, sự cố, hủy/hoàn, voucher/loyalty, MIS/CSV, kho, callback đến muộn, race và tài chính Seller/Driver mất response. AI text/image fault cases mock response để kiểm UI, không phải chứng nhận provider AI thật.
- `wallet-finance-fullstack.log`: restore mã hóa sang PostgreSQL độc lập + full-stack bốn vai trò/two Financial Admin PASS. Source gắn read-only trên runtime mới; chưa phải chứng nhận app đóng gói trong image.
- `review-controls-postgres.log`: BL-101/102 PASS, expiry/version/reapproval, khóa mặc định đóng, transaction rollback, callback/receipt vẫn được ghi nhận đúng nghĩa vụ, runtime ACL/history guard.
- `order-payment-acceptance.json`: hai Customer cùng 189.000đ, hai AFD/two APPLIED receipts, đúng hai chủ đơn, signature sai bị từ chối, callback đảo thứ tự/đồng thời/replay không ghi trùng. Ban đầu harness kiểm nhầm `variant.stock_quantity` thay vì batch available đã FAIL sau commit; chạy tiếp chỉ replay dữ liệu đã commit, không tạo lại đơn/chuyển tiền hoặc giả baseline.
- `screen-audit-final.json`: 46 route/tab states với viewport 320/360/390/768/1024/1440, actual API + axe + geometry + JavaScript + HTTP status: axe0, overflow0, pageerror0, không HTTP lỗi ngoài các401 guest/404 âm tính dự kiến. Không thay full dynamic-state/manual accessibility/device acceptance bằng số điểm axe.
- `screen-evidence-spa/`: ảnh fixture tổng hợp. Báo cáo trước sửa lưu riêng `screen-audit-before-contrast.json` và `screen-audit-spa.json`.

## Phạm vi release

- Không thay đổi application Backend tài chính hoặc SQL/migration manifests trong delta này. Runtime kế thừa UID/GID10001, liveness và UTC compatibility đã được W07 sửa; W08 image mới vẫn phải được chứng nhận riêng.
- Sáu cặp SQL W02–W05/W08.4 được đưa đúng allowlist image để TEST rehearsal; không tự chạy lúc startup hoặc trên LIVE.
- Commercial P2 và Wallet TEST là hai cấu hình riêng. LIVE chỉ giữ P2 14/14 + Demo Read-Only; không mở Public Wallet hoặc cờ TEST trên LIVE.
- Các file CRLF lịch sử giữ nguyên line ending để tránh diff hàng nghìn dòng. Git whitespace attributes nhận diện CRLF, vẫn kiểm trailing spaces/tabs; Linux executable healthcheck cố định LF.

## Cổng còn mở

- Artifact certification **PENDING**: clean Commercial/Academic image build, SBOM/full-image vuln/secret/config/Go scan, exact packaged runtime contracts và registry digest certification cho SHA mới. Không dùng image W07 hoặc host-bound source evidence để thay.
- Hosted W08 CI **NOT RUN**; không gọi kết quả LOCAL là GitHub CI PASS.
- Vite MapLibre/worker bundle-size warning **OPEN**; không tăng ngưỡng để giấu warning. Full touch/keyboard/zoom/error/permission states ngoài các ca đã lưu chưa được coi là đã kiểm toàn bộ.
- Thiết bị Android/iOS thật và BFCache `pageshow.persisted=true` **NOT VERIFIED**; không nới no-store trên trang tài chính để tạo PASS.
- Hạn chế Python dependency hash graph/APK floors/legacy CA installer giữ trạng thái OPEN, cần xác minh bằng scanner hiện tại; không thêm ignore.
- Dữ liệu #4–#6 và nghĩa vụ ngân hàng/provider: dùng hồ sơ trước, vẫn REVIEW_REQUIRED khi chưa có chứng từ ngoài; không truy cập LIVE trong lượt này.
- Tiền thật: **LEGAL/PAYMENT-PROVIDER BLOCKED**. COD/payOS có cổng merchant/Owner và nghĩa vụ riêng; Public Wallet không tự cho phép hoặc tự cản một nghiệp vụ đã đủ điều kiện.

## Final Critical Review

Reviewer riêng `/root/final_critical_review` rà hẹp delta provider/runtime TEST: xác nhận operator chỉ được cài trong fixture Commercial TEST, không có trong router hoặc image app thường; sáu cặp SQL đúng allowlist; immutable runtime validation giữ nguyên target guards. Import uuid4 mất trong bản trung gian đã được khôi phục và full Commercial harness đạt. Reviewer chưa chứng nhận packaged image, toàn bộ UI hay LIVE. Release vẫn chưa được coi là hoàn tất khi artifact gates còn mở.

Hướng dẫn Owner: [W08_OWNER_TEST_GUIDE.md](W08_OWNER_TEST_GUIDE.md).
