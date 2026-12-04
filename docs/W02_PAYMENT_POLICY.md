# W02 · Payment Policy Engine

## Phạm vi

Nhánh codex/w02-payment-policy-test tách từ da92eaa. Rehearsal dùng PostgreSQL 16 disposable, DB flower_w02_policy, provenance TEST và Docker network none. Provider mock chỉ chạy trong harness. W02 từ chối chế độ khác integration-test, provenance khác TEST và cấu hình payOS thật. P2P và provider payout giữ tắt.

Không kết nối Railway LIVE hoặc Academic. Journal 14/14, media 47/47, #4–#6 và receipt #6 APPLIED 292.000đ, refund PENDING là bằng chứng LIVE đã nghiệm thu trước, ngoài phạm vi ghi của W02.

## Chính sách và phân nguồn tiền

- Rule version có nguồn LEGAL, PROVIDER, ACCOUNT hoặc RISK, nghiệp vụ, vai trò, xác minh, provider, tiền tệ, chủ thể tùy chọn, thời gian hiệu lực và expiry. Trong TEST, LEGAL và PROVIDER chỉ là fixture. Dùng trần chặt nhất và mức sàn cao nhất của các lớp. Thiếu lớp, rule hết hạn hoặc sàn vượt trần thì từ chối. Có trần mỗi giao dịch, ngày/tháng Việt Nam, số dư, khoản chờ và tổng exposure.
- Nạp VND nguyên, giới hạn kỹ thuật 2.147.483.647đ theo PostgreSQL INTEGER. Xóa trần kinh doanh 1.000.000đ tại validation API, service và CHECK mới. Frontend dùng min/max do API trả. Mốc 1.000.000đ trong SQL cũ được giữ để đối chiếu và khôi phục schema chưa có dữ liệu W02.
- Đường công bố hiện dành cho DB quản trị TEST. Bảng rule chỉ SELECT với runtime. Trigger yêu cầu hai Admin ACTIVE khác nhau, khóa sửa/xóa bản đã công bố và giữ maker/checker, tham chiếu phê duyệt, hiệu lực, thời điểm. UI quản trị và vai trò phê duyệt sản xuất chờ W03.
- Customer có số khả dụng và khoản nạp đang chờ riêng. Trừ ví checkout nguyên tử. W02 không có hold chi xuyên transaction. Seller tách nạp mới đã xác minh nguồn, doanh thu chờ, doanh thu khả dụng và tiền giữ cho việc rút. Nạp mới không vào tiền rút; nạp lịch sử thiếu snapshot đưa vào nhóm cần đối soát và chặn rút mới. Đường tiêu vốn Seller chưa cấp khi chưa duyệt mục đích.
- Driver giữ credit thu nhập, khoản giữ và số đã chi. Báo ứng COD chưa hoàn và báo thu chưa duyệt hiển thị riêng, theo job, chỉ là chứng từ. Khoản không xác định trả null. Công nợ thực tế bên ngoài vẫn cần đối chiếu.
- Exposure ở W02 là kiểm soát bảo thủ, gồm số dư Customer, tổng credit Seller/Driver, prepaid, funding mở và tiền REVIEW. Các nhóm có thể giao nhau nên có thể chặn sớm. Trước production cần sổ công nợ ròng, nguồn tiền ngoài sổ, và khóa đồng bộ với settlement/COD/earnings; W02 không kết luận đã xác minh số dư bảo chứng.

## API và nhất quán giao dịch

- GET /wallet/fundings trả available, minimum_vnd, maximum_vnd, pending_vnd và lịch sử. Min/max null nếu thiếu policy. POST giữ UUID idempotency theo chủ ví; khác số tiền trả 409, sai kiểu/giới hạn kỹ thuật trả 422.
- Khóa chủ ví và hàng ví trước khóa exposure. Giữ quota và intent cùng transaction. Khi nhận tiền kiểm chữ ký, orderCode, link, reference và số tiền; đối chiếu version lúc tạo với version hiện hành, xác minh lại vai trò, trạng thái ví, expiry và trần. Mỗi bank reference ràng buộc một receipt. Hết hạn, bị khóa, lệch tiền, vượt policy hoặc chuyển thêm giữ receipt REVIEW và lý do. Khoản REVIEW còn là nghĩa vụ cần xử lý, chưa tăng số dư và không tự hoàn.
- Cờ TEST tách Customer funding, Seller funding, wallet spending, public checkout, reconciliation, refund, withdrawal và provider payout. Cờ payout bật bị từ chối. Khi tắt tạo, vẫn nhận và đối soát nếu cờ đối soát còn bật. Dừng rút mới không cắt đường ghi chứng từ của lệnh chi đang xử lý.
- Wallet spend, refund và withdrawal ghi nhận quota cùng transaction với nghiệp vụ. Khi rollback, quota và ledger cùng rollback. Quota sống theo transaction và có tham chiếu bất biến. Sau cửa sổ mock, việc xác nhận nghiệp vụ tiền thật cần hợp đồng provider về retry và đối soát.

## Migration và bằng chứng

Revision 20261205_wallet_policy_test đứng riêng, giữ nguyên manifest 14 bước và 28 SQL đã áp dụng. Up/down kiểm tên DB và provenance TEST. Down từ chối sau khi có rule công bố, intent có snapshot, hồ sơ REVIEW hoặc quota hoạt động. Hướng khắc phục sau ghi là bản ứng dụng/schema tương thích và đối soát tiến, giữ bằng chứng.

- PASS 10 nhóm PostgreSQL. Dùng backend/tests/integration/run_wallet_policy_w02.ps1. Có up/down/up, giữ dòng lịch sử, ACL runtime, dual control, account override, biên VND, quyền, concurrency nạp và callback, callback trùng/đến muộn, khóa ví, đổi chính sách, hạn mức ngày/tháng, Seller withdrawal, double-spend, refund lặp và rollback. Schema từ ORM và SQL baseline liên quan trên fixture tổng hợp, chưa qua diễn tập full RC.
- PASS 91/91 frontend unit tests, build Vite Commercial và Playwright viewport 1440/360px. Mock API chỉ qua loopback, thực hiện biên 12.000–1.700.000đ, gửi 1.500.000đ và hiển thị chờ xác nhận. Browser chưa chạy E2E đủ bốn vai trò với backend TEST.
- Tệp chính gồm payment_policy.py, wallet_funding.py, wallet_service.py, seller_finance_service.py, financial_reconciliation.py, driver_wallet.py, config.py, routes.py, payos_routes.py, seller_finance.py, Wallet.jsx, SellerFinance.jsx, hai SQL và ba tệp kiểm thử/harness.

## Cổng W03

GO cho công việc TEST tiếp theo. Trước khi nhận ứng viên phát hành cần full RC PostgreSQL trên bản restore fixture, role runtime và E2E bốn vai trò, quy trình quản trị policy, quy tắc tiêu vốn Seller, luồng giải quyết/hoàn về nguồn cho receipt REVIEW, trần công nợ ròng đã đối soát và CI đúng SHA.

Public Finance tiếp tục LEGAL/PAYMENT-PROVIDER BLOCKED. Cần Owner và Legal phê duyệt mô hình giữ tiền, xác minh tài khoản đủ điều kiện, phạm vi merchant và hạn mức bằng văn bản, nơi giữ tiền, đối soát ngân hàng, checkpoint/restore, rollback và phê duyệt ca tiền thật riêng. Demo Read-Only giữ nguyên.
