# W05 — Nghiệm thu Commercial RC trên TEST

**Cổng kỹ thuật W05** · Sáu nhóm A–F đạt trong phạm vi TEST có chứng từ. **GO W06 chỉ trên TEST.** Phát hành tiền thật tiếp tục **LEGAL/PAYMENT-PROVIDER BLOCKED**.

- Nhánh `codex/w05-commercial-rc-test`. Checkpoint `codex/w04-1-financial-closure-checkpoint` trỏ đến `0414f54053203ce39875cc39e11e36988720f4dd`. SHA nghiệp vụ `ff0150f552a3c0303b258ba01f78543aa1dc4670`. SHA code và test đã nghiệm thu `70ccb124994ea9c716a0e0247551ea332c14657b`. Commit kế tiếp chỉ chứa báo cáo và allowlist tương ứng. Worktree bàn giao sạch.
- PostgreSQL 16 disposable, network Docker cô lập, FastAPI chạy source trong worktree và provider mock ký callback. Không có dữ liệu sản xuất trong fixture. LIVE và Academic không được truy cập hoặc thay đổi. Demo Read-Only, journal 14/14, media 47/47, hồ sơ #4–#6 và khoản 292.000đ PENDING là mốc LIVE được cung cấp trước W05.

## Sáu điều kiện nghiệm thu

### A · Phí Driver · PASS

Phí 3.500đ gắn bút toán gốc, lần giao, kiện, Driver chịu phí và Platform nhận phí. Sau ghi nợ, hoàn 2.000đ vào thu nhập Driver, còn trần 1.500đ. Thử hoàn 1.501đ và nguồn không tồn tại đều bị từ chối. Hồ sơ, bút toán hoàn và phân loại thu nhập khớp. Nhóm hoàn ứng COD giữ nguyên. [Kiểm thử PostgreSQL](../backend/tests/integration/commercial_rc_w05.py)

### B · COD thu thừa · PASS

Ca phải thu 100.000đ, thực thu và bàn giao Platform 120.000đ. Nghĩa vụ thừa 20.000đ tách khỏi Payment gốc. Customer có chứng từ quyền nhận khác chủ đơn. Kiểm consent từng hồ sơ và từ chối chủ đơn không có quyền nhận. Ghi có đúng 12.000đ vào ví, xác nhận đã trả ngoài 3.000đ tiền mặt và 5.000đ ngân hàng bằng mã chứng từ khác nhau. Chặn vượt trần, dùng lại chứng từ và đổi kênh trên quyết định đã chốt. Nghĩa vụ thừa còn 0đ. [Nguồn COD](../backend/app/services/financial_sources_w05.py) · [SQL đối chiếu và phản hồi API](../backend/tests/integration/commercial_rc_w05.py)

### C · Dự phòng đã dùng một phần · PASS

Dự phòng 100.000đ gồm 30.000đ đã dùng và 10.000đ đã cam kết. Giải phóng 60.000đ một lần vào vốn Seller, doanh thu rút được giữ nguyên. Checkout voucher và hoàn vốn cạnh tranh trên cùng khóa voucher. Voucher đang hoạt động chặn giải phóng. Khi chiến dịch đóng, chỉ giải phóng phần vượt nghĩa vụ có chứng từ. Trường hợp thiếu khớp quota giữ REVIEW. [Tính dự phòng](../backend/app/services/promotion_reserve_w05.py) · [Ca cạnh tranh với checkout](../backend/tests/integration/finance_discount_w05_rehearsal.py)

### D · Voucher đồng tài trợ và loyalty · PASS

Checkout hai Seller, giảm 20.000đ từ voucher gồm 15.000đ Seller và 5.000đ Platform, dùng điểm giảm 6.000đ. Sau nhiều lần hoàn từng kiện, PostgreSQL xác nhận tổng tiền hoàn bằng tiền thực trả, điều chỉnh ngân sách đúng hai nguồn, trả lại 6 điểm và đảo hết điểm đã thưởng. Ca riêng hủy trước giao hai kiện trả lại tiền, 6 điểm và tồn kho, không tích điểm; lượt dùng voucher chỉ trả sau khi tất cả kiện đã hủy. Sau đối soát, dự phòng của ca hủy được giải phóng đúng vốn. [Hồi quy giá thực trả, điểm và tồn kho](../backend/tests/integration/finance_discount_w05_rehearsal.py) · [BL-100](../BUSINESS_LOGIC_AUDIT.md)

### E · Ba bên trên một kiện · PASS

Playwright dùng hai Financial Admin TEST. Người lập bị từ chối tự duyệt. Customer nhận 10.000đ, Seller nhận 2.000đ vào doanh thu và Driver nhận 2.000đ phí vào thu nhập. Ba khoản có nguồn riêng, ghi đúng ba bút toán trên cùng kiện. Các yêu cầu được gửi đồng thời, replay Driver không ghi thêm, vốn nạp Seller và khoản ứng COD Driver không đổi. Nhóm PostgreSQL trực tiếp cũng đạt với ba khoản đồng thời. [Playwright và truy vấn SQL chỉ đọc](../frontend/e2e/finance-w041-full-stack.mjs)

### F · Mất kết nối và rollback · PASS

Browser mất kết nối trước khi gửi, sau khi Backend ghi bút toán nhưng lỗi trước commit, và sau khi Backend commit nhưng trước khi Browser nhận response. Checkout trước commit không để lại đơn, bút toán, thay đổi số dư hoặc tồn. Sau commit, reload và gửi lặp bằng cùng idempotency key trả về cùng đơn, một Payment, một bút toán chi và đúng một đơn vị tồn. Hủy sau đó hoàn đúng một lần. Lặp lại ba dạng lỗi trên quyết định hoàn phí Driver, reload rồi thử lại cùng hồ sơ và key, kết quả chỉ có một khoản hoàn được ghi. [Transport fixture](../frontend/e2e/finance-w041-full-stack.mjs) · [Fault injection](../backend/tests/integration/commercial_rc_w05.py)

## Hồi quy và bất biến tài chính

- **PASS** W02 độc lập 10 nhóm. Lượt PostgreSQL tích hợp W03 14 nhóm, W04 8 nhóm, W04.1 4 nhóm và W05 7 nhóm. W01 là mốc kiểm toán và thiết kế. Kiểm tra gồm chữ ký, callback đến muộn hoặc trùng, tồn kho và ledger, refund, settlement, double-spend, cô lập vai trò, phê duyệt, ACL và migration trên dữ liệu W04.1. Hai SQL W05 up/down/up đạt; down bị từ chối khi đã có chứng từ. 28 SQL Commercial cũ giữ nguyên. [Harness](../backend/tests/integration/run_wallet_policy_w02.ps1) · [W02](W02_PAYMENT_POLICY.md) · [W03](W03_BACKEND_LEDGER.md)
- **PASS** 358 pytest, gồm 320 ca Demo Read-Only, provider, loyalty, voucher, Admin, validation, upload ảnh và chính sách security gate; thêm 38 ca payOS trên PostgreSQL. **PASS** 94 frontend test. **PASS** Playwright W04 UI 1/1 và W05 Browser → FastAPI → PostgreSQL 1/1. Tám màn hình vai trò ở 1440px và 360px không tràn ngang. **PASS** Vite Commercial TEST, Commercial tắt cờ W04 và Academic. Bundle Academic giữ cờ ví thử nghiệm tắt. [Log lượt Browser cuối](../../w05-finance-evidence/w05-browser-final.log)
- Bất biến kiểm trực tiếp trong PostgreSQL: tổng ghi Nợ bằng tổng ghi Có, tổng nghĩa vụ bằng tổng từng nhóm, khoản thu thừa hết khi ghi đủ các kênh, hồ sơ áp dụng khớp chủ ví/kiện/số tiền/người kiểm và bút toán, các khoản trả trước không hoàn quá thực trả. Báo cáo nghĩa vụ cuối E2E có `problems=[]`. Đây là đối soát fixture; scan artifact phát hành và đối soát tiền thực nằm ngoài bằng chứng này. [Projection](../backend/app/services/financial_ledger_w03.py)
- Tự review riêng diff tài chính, quyền nguồn/chứng từ, thứ tự khóa và guard TEST. Không có review độc lập hoặc CI từ xa ở mốc này. Cờ `FINANCE_SOURCES_W05_TEST_ENABLED` mặc định false, phụ thuộc W04.1 và provenance TEST. Runtime chỉ đọc nguồn đã xác minh, không tạo hay sửa chứng từ gốc.

### Lệnh tái hiện

```powershell
pwsh -NoProfile -File backend/tests/integration/run_wallet_policy_w02.ps1
pwsh -NoProfile -File backend/tests/integration/run_wallet_policy_w02.ps1 -W05
$env:W041_EVIDENCE_DIR = 'C:/AI-FLOWER.tmp/w05-finance-evidence'
pwsh -NoProfile -File backend/tests/integration/run_wallet_policy_w02.ps1 -W05Browser
```

Từ `frontend`, chạy `node --test test/*.test.js`, `node --test e2e/finance-w04.mjs` sau build `dist/w04-test`, và `node node_modules/vite/bin/vite.js build --outDir <đích>` với `VITE_COMMERCIAL_LIVE` / `VITE_ACADEMIC_DEMO` tương ứng. Pytest chạy trong container TEST, source chỉ đọc và DB loopback disposable. Lệnh `python -B -m pytest -q -rs -p no:cacheprovider` dùng các tệp `test_commercial_demo_read_only.py`, `test_payment_providers.py`, `test_loyalty_checkout.py`, `test_commercial_voucher_adjustments.py`, `test_single_admin_finance.py`, `test_contact_validation.py`, `test_delivery_photo_security.py`, `test_rc_security_gate.py` và `test_payos_checkout.py` trong `backend/tests`.

### Ảnh Playwright

- Customer [1440](../../w05-finance-evidence/w05-customer-1440.png), [360](../../w05-finance-evidence/w05-customer-360.png), [hoàn cùng kiện](../../w05-finance-evidence/w05-three-party-customer-1440.png).
- Seller [1440](../../w05-finance-evidence/w05-seller-1440.png), [360](../../w05-finance-evidence/w05-seller-360.png).
- Driver [1440](../../w05-finance-evidence/w05-driver-1440.png), [360](../../w05-finance-evidence/w05-driver-360.png).
- Financial Admin [1440](../../w05-finance-evidence/w05-admin-1440.png), [360](../../w05-finance-evidence/w05-admin-360.png).

## Hồ sơ cần REVIEW và cổng kế tiếp

Phí Driver thiếu bút toán thu gốc; COD thiếu bằng chứng người hưởng hoặc chưa chứng minh đã bàn giao Platform; vốn khuyến mãi thiếu phân bổ theo dòng, quota hoặc điều chỉnh đã kiểm. Các nguồn này giữ REVIEW, không ghi có, không suy diễn quyền nhận. Nguồn chứng từ W05 được cấp bằng cơ chế đặc quyền trong TEST; quy trình tiếp nhận và kiểm chứng chứng từ thật cần phê duyệt riêng.

W06 trên TEST được mở sau khi kết quả trên vẫn khớp SHA. Trước phát hành thật cần phê duyệt mô hình pháp lý/provider, kiểm chứng chứng từ và tài sản bảo đảm, khóa chứng từ lịch sử cần REVIEW, security gate của artifact bất biến và release gate cho checkpoint/rollback theo runbook.
