# W04.1 · Nguồn tiền hoàn và cổng W05

**Quyết định W05 BLOCKED.** Các tuyến nguồn có chứng từ bên dưới đã đạt trên TEST. Cổng Commercial RC toàn phạm vi và **LEGAL/PAYMENT-PROVIDER BLOCKED** vẫn còn hiệu lực.

- Nhánh `codex/w04-finance-ui-test`. SHA code và test `aeb79a51e6f2792cd6e382d03df7ab1b4301d070`. Baseline W04 `a9ebff8`, checkpoint W03 `567b78d`. Commit báo cáo chỉ bổ sung Markdown và quy tắc theo dõi tệp. Dự kiến trạng thái Git bàn giao là worktree sạch.
- Phạm vi thực thi là PostgreSQL 16 disposable và provider mock. Các mốc LIVE Demo Read-Only, journal 14/14, media 47/47 và #4–#6 là bằng chứng đã có. Đợt này chạy trên TEST. Khoản 292.000đ và hồ sơ PENDING #6 thuộc LIVE.

## Phần đã hoàn thành

- **PAYOS trả thừa.** Hồ sơ nối receipt REVIEW với provider transaction ID, attempt, đơn và capture gốc APPLIED độc lập. Admin lập hồ sơ nêu riêng bằng chứng người trả và quyền nhận. Chủ ví xác thực và đồng ý từng hồ sơ. Admin khác kiểm chứng số tiền rồi xác nhận. Ví bị khóa, không có đồng ý, chứng từ chưa đủ và capture chưa khớp đều ngăn ghi có. Kênh trả về nguồn yêu cầu bằng chứng ngân hàng đã chi, không gán chủ đơn làm người nhận. Hồ sơ REVIEW, sự đồng ý và bút toán ghi riêng bằng giao dịch nguyên tử với khóa và idempotency W03.
- **Seller.** Hoàn hoa hồng đã khấu trừ từ kiện quyết toán PLATFORM có bút toán gốc W03 trùng ví, nguồn và số tiền. Cho phép nhiều lần trong trần khoản đã thu. Hoàn vào nhóm doanh thu có thể rút, tách khỏi tổng bán hàng và vốn nạp. Các nguồn vốn, công nợ, dự phòng chưa dùng và giữ tiền tiếp tục dùng quy tắc W04. Ca dự phòng không làm tăng nghĩa vụ ròng.
- **Driver.** Xác minh khoản ứng COD từ hồ sơ giao thất bại và chứng từ trả hàng. Hoàn vào nhóm hoàn ứng riêng; đối chiếu phần còn trả ngoài theo cùng nguồn. Thu nhập giữ nguyên. Phí hoặc khấu trừ thiếu bút toán gốc đi vào hàng đợi REVIEW mới, cùng các hồ sơ COD thu thừa hoặc dự phòng đã dùng một phần thiếu chứng từ. Hàng đợi lưu mã, chứng từ, lý do và người lập; không khai số tiền và không tạo nghĩa vụ kế toán.
- **UI và API.** Customer xem và đồng ý nhận khoản thừa trong ví. Admin xem chứng từ, người hưởng đã xác minh, đích hoàn và hồ sơ thiếu nguồn. API kiểm lại vai trò, nguồn, policy và Admin thứ hai. Cờ `FINANCE_CLOSURE_W041_TEST_ENABLED` mặc định false và phụ thuộc cờ W04 cùng provenance TEST. [API](../backend/app/api/financial_closure_w041.py) · [Nguồn tiền](../backend/app/services/order_overpayment_w041.py) · [Hoàn theo nguồn](../backend/app/services/wallet_refund_w04.py) · [Giao diện](../frontend/src/components/FinanceW04.jsx)
- **Migration TEST.** Hai SQL mới đạt up/down/up trên DB có lịch sử W04. Runtime chỉ được đọc và thêm chứng từ theo cột đã cấp. Rollback từ chối khi đã có hồ sơ hoặc bằng chứng liên quan. 28 SQL Commercial và các SQL W02–W04 giữ nguyên. [Up](../backend/migrations/20261205_financial_closure_w041_test.up.sql) · [Down](../backend/migrations/20261205_financial_closure_w041_test.down.sql) · [BL-099](../BUSINESS_LOGIC_AUDIT.md)

## Kiểm thử và bằng chứng PostgreSQL

- **PASS** W02 10 nhóm, W03 14 nhóm, W04 8 nhóm và W04.1 4 nhóm. Các nhóm W04.1 gồm migration/ACL, tiền thừa và người trả khác chủ đơn, hoàn hoa hồng Seller, REVIEW chứng từ thiếu. Hồi quy BL-096–098 đạt. Kiểm đồng thời Customer/Seller, chỉ một bút toán, ví khóa, replay, lỗi sau ghi ledger, hoàn nhiều kiện và giữ REVIEW không có căn cứ. [Harness](../backend/tests/integration/run_wallet_policy_w02.ps1) · [Ca W04.1](../backend/tests/integration/financial_closure_w041_rehearsal.py)
- **PASS** Playwright với FastAPI thật và PostgreSQL 16, bốn vai trò và hai Admin tài chính. Docker dùng network none; Vite chuyển tiếp HTTP vào tiến trình TEST qua Docker exec. API nội bộ không bị thay bằng fixture response. Trang đăng nhập, ví và consent dùng thao tác Browser; một số bước checkout/duyệt gọi API thật từ ngữ cảnh Browser. Adapter payOS ký callback mock và dữ liệu định tuyến dùng adapter khoảng cách xác định của dự án. [E2E](../frontend/e2e/finance-w041-full-stack.mjs)
- **Đối chiếu E2E.** Nạp lần đầu 1.500.000đ, callback lặp có một receipt. Checkout `WALLET` giữ một đơn sau replay, tồn giảm một, tiền ví trừ đúng Payment. Hủy và hoàn đưa tồn và ví về trước checkout, Payment REFUNDED, đơn CANCELLED, một bút toán hoàn. PAYOS và COD đã thu thực hiện consent và hoàn từng phần 15.000đ; COD chưa thu tạo 0 hồ sơ. Khoản thừa 55.000đ ghi đúng ví đã xác minh, ví chủ đơn giữ nguyên. Hoa hồng Seller hoàn 5.000đ, vốn giữ nguyên. Driver nhận 20.000đ hoàn ứng, thu nhập giữ nguyên. Báo cáo cuối fixture có Nợ bằng Có và danh sách lỗi rỗng. Dữ liệu và tiền bảo đảm trong báo cáo là fixture TEST.
- **PASS** 320 pytest, gồm 282 ca provider/ưu đãi/tài chính Admin và 38 ca payOS có PostgreSQL, không skip. **PASS** 94 frontend test, Playwright W04 fixture 1440/360, Vite Commercial TEST và Academic. Đã kiểm bundle Academic không có W04.1. Kiểm thử chạy cục bộ; chưa chạy CI từ xa. Tự rà diff và kết quả TEST.

Lệnh tái chạy tại repo

```powershell
.\backend\tests\integration\run_wallet_policy_w02.ps1
.\backend\tests\integration\run_wallet_policy_w02.ps1 -W041
$env:W041_EVIDENCE_DIR='C:/AI-FLOWER.tmp/w041-finance-evidence'
.\backend\tests\integration\run_wallet_policy_w02.ps1 -W041Browser
```

Frontend unit dùng `node --test test/*.test.js` trong `frontend`. W04 fixture dùng `node --test e2e/finance-w04.mjs` sau Vite build vào `dist/w04-test`. Pytest dùng Docker Linux image TEST có `pytest` và app source mount chỉ đọc, vòng lặp và dữ liệu DB disposable.

## Ảnh và điều kiện còn lại

Ảnh từ lượt Playwright qua FastAPI thật, với dữ liệu fixture. [Customer 360](../../w041-finance-evidence/customer-360.png) · [Người trả khác chủ đơn](../../w041-finance-evidence/verified-payer-1440.png) · [Seller 1440](../../w041-finance-evidence/seller-1440.png) · [Driver 360](../../w041-finance-evidence/driver-360.png) · [Admin 1440](../../w041-finance-evidence/admin-1440.png) · [REVIEW thiếu chứng từ](../../w041-finance-evidence/provenance-review-1440.png)

- **BLOCKED · Bằng chứng gốc.** Mã chứng từ đã được đối chiếu với fixture chứ chưa tích hợp xác minh tài khoản ngân hàng/provider thật. Phí Driver hiện chỉ có trường phân bổ trong hồ sơ giao thất bại, thiếu bút toán đã thu/khấu trừ. COD báo thu thừa thiếu chứng từ xác định bên giữ tiền và người nhận. Dự phòng đã dùng một phần còn cần liên kết phân bổ ngân sách theo chứng từ gốc. Các trường hợp này giữ REVIEW.
- **BLOCKED · Ma trận E2E.** Chưa có ca xuyên suốt hoàn chung voucher và loyalty, hoàn đồng thời đủ ba vai trò trên cùng kiện, hoặc lỗi mạng và rollback qua Browser. Đồng thời Customer/Seller, hủy nhiều kiện và rollback đã chạy trực tiếp PostgreSQL. Luồng ứng COD đã xác minh hiện đòi chuyến giao thất bại và không có thu khách đã duyệt; cần quy tắc có chứng từ cho quyền hoàn Driver trên kiện đã thu để kiểm ba vai trò trên cùng kiện.
- **BLOCKED · Phát hành.** Commercial RC và W05 chưa được nghiệm thu toàn phạm vi. Giao dịch thật cần mô hình pháp lý/provider được duyệt và các cổng release có bằng chứng riêng.
