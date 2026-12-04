# W03 · Backend, ledger và đối soát tài chính

## Baseline và quyết định

- Checkpoint W02 122261ebd7ab58fa74eb27b8ea41643fe4253512, nhánh codex/w02-payment-policy-test sạch sau khi ghi checkpoint. W03 tách sang codex/w03-backend-ledger-test.
- Commit triển khai đã kiểm thử 8e962a278e4141744e3d28f18bc00104d5dda41a. Git status sạch tại commit triển khai. Báo cáo này được lưu trong commit tài liệu tiếp theo.
- PASS các luồng W03 liệt kê dưới đây trên PostgreSQL 16 disposable. Chạy app TEST, provenance TEST, DB flower_w02_policy trong Docker network none, API trong tiến trình, mock payOS. Không truy cập Railway LIVE, Academic, ngân hàng hoặc provider.
- GO W04 trên TEST để tích hợp UI và hoàn thiện phạm vi còn thiếu. Commercial Finance vẫn LEGAL/PAYMENT-PROVIDER BLOCKED. Baseline LIVE Demo Read-Only, checkpoint LIVE, journal 14/14, media 47/47 và #4–#6 giữ nguyên. #6 APPLIED 292.000đ và refund PENDING thuộc bằng chứng đối chiếu LIVE trước đó, không đưa vào migration hoặc ca ghi W03.

## Luồng Customer và hoàn đơn

- Checkout Wallet dùng khóa tài khoản/ví, trừ số dư, đặt tồn kho, ghi đơn, Payment và bút toán trong cùng transaction. Retry cùng khóa không trừ lần hai. Khoản nạp và refund PENDING tách khỏi số dư khả dụng. Checkout đồng bộ không có hold chi kéo dài qua transaction. Luồng hold chi bất đồng bộ nếu được yêu cầu cần state machine và nghiệm thu riêng.
- Ưu tiên hoàn đơn WALLET về đúng ví sở hữu đơn. PAYOS và COD đã thu có thể hoàn về ví nếu Customer đồng ý cho đúng hồ sơ, kênh đã bật dưới cờ TEST, quy tắc REFUND của W02 còn hiệu lực và ví, tài khoản, nguồn bảo đảm đạt. PAYOS cần receipt APPLIED khớp mã và số tiền. COD cần thu đã duyệt và custody PLATFORM đã có đối soát.
- Hoàn về nguồn giữ được với bằng chứng độc lập. Bank reference nguyên thủy của khoản thu không dùng lại làm mã chi. Consent có idempotency và bị khóa khi chọn rồi hoặc hồ sơ đã duyệt chuyển khoản. Không có lệnh tự chuyển tiền cho bất kỳ phương thức hoàn nào.
- Trần hoàn lấy từ số tiền thực trả và phân bổ tiền hàng/cước của từng kiện. Khóa đơn khi cộng số đã hoàn và đang giữ qua mọi kênh. Hoàn PAYOS/COD vào ví chỉ tính trong wallet ledger, không cộng lần hai vào tổng hoàn ngoài. Bút toán REFUND gắn order_id, parcel_id, payment_id, refund_case_id và wallet_ledger_id. Ví locked, thiếu chứng từ hoặc policy từ chối để hồ sơ ở PENDING. Sau khi hoàn đúng, số ghi có trở thành khả dụng cho mua hàng kế tiếp.
- Đường tự hoàn Wallet cũ bị chặn trong W03 TEST để tránh ghi khoản thiếu liên kết. API hồ sơ hỗ trợ hủy trả trước một kiện theo guard hiện có và hỗ trợ hoàn từng kiện với đơn đã giao. Tự xếp hồ sơ từ nút hủy cũ, hủy trước giao nhiều kiện và browser theo trọn vòng đời hoàn còn chờ W04/W05. Chứng từ và trạng thái trả hàng ở luồng cũ được giữ.
- Voucher và loyalty dùng snapshot phân bổ sẵn; các ca W03 kiểm trần tiền hàng sau giảm và cước. Chưa chạy full RC cho đảo điểm/đảo ngân sách, voucher trợ giá, điểm đã dùng và hoàn một phần lặp kết hợp nhiều shop.

## REVIEW, Seller và Driver

- REVIEW nạp và REVIEW khoản thu đơn nằm riêng với hồ sơ hoàn đơn. Callback đến trước khi bind link được giữ trong inbox theo reference, link, order code, số tiền và dấu thời gian sau khi xác minh chữ ký. Trả 503 để retry. Một receipt hợp lệ thay thế một nghĩa vụ inbox, số dư chỉ đổi khi đủ điều kiện.
- Financial Admin lập hồ sơ REVIEW và Financial Admin khác quyết định sau khi khóa receipt/tài khoản. Version gốc và version hiện hành đều phải cho phép giải phóng khoản nạp. Có bằng chứng, lý do và audit. RELEASED chuyển từ suspense sang nhóm ví phù hợp. RETURNED ghi nhận đối chiếu chứng từ đã trả về nguồn. REJECTED cho phép lập lại hồ sơ phù hợp, vẫn giữ nghĩa vụ. Khoản thu thêm hoặc muộn của đơn chỉ có thể xác nhận trả về nguồn qua API REVIEW, không làm đơn cũ sống lại. Raw receipt được giữ nguyên. Không tự trả tiền, gọi payout, hoặc gửi webhook thật.
- Seller chỉ có thể trừ vốn nạp đủ provenance cho phí sàn đã ghi công nợ, nghĩa vụ hoàn đã ghi, thu hồi COD đã có khoản chi hộ, và khoản giữ cho chương trình khuyến mãi đã duyệt. Hoàn vốn gắn intent nạp gốc, có hạn mức khoản gốc và vốn còn lại, yêu cầu proof khác người lập. Khoản không đủ provenance vào nhóm chưa phân loại. Vốn nạp không sang doanh thu khả dụng. Khoản giữ khuyến mãi đã có ledger riêng, chưa tiêu tự động từ checkout voucher.
- Driver chỉ ghi credit cho thu nhập giao trả trước phù hợp bằng chứng. Báo thu COD, tiền ứng và thu hồi nằm ở nhóm chứng từ/công nợ riêng. Ca thất bại không tạo credit; giao lại thành công thử được một credit dù gọi lặp. Kịch bản browser đầy đủ cho giao lại, đối soát tiền mặt và nhập chứng từ thực tế chưa chạy.

## API cho W04

Tất cả API mới dưới /api/v1, chỉ có khi cờ W03 TEST bật. Từ chối ngoài môi trường cô lập. Admin tra cứu và thao tác cần Financial Admin trong danh sách được cấp. Customer chỉ đọc và chọn đích hoàn trên đơn của mình.

- GET /admin/finance/w03/reconciliation trả số nghĩa vụ từng nhóm, custody theo BANK/PROVIDER/TRANSIT/DRIVER_CASH, gap, vấn đề, tổng ghi Nợ/Có. Tiền Decimal trả dạng chuỗi.
- GET /admin/finance/w03/callback-inbox trả callback chưa khớp receipt. GET /admin/finance/w03/funding-reviews trả hàng đợi REVIEW, gồm funding_id hoặc order_id, trạng thái và reason; phân trang limit/offset.
- POST /admin/finance/w03/funding-reviews với Idempotency-Key UUID và transaction_id, action, reason, evidence. POST /admin/finance/w03/funding-reviews/{case_id}/decision nhận APPROVE/REJECT, số tiền đã xác minh, reason, evidence và movement_ref khi ghi nhận đã trả nguồn.
- POST /admin/finance/w03/seller-capital-cases nhận seller_id, purpose, target, amount_vnd, reason, evidence và Idempotency-Key UUID. Endpoint decision tương ứng theo case_id. target là parcel_id cho COMMISSION/REFUND_DEBT, job_id cho COD_RECOVERY, voucher_id cho PROMOTION_RESERVE và funding UUID cho CAPITAL_RETURN.
- POST /admin/finance/w03/parcels/{parcel_id}/refund-cases mở FinancialCase, giữ contract RefundCaseIn. Trường cancel_unfulfilled dùng cho đủ điều kiện hủy một kiện chưa giao. POST /admin/finance/w03/order-refunds/{case_id}/decision dùng CaseDecisionIn hiện có.
- POST /orders/{order_id}/refund-cases/{case_id}/wallet-consent nhận Idempotency-Key UUID, ghi nguồn consent. GET /orders/{order_id}/refund-cases trả số tiền dạng chuỗi, phương thức trả gốc, đích hoàn, trạng thái, thời điểm, parcel_id và liên kết ledger nếu APPLIED. W04 dùng dữ liệu này cho thông báo, trạng thái và lịch sử. 403 thiếu quyền, 404 ngoài phạm vi Customer, 409 nguồn/đích/giới hạn hoặc state xung đột, 503 nếu chưa có môi trường/capability.

## Ledger, đối soát và cổng mất cân đối

Sổ vận hành vẫn là wallet_transactions, dữ liệu thanh toán/kiện, sổ Seller và Driver, raw receipt và FinancialCase. W03 dùng sidecar append-only, mỗi event gồm đúng một cặp Nợ/Có với cùng số tiền và một tham chiếu nghiệp vụ duy nhất. Không cộng các cặp bên cạnh lần hai vào số dư vận hành. Các link tham chiếu W03 giữ cố định, so amount và trạng thái WalletTransaction. Đây là mô hình cặp bút toán cho các sự kiện W03 đã thử, chưa phải tổng sổ kế toán có số dư đầu kỳ và chuẩn báo cáo bảo chứng chính thức.

Cộng khả dụng Customer, vốn Seller đã xác minh/chưa phân loại, doanh thu Seller khả dụng/giữ, thu nhập Driver khả dụng/giữ, clearing đơn chưa phân bổ, nghĩa vụ hoàn đang chờ và REVIEW chưa giải quyết. Phần hoàn PENDING đã phân từ clearing không cộng trùng. Raw REVIEW đã chốt RELEASED/RETURNED không còn là nghĩa vụ REVIEW. Tiền đang chuyển và tiền Driver giữ được trình bày riêng, không dùng làm bảo đảm tiền ví. Chứng cứ custody là snapshot có hai Admin, hạn thời gian và mã tham chiếu. Thiếu snapshot, hụt custody, khoản callback chưa gắn và lệch ledger chặn mở giao dịch mới. Receipt vẫn ghi nhận độc lập.

Kết quả cuối fixture W03. Số nghĩa vụ ròng 5.410.000đ, gồm 1.400.000đ REVIEW có chủ đích còn mở. Bank 18.440.000đ, chênh so với nghĩa vụ đã biết 13.030.000đ. Tổng Nợ và Có đều 11.632.000đ. Báo cáo fixture không phát hiện lỗi kiểm tra nội bộ tại mốc cuối. Đây là dữ liệu tổng hợp TEST, không chứng minh tiền thật hoặc đảm bảo completeness của Commercial.

## Migration, rollback và kiểm thử

- 20261205_financial_ledger_w03_test.up.sql SHA-256 307a242e52470e9d789f7495bb22340b9e9d5e0466dd4f63cb42a085fdc55a7b.
- 20261205_financial_ledger_w03_test.down.sql SHA-256 ff7f4b3d0223201067cfc936b06da3fd83b805b8ad14f56cb1fedfc6b7241cf8.
- Hai SQL chỉ chấp nhận DB disposable có W02 và provenance TEST. Giữ nguyên 28 SQL/manifest Commercial và lịch sử W02. PASS up/down/up trước dữ liệu và từ chối down sau khi có evidence. Đây là rehearsal trên schema ORM và SQL baseline chọn lọc có fixture lịch sử, chưa phải khôi phục checkpoint đầy đủ a523128 → RC.
- W03 PASS 14 nhóm. Migration/ACL, capture khi khóa tạo, REVIEW giữa thiếu bảo chứng và xử lý đồng thời, return khoản sai tiền, khóa ví/hoàn một phần/toàn phần, PAYOS consent và hoàn hai kênh, hai kiện một trần, vốn Seller theo năm mục đích, COD và Driver, crash/rollback checkout, settlement concurrent, trả khoản thu thêm của đơn, timeout/mất kết nối/chữ ký/thứ tự callback, từ chối down có evidence.
- Regression W01 mock adapter 7/7; W02 PostgreSQL 10 nhóm trước/sau; frontend 91/91 unit tests; build Commercial và Playwright Wallet 1440/360px. Lệnh PostgreSQL dùng backend/tests/integration/run_wallet_policy_w02.ps1 với hoặc không có -W03.
- Full Commercial RC CI, browser đủ bốn vai trò, export/import sao kê thật, phục hồi PostgreSQL + media từ checkpoint, và xác minh từng rule ưu đãi trên đầy đủ schema chưa thực hiện. Projection W03 là cơ sở thử nghiệm, còn cần review tính đầy đủ của nguồn nghĩa vụ và đồng bộ tất cả writer trên RC lịch sử.

## Tệp thay đổi và cổng tiếp theo

- API và wiring: backend/app/api/financial_w03.py, payos_routes.py, routes.py, seller_finance.py, backend/app/main.py, config.py, commercial_runtime.py.
- Service: financial_ledger_w03.py, funding_resolution_w03.py, order_refund_w03.py, seller_capital_w03.py, financial_reconciliation.py, wallet_service.py, wallet_funding.py, payment_attempts.py, payment_policy.py, seller_finance_service.py, driver_wallet.py, cod_failed_advance.py, cùng hai SQL W03.
- Harness: backend/tests/integration/financial_ledger_w03_rehearsal.py và run_wallet_policy_w02.ps1. Audit BL-094 và BL-095 lưu trong BUSINESS_LOGIC_AUDIT.md.

GO W04 trên TEST cho consent, trạng thái/lịch sử hoàn, UI hàng đợi và dashboard đối soát. W05 cần nghiệm thu thêm voucher/điểm, hủy trả trước nhiều kiện, nguồn chi tiền mặt, snapshot đầy đủ, khóa đồng bộ net và held nếu có bất đồng bộ, full RC/CI và browser bốn vai trò. Bật tiền thật chỉ sau phê duyệt pháp lý, merchant/provider, quy trình chứng từ và checkpoint/restore đã kiểm, kèm phê duyệt Owner riêng. Không chuyển #6 sang ví.
