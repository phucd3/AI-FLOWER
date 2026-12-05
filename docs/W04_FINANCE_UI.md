# W04 · Ví và hoàn tiền trên TEST cô lập

## Phạm vi và trạng thái

- Nhánh `codex/w04-finance-ui-test`, source `a641b073061226804004c5200c166ec9fb4b19c5`. Checkpoint W03 `567b78d8f789144310961b7f3615461fe2984913` vẫn là HEAD nhánh W03.
- PASS cho các nhóm dưới đây. W04 toàn phạm vi **BLOCKED** vì các nguồn hoàn và ca tích hợp còn thiếu. Có thể chuẩn bị W05 trên TEST theo các hợp đồng đã qua kiểm thử. Cổng nghiệm thu W05 toàn phạm vi và phát hành tiền thật vẫn đóng.
- PostgreSQL 16 disposable, provenance TEST, provider mock, dữ liệu tổng hợp. Không kết nối hệ thống LIVE, Academic, ngân hàng hoặc payOS thật. 28 SQL trong manifest Commercial và các SQL W02/W03 giữ nguyên. Các mốc LIVE, bao gồm #6 APPLIED 292.000đ và refund PENDING, lấy từ hồ sơ trước đó.

## Màn hình và mã nguồn

- Customer `/wallet` và `/orders/:id`. Hạn mức và số dư từ API, nạp lần đầu, lịch sử và trạng thái đích hoàn. Thành phần hiện có tiếp tục thực hiện checkout WALLET và nạp mock. Khoản nạp đang chờ được hiển thị riêng. Checkout ví đồng bộ nên số dư tạm giữ cho chi tiêu W04 bằng 0. Trên đơn, hiển thị tiền hàng, phí giao, tiền hoàn đã ghi nhận và điều chỉnh tài trợ voucher/điểm nếu có. Chấp thuận theo từng hồ sơ PAYOS/COD đủ điều kiện. [Wallet](../frontend/src/pages/Wallet.jsx) · [OrderDetail](../frontend/src/pages/OrderDetail.jsx)
- Seller `/seller?tab=finance`. Vốn có chứng từ, doanh thu đủ điều kiện rút, chờ quyết toán, đang giữ, công nợ và dự phòng khuyến mãi. Lịch sử hoàn vốn và chi vốn tách khỏi yêu cầu rút doanh thu. Các hồ sơ quản lý vốn dùng review W03. [Seller Finance](../frontend/src/pages/SellerFinance.jsx)
- Driver `/driver`, tab Thu nhập. Thu nhập, COD đã xác minh thu, COD chờ bàn giao, khoản ứng và hoàn ứng ghi sổ riêng. Số đủ điều kiện rút tiếp tục lấy từ sổ thu nhập. [Driver Wallet](../frontend/src/pages/SellerFinance.jsx)
- Admin `/admin?tab=sellerFinance`. Nghĩa vụ, độ lệch và nơi giữ tiền, REVIEW, hồ sơ hoàn ba vai trò, vốn Seller, chính sách và audit. Khi hết phiên, dữ liệu theo tài khoản trước bị loại khỏi màn hình. Thao tác xem xét có dữ liệu lỗi hoặc đang cập nhật bị khóa. [FinanceW04](../frontend/src/components/FinanceW04.jsx) · [Kiểu hiển thị](../frontend/src/components/financeW04.css) · [Kết nối API và phiên](../frontend/src/services/api.js) · [Nhãn và kiểm tra tiền](../frontend/src/services/financeW04.js)

## Hợp đồng API

- `GET /api/v1/finance/w04/capabilities` trả quyền Admin tài chính và trạng thái ghi riêng cho hoàn tiền, đối soát và vốn. `GET /api/v1/finance/w04/wallet` trả `role`, `wallet_active`, `balances`, `limits`, `refunds.items`, `refunds.next_offset` và danh sách hồ sơ vốn nếu là Seller. Backend lấy chủ từ phiên. Giá trị chưa xác định là null, không quy đổi thành 0.
- `GET /api/v1/orders/{id}/refund-cases` giữ hợp đồng W03. W04 bổ sung `consent_available`, `goods_vnd`, `freight_vnd`, `received_vnd`, `platform_voucher_adjustment_vnd` và `loyalty_adjustment_vnd`. `POST .../{case_id}/wallet-consent` dùng `Idempotency-Key`. Đồng ý nhận ví vẫn giữ trạng thái chờ duyệt.
- `GET /api/v1/admin/finance/w04/{overview,reviews,refunds,capital,policies}`. Financial Admin mới được truy cập. Danh sách có limit/offset và thông tin phân trang. `POST .../refunds` nhận `source_kind`, `source_id`, `amount_vnd` nguyên, mã lý do/chứng từ và khóa idempotency. `POST .../refunds/{id}/decision` yêu cầu Admin khác và khớp số tiền đã kiểm. Hồ sơ REVIEW, vốn và quyết định hoàn đơn dùng các route W03 hiện có.
- API yêu cầu `FINANCE_UI_W04_TEST_ENABLED=true` cùng W03 và provenance TEST. Bundle Commercial TEST cần `VITE_FINANCE_W04_TEST=true` và `VITE_COMMERCIAL_LIVE=true`. Phiên TEST dùng hợp đồng bearer của Backend TEST và lưu riêng theo tab. Bundle thông thường tiếp tục dùng hợp đồng cookie. Demo middleware chặn ghi ở API.
- Các API admin dùng mã tham chiếu chứng từ. Tên ngân hàng, số tài khoản, khóa và thông tin người chuyển khoản ở ngoài projection W04. [API W04](../backend/app/api/financial_w04.py) · [API W03](../backend/app/api/financial_w03.py)

## Sổ tài chính và migration

- Customer dùng hồ sơ hoàn đơn W03. Một trần thực trả chung cho các kênh và các kiện. Khi hủy trả trước trong W04, kiểm điều kiện theo từng kiện và phân bổ tiền hàng/cước của kiện trong trần toàn đơn. WALLET ghi về đúng chủ ví. PAYOS/COD yêu cầu bằng chứng nguồn, consent, khả năng bảo đảm tiền và policy trước khi ghi có ví.
- Seller hoàn sai phí hoặc công nợ từ nguồn đã trừ vốn W03 có liên kết sổ. Hoàn dự phòng chỉ với voucher đóng, chưa có phân bổ/sử dụng. Hoàn về nhóm vốn và không tăng doanh thu được rút. Voucher đã hoàn phần vốn giữ bị chặn tái kích hoạt. Hồ sơ trả vốn về nguồn qua W03 theo luồng riêng.
- Driver hoàn ứng COD phải có chứng từ ứng, nhận tiền của Seller, hàng trả và phê duyệt. Ghi vào nhóm hoàn ứng riêng, khớp công nợ và một cặp ghi sổ. Khi hoàn một phần vào ví, kênh ngoài chỉ còn đúng phần dư. Quyết định ví và báo chi ngoài cùng khóa Order/Job. Nhóm hoàn ứng không có quyền rút cùng thu nhập.
- Sổ W03 thêm các cặp bút toán hoàn vốn, hoàn ứng và phần COD đã hoàn ngoài. Chỉ ghi cặp đúng số tiền, nguồn và người nhận. Ghi có vào vốn/hoàn ứng thay thế nghĩa vụ đã biết khi đủ điều kiện. Số đang chờ hoàn và đã ghi có được phân tách. Trạng thái PENDING giữ lại khi ví, policy hoặc tiền bảo đảm chưa đạt. Hai Admin và mã chứng từ lưu cùng quyết định. [Sổ W03 mở rộng](../backend/app/services/financial_ledger_w03.py) · [Kiểm nguồn và ghi hoàn](../backend/app/services/wallet_refund_w04.py)
- Hai SQL W04 chỉ dành cho PostgreSQL TEST trên W03. Kiểm up/down/up, ACL cột và từ chối down sau khi có hồ sơ hoặc bút toán. Khôi phục lỗi bằng giao dịch hoặc sửa tiến trong TEST. [Up](../backend/migrations/20261205_finance_ui_w04_test.up.sql) · [Down](../backend/migrations/20261205_finance_ui_w04_test.down.sql)

## Kiểm thử thực tế

- **PASS** PostgreSQL W02 10 nhóm, W03 14 nhóm hồi quy và W04 8 nhóm. Các nhóm W04 gồm migration/ACL, Seller hoàn từng phần và replay, dự phòng, hai kênh COD tranh chấp, hủy nhiều kiện, hoàn hai bên trên cùng kiện, đối soát/consent/Demo/rollback và xác thực thực tế năm tài khoản fixture. Kiểm hoàn WALLET/PAYOS/COD, COD chưa thu, ví khóa, provenance, callback lỗi/trễ, hạn mức thay đổi, đơn hàng/tồn kho/ledger rollback, và cổng tính chung nghĩa vụ. [Harness PowerShell](../backend/tests/integration/run_wallet_policy_w02.ps1) · [Ca W04](../backend/tests/integration/finance_ui_w04_rehearsal.py)
- **PASS** 319 pytest trong hai lượt Docker cô lập. 281 test provider mock, voucher/loyalty và Demo. 38 test payOS, gồm PostgreSQL. Hồi quy Demo giữ fingerprint khi đăng nhập bốn vai trò và chặn ghi trực tiếp. Không còn skip trong hai lượt cuối. Build Commercial TEST, build Academic và xác minh UI W04 vắng trong bundle Academic đều đạt.
- **PASS** 94 frontend test. Playwright W02 nạp theo hạn mức ở 1440/360. Playwright W04 chạy tám tổ hợp vai trò/viewport với API fixture trên loopback. Kiểm đăng nhập, nạp đầu tiên, tải lại sau 503, consent gửi lặp, hai Admin đối soát, chặn thao tác Demo và không tràn ngang. Lượt API PostgreSQL chạy độc lập với Playwright. [Playwright W04](../frontend/e2e/finance-w04.mjs) · [Frontend unit](../frontend/test/financeW04.test.js)
- Windows host từng chặn extension SQLAlchemy. Chạy lại bằng image Linux TEST có sẵn trong Docker, không thay chính sách máy. Không chạy CI từ xa hoặc push. [Audit BL-096 đến BL-098](../BUSINESS_LOGIC_AUDIT.md)

## Ảnh Playwright

Ảnh dữ liệu fixture TEST, viewport 1440×900 và 360×900. Lưu ngoài Git tại `C:/AI-FLOWER.tmp/w04-finance-ui-evidence`.

- Customer [1440](../../w04-finance-ui-evidence/customer-1440.png) · [360](../../w04-finance-ui-evidence/customer-360.png)
- Seller [1440](../../w04-finance-ui-evidence/seller-1440.png) · [360](../../w04-finance-ui-evidence/seller-360.png)
- Driver [1440](../../w04-finance-ui-evidence/driver-1440.png) · [360](../../w04-finance-ui-evidence/driver-360.png)
- Financial Admin [1440](../../w04-finance-ui-evidence/admin-1440.png) · [360](../../w04-finance-ui-evidence/admin-360.png)

## Điều kiện để qua W05

- Xác minh quy tắc chủ khoản thanh toán thừa PAYOS/COD. W04 giữ khoản thu thêm trong REVIEW hoặc quy trình trả nguồn hiện hành. Cần bằng chứng người có quyền nhận khoản thừa trước khi có thể chuyển vào ví đơn hàng.
- Còn thiếu provenance cho phí/khấu trừ Driver và phần dự phòng đã sử dụng một phần. Chỉ hỗ trợ các khoản ứng COD đã chứng minh và dự phòng chưa phân bổ. Cần chính sách sử dụng hoặc trả riêng khoản hoàn ứng trong ví Driver nếu muốn xử lý tiếp. Không suy diễn từ khoản đã thu hoặc cộng vào thu nhập.
- Chạy E2E browser xuyên qua Backend/PostgreSQL cho từng thao tác tài chính, kể cả hoàn nhiều bên, voucher và loyalty trên cùng đơn, hủy đi kèm reservation có hàng, và vòng đời đầy đủ đến sử dụng lại tiền hoàn. Lượt hiện tại kiểm browser bằng fixture và PostgreSQL API tách riêng. Tự review diff và bằng chứng TEST, chưa có reviewer độc lập.
- **LEGAL/PAYMENT-PROVIDER BLOCKED** tiếp tục áp dụng. Cần phê duyệt mô hình pháp lý/provider, cổng security/CI đúng SHA, checkpoint/restore và quyền vận hành trước các bước LIVE.
