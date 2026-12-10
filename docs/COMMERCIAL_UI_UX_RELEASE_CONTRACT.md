# Commercial UI/UX release contract

Baseline: `b8c0d7c34b5886e4606d39a1da079cf1d09874bd`. Nhánh chuẩn bị: `codex/commercial-ui-ux-test`.

## Phạm vi

- AI floating và `/ai` dùng chung cấu trúc header, vùng tin nhắn và composer trong grid. Ảnh đính kèm nằm trong composer. Consent tải model, thông tin nguồn/giấy phép, xử lý vector trên thiết bị và account-scoped history được giữ nguyên.
- Composer tự tăng chiều cao, hỗ trợ Shift+Enter/IME, retry, dừng yêu cầu, giữ vị trí đọc khi phản hồi đến và nút xem tin mới. Xóa hội thoại yêu cầu xác nhận. So sánh sản phẩm điền câu hỏi có thể sửa, không tự gửi hoặc đặt hàng.
- Product card sử dụng giá/variant/eligibility từ catalog. Không suy ra quyền thêm giỏ từ số tồn tham khảo. Backend vẫn quyết định giá, tồn kho và khả năng checkout.
- Hai thông báo toàn cục được gỡ khỏi Layout. Thông tin phương thức thanh toán chuyển đến checkout/ví. Thông báo điều khoản chuyển vào NotificationBell, có trạng thái đã xem theo tài khoản/phiên bản/thiết bị; trạng thái này không phải consent pháp lý và không thay thế audit/đồng ý ở Backend.
- Commercial Admin có sidebar nhóm nghiệp vụ, thu gọn, tìm chức năng, breadcrumb và native select trên mobile. Các mục cũ được giữ. Trang hệ thống chỉ tra cứu capability và chính sách phê duyệt; không có API đổi cờ/quyền. Academic giữ nhóm điều hướng, header và footer cũ.
- Hàng đợi sự cố lọc theo nhóm/tình trạng/mã đơn/kiện/shop. Các nhóm là projection UI, không phải state mới trong database. Backend bổ sung ngày yêu cầu đầu tiên, SLA giao, loại yêu cầu, bước tiếp theo và capability đã kiểm chứng theo từng kiện. Giá trị kiện không được gọi là số tiền được hoàn. Người xử lý và chứng từ vẫn lấy từ chi tiết hồ sơ.

## API và bảo toàn

`GET /delivery-incidents` giữ nguyên kiểm quyền ADMIN/SELLER và phạm vi shop, thêm `created_at`, `due_at`, `request_types`, `next_step`, `operations`. Thiếu capability được hiển thị chỉ đọc. `RETURN_PENDING` và `EXECUTED` không được suy thành đã giải quyết. SLA giao không được trình bày như hạn duyệt tài chính.

Không có migration, thay đổi công thức tiền, permission tài chính, checkout flag, provenance hoặc dữ liệu lịch sử. Mô hình Admin và step-up hiện có không đổi. Các action duyệt/từ chối/bổ sung vẫn gọi API hiện hành, chịu guard và audit Backend. Không có chức năng tự động xử lý hồ sơ lịch sử.

## Bằng chứng LOCAL/TEST

- Frontend: 135 test đạt, không skip tại lượt kiểm tra đã lưu; Commercial production bundle build đạt.
- Backend toàn bộ: 1.534 test đạt, 52 skip và 54 subtest đạt; một lỗi harness giới hạn file tạm ở 1 MiB. Chạy lại đúng test upload với giới hạn hữu hạn 16 MiB: 1 đạt. Không sửa assertion hoặc application để vượt lỗi harness. Các skip PostgreSQL không được tính PASS.
- PostgreSQL 16.16 hàng đợi/capability: 14 test đạt, không skip; kiểm quyền chéo Seller, khóa lịch sử và không ghi nghiệp vụ khi GET.
- Workflow: 139 unittest Linux đạt, không skip; actionlint và ShellCheck đạt. Negative tests yêu cầu COD proof cho nhánh UI và từ chối publish nhánh UI.
- Chromium: AI đủ 7 viewport yêu cầu; 14 lượt Admin/Seller (7 viewport mỗi vai trò), mọi workspace còn truy cập được; zero pageerror và zero axe violation trong vùng mới được quét. Đây là UI fixture, không được gọi là E2E tài chính full-stack.
- AI thực thi model ONNX đã pin trên CPU ở 390/820/1440: consent trước tải, popup/full-page continuity, multiline, account isolation và guest gate đạt. API trả catalog của nhóm này được fixture, không chứng minh chất lượng tư vấn hoặc giao dịch thật.
- Desktop zoom kết hợp ảnh và văn bản nhiều dòng thực dùng Chromium tabs API; đối chiếu getZoom, DPR và layout, không dùng CSS zoom/pinch để nhận PASS. Thiết bị Android/iOS thật chưa nghiệm thu.
- Full-stack COD/bốn vai trò và failed-return trên cặp baseline đã chứng nhận được lưu riêng. Candidate mới vẫn phải qua full-stack trên đúng image mới; không tái sử dụng identity baseline để chứng nhận candidate.

## Hosted CI và image gate

Workflow bổ sung đúng nhánh UI vào toàn bộ qualification và PostgreSQL/COD bắt buộc; không thay security threshold, scanner, freshness, concurrency hoặc deploy integration. Publish mặc định false. Job registry và registry scope vẫn từ chối nhánh UI trong lượt chuẩn bị này.

Chạy `node --test test/*.test.js`, `node e2e/commercial-ui-ux.mjs` trên server Commercial TEST và các cổng existing Final RC. File E2E khai báo rõ UI fixtures; full-stack Browser/FastAPI/PostgreSQL tiếp tục là gate độc lập.

Chưa có hosted CI PASS hay registry certification cho candidate UI. Upstream Go DB tại lần kiểm tra ngày 10/12 vẫn quá policy 48 giờ. Không chuyển hạn ngoại lệ của nhánh cũ sang candidate mới, không sửa timestamp, không dispatch mù. Phải build/scan đúng SHA và kiểm chứng immutable digest trước khi xin vận hành cutover.

## payOS: BLOCKED riêng

Worktree payOS đang có thay đổi riêng được bảo toàn, không trộn vào release UI. TEST mock/protocol và PostgreSQL đã chạy; không tạo payment link, đăng ký webhook hoặc giao dịch tiền thật.

Các điều kiện còn thiếu:

1. Hồ sơ merchant/entity, quyền thu cho mô hình marketplace, kênh thu và webhook domain đang hoạt động chưa được chứng minh độc lập. Credential có mặt hoặc giao dịch cũ thành công không đủ xác nhận các điều kiện này.
2. Luồng hủy đơn đã PAID và intake nghĩa vụ hoàn trả còn bị guard cũ chặn; chưa đủ vòng đời prepaid để mở thu mới.
3. Cần evidence intake bền vững/đối soát ngoài hệ thống cho callback đến trước link binding, partial/multiple transfers và retry đã hết hạn. Không ACK thành công giả hoặc làm mất nghĩa vụ tiền đã nhận.
4. Cần hoàn tất timeout/late callback/cancel race/in-flight kill-switch acceptance trên đúng candidate payOS riêng, backup/rollback và phê duyệt vận hành tài chính.

[payOS API](https://payos.vn/docs/api/) mô tả chữ ký request và thao tác confirm-webhook có mutation. [Webhook](https://payos.vn/docs/du-lieu-tra-ve/webhook/) dùng 2XX để ACK. Không gọi confirm-webhook trong nhiệm vụ chỉ kiểm tra; không tin return URL hoặc description như bằng chứng duy nhất về tiền nhận.

COD được giữ độc lập. Public Wallet, payout và hồ sơ chưa xác minh tiếp tục khóa; LEGAL/PAYMENT-PROVIDER BLOCKED giữ hiệu lực.

## Cổng còn mở

- Hosted CI, CVE/freshness và immutable image certification candidate mới.
- Full-stack bốn vai trò, approval/incident state machines và đối chiếu PostgreSQL trên đúng cặp image mới.
- Nghiệm thu operational cutover/rollback riêng; không deploy LIVE từ báo cáo này.
- P2 BL-173 về availability trong cutover còn OPEN. Bundle map lớn, Python hash graph/APK floor/CA installer debt kế thừa chưa được miễn trừ. Raw source Gitleaks có đúng hai vị trí baseline không đổi; không thêm ignore.
- Phạm vi axe là vùng AI và workspace mới, không phải chứng nhận accessibility toàn sản phẩm. Font CDN bị chặn trong sandbox; ảnh dùng fallback font. Android/iOS thật, Cốc Cốc thật và đọc bằng screen reader vẫn chưa được kiểm chứng.

Không có kết luận hệ thống không còn lỗi hoặc được mở payOS/tiền thật từ số lượng test PASS.
