# Audit nghiệp vụ AI FLOWER

## BL-174 — AI composer và vùng hội thoại thiếu không gian trên mobile (P2, TESTED)

Fixture Chromium baseline khi đính ảnh: vùng tin nhắn chỉ còn 24px tại 360×800
và 49px tại 390×844. Header/banner/footer và cấu trúc composer ngoài chatMain
cạnh tranh chiều cao. Đổi sang grid với composer cùng cột hội thoại, ảnh gọn,
vùng tin nhắn riêng; bỏ hai banner toàn cục theo chỉ đạo Owner, chuyển đúng ngữ
cảnh. Sau sửa khoảng 327px/389px, không overlap/tràn ngang ở 7 viewport.
Consent/model, eligibility catalog, history theo tài khoản và Backend guards giữ
nguyên. Retry, giữ vị trí đọc, xác nhận xóa và keyboard popup có regression.
Chưa VERIFIED_LIVE. Hợp đồng và giới hạn: docs/COMMERCIAL_UI_UX_RELEASE_CONTRACT.md.

## BL-175 — Tìm hồ sơ bỏ sót chữ Đ viết hoa (P3, TESTED)

Trong helper UI mới, thay đ trước lowercase không nhận Đặng khi tìm "dang".
Negative fixture phát hiện trước phát hành. Chuyển lowercase trước normalize;
test tìm tiếng Việt kết hợp loại hồ sơ và phạm vi đọc đạt. Không đổi query/RBAC
Backend hoặc quyền thao tác.

## BL-176 — Nhóm hàng đợi suy sai hoàn tất và giao lại (P2, TESTED)

Review độc lập tái hiện helper UI mới xếp RETURN_PENDING/pending=false thành
COMPLETED và EXECUTED thành PENDING. Đây là lỗi iteration LOCAL chưa triển khai.
Chỉ xếp hoàn tất khi có trạng thái kết thúc tường minh; RETURN_PENDING và EXECUTED
đang thực hiện. Regression thuần và PostgreSQL projection/RBAC đạt. Không tạo
state DB mới, không gọi hoàn/chi tiền, không thay hồ sơ lịch sử.

## BL-177 — Mobile AI history mở nhưng CSS vẫn display:none (P2, TESTED)

Browser tái hiện một hội thoại có trong DOM, hidden=false nhưng computed
display=none do rule cũ. Rule scoped fullChat/not(hidden) hiển thị sidebar đúng;
computed display=block sau sửa. Xóa phải xác nhận; cancel giữ nguyên, accept xóa
đúng hội thoại. Model CPU, consent và account-isolation hồi quy đạt trên TEST.
Chưa VERIFIED_LIVE.

## BL-178 — Focus về launcher phụ thuộc thời điểm render (P3, TESTED)

Regression Browser của iteration LOCAL bắt được Escape đóng floating chat nhưng
focus chưa về launcher: rAF có thể chạy trước commit DOM. Chuyển focus sang layout
effect sau commit, áp dụng cả nút đóng và Escape, không giữ listener khi assistant
bị ẩn. Test chờ lifecycle/focus thực tế, không bỏ assertion. Source helper 7 viewport,
retry/history/scroll và native zoom 100/125/150 đạt. Chưa VERIFIED_LIVE.

## BL-179 — Ảnh và văn bản dài làm hẹp hội thoại ở zoom 150% (P2, TESTED)

Ca kết hợp Chromium tabs zoom 150%, ảnh và 12 dòng chữ trên cửa sổ 1366×900
(inner 911×542) tái hiện vùng hội thoại 36px. Candidate 77fb019 là bằng chứng trước
sửa, không phải final release. Grid giữ tối thiểu 64px cho tin nhắn; composer chỉ
cuộn khi nội dung vượt không gian thực tế, textarea giới hạn 72px trên cửa sổ thấp.
Ca tái hiện sau sửa đạt 64px, composer trong viewport, không tràn ngang; 100/125%
và cả 7 viewport tiếp tục đạt. Không bỏ assertion hay nâng threshold warning.

## BL-180 — Nút hội thoại mới mất tương phản (P3, TESTED)

Manual screenshot review phát hiện nhãn Mới trắng trên nền trắng; Browser xác nhận
computed contrast=1.0 dù axe chưa báo violation. Override theme rõ ràng cho nút mới
và biểu tượng xóa. Regression tính luminance từ computed color và background,
yêu cầu WCAG AA >=4.5; sau sửa contrast=7.60 và native zoom 100/125/150 đạt.

## BL-181 — Nhãn khóa tài chính dễ gây hiểu nhầm phạm vi COD (P3, TESTED)

Trang trạng thái mới ghi nhãn tổng quát cho financial_decisions=false trong chế độ
COD, trong khi Backend có capability đối soát riêng theo kiện. Đổi nhãn thành
quyết định ngoài COD và giải thích xem quyền COD tại hồ sơ. Chỉ đổi cách trình bày;
không thay capability, role, feature flag hoặc quyền thực thi tài chính.

## BL-173 — Upstream availability gap during image-only replacement (P2, OPEN)

10Dec2026 edge logs confirm one GET /health HTTP502 at08:51:12.180907189UTC,
request duration3007ms; Caddy upstream dialtimeout at08:51:16.918594776UTC.
Backend subsequently SUCCESS08:51:18.091UTC. Exact Railway DNS/instance sequence
and total outage duration are not proven. No failed business POST or duplicate
financial transaction observed. Actual-image isolated TEST reproduces502 for
health/readiness when only disposable Backend stops; frontend-health remains200.
This reproduces the class, not exact Railway timing. Required checkout key,
Customer lock, persisted replay and atomic order/inventory commit reduce retry
risk; do not assume every POST is idempotent or add generic POST retries.

Propose readiness-aware handoff/in-flight drain rehearsal for a separately
certified operational change; no LIVE hotfix/configuration change authorized in
the stabilization task. Remains OPEN, not waived. Fresh TEST COD success/failed
return, four-role login/RBAC/logout/CSRF, PG and financial readback results:
[stabilization evidence](docs/POST_RELEASE_STABILIZATION_20261210.md).

Nhánh nghiệm thu là codex/mis-p2-test. Ghi lại ca tái hiện trên TEST trước khi sửa, rồi kiểm tra biên và concurrency PostgreSQL theo phạm vi thay đổi. CI phải khớp SHA được báo cáo. Commercial LIVE vẫn cần backup và restore đã xác minh.

## Phát hiện và bằng chứng

### BL-001 · P0 · Giá dòng âm

- Một dòng giỏ có giá báo lưu âm lọt vào subtotal trước bản sửa. Hàm định giá trước đây cộng số tiền mà chưa kiểm tra giá hoặc số lượng.
- Báo giá và checkout dùng chung kiểm tra giá hữu hạn, không âm và số lượng dương.
- TEST test_checkout_rejects_negative_line_before_netting_it_with_other_items thất bại trước bản sửa và đạt sau bản sửa.

### BL-002 · P0 · Hoa hồng và Seller payout lệch khi làm tròn

- Với subtotal 0,10 VND và hoa hồng 5%, database lưu hoa hồng 0,01 và payout 0,10 vì làm tròn hai số riêng.
- Làm tròn hoa hồng một lần theo Decimal ROUND_HALF_UP tại độ chính xác của snapshot. Payout lấy đúng phần còn lại.
- TEST test_checkout_commission_and_payout_sum_to_parcel_subtotal thất bại trước bản sửa và đạt sau bản sửa.

### BL-003 · P0 · Báo giá cũ hợp lệ khi tổng giỏ không đổi

- Chuyển 5.000 VND giữa hai dòng sau khi lấy báo giá. Trước bản sửa, checkout vẫn tạo đơn với token cũ vì chữ ký thiếu giá từng dòng.
- Báo giá và checkout ký cùng giá dòng từ backend. Thay đổi giá dòng buộc báo lại trước khi giữ hàng hoặc tạo đơn.
- TEST test_checkout_rejects_stale_line_prices_even_when_cart_total_matches thất bại trước bản sửa và đạt sau bản sửa, đồng thời xác minh chưa có Order được tạo.

### BL-004 · P0 · payOS xác minh hủy nhưng giữ tồn và quota

- Hai lượt đối soát đồng thời nhận kết quả đã ký CANCELLED, số tiền thu 0 và số còn phải thu bằng toàn bộ đơn. Trước bản sửa, attempt đổi trạng thái nhưng Order vẫn PENDING_PAYMENT do hai đường xử lý tách rời.
- Kết quả cuối đã xác minh, khi không có hồ sơ cần đối soát, giải phóng đơn, tồn và voucher qua luồng hủy hiện có trong cùng transaction và sau khóa Order. Capture muộn vẫn đi vào đường đối soát.
- TEST test_pg_verified_unpaid_cancellation_releases_inventory_once thất bại trước bản sửa và đạt sau bản sửa trên PostgreSQL 16. Hai transaction cạnh tranh chỉ hoàn tồn một lần và không tạo giao dịch ví. Suite payOS với provider fixture đạt 32 test.

### BL-005 · P1 · Tạm dừng campaign làm vỡ ràng buộc duyệt

- Tạo bản nháp, duyệt và tạm dừng trên PostgreSQL từ API Admin. Trước bản sửa, bản ghi PAUSED có người duyệt và giờ duyệt bị từ chối bởi ràng buộc chỉ chấp nhận hai trường này ở trạng thái APPROVED.
- Schema lưu nguyên thông tin duyệt và thêm thời điểm dừng. Rollback từ chối khi schema cũ không lưu được lịch sử. Báo cáo voucher dùng khoảng thời gian duyệt đến tạm dừng và giới hạn theo shop khi có.
- Smoke PostgreSQL phát hiện đúng constraint trước bản sửa. Sau bản sửa, up/down/up, pause với lịch sử, chặn rollback khi có lịch sử và kiểm quyền xem trước đã đạt. Browser E2E kiểm tra màn hình Admin tạo, xem trước, duyệt, dừng và xem báo cáo.

### BL-006 · P0 · Voucher sai thông số hoặc cửa hàng vẫn được nhận

- Các ca giảm trên 100%, ba chữ số thập phân, ngày kết thúc trước ngày bắt đầu, shop sai phạm vi, quota ngược, mã trắng và shop không tồn tại đã thất bại trước bản sửa.
- Chuẩn hóa mã và giờ UTC trước khi lưu. Kiểm tra cấu hình theo độ chính xác của cơ sở dữ liệu, trả lỗi khi shop không tồn tại và xử lý xung đột mã ở lớp ghi.
- Kiểm tra biên còn tái hiện voucher có số tiền giảm làm tròn về 0. Sau bản sửa, voucher này bị từ chối trước khi giữ quota. Kiểm tra theo thuộc tính xác nhận số tiền giảm dương không vượt tiền hàng hoặc giới hạn của voucher.
- PostgreSQL 16: hai khách có báo giá hợp lệ tranh cùng một lượt voucher. Chỉ một đơn và một redemption được tạo. Số tiền thanh toán khớp snapshot kiện và phí giao.

### BL-007 · P0 · Checkout tạo đơn không có khoản phải trả

- Cho voucher giảm hết tiền hàng khi cấu hình phí giao trả 0. Trước bản sửa, checkout COD tạo đơn, giữ hàng và giữ quota dù không có số tiền để ghi nhận thu COD.
- Báo giá và checkout dùng chung kiểm tra giới hạn tổng tiền. Đơn phải có tổng dương và giá trị phù hợp với snapshot; giảm giá không được trừ vào phí giao.
- TEST test_zero_payable_order_does_not_hold_stock_or_voucher thất bại trước bản sửa và đạt sau bản sửa, đồng thời kiểm tra Order, VoucherRedemption và tồn kho.

### BL-008 · P1 · Không thể thay phiên bản chính sách CRM trong PostgreSQL

- Lưu hai bản nháp RFM, duyệt bản đầu rồi duyệt bản thứ hai. Trước bản sửa, PostgreSQL từ chối RETIRED có người và thời điểm duyệt.
- Schema giữ lịch sử duyệt. Khóa transaction tuần tự hóa việc tạo và duyệt phiên bản; unique index bảo đảm chỉ một bản APPROVED cho mỗi loại chính sách.
- Smoke PostgreSQL tái hiện lỗi constraint trước bản sửa, sau đó kiểm tra hai lượt Admin duyệt đồng thời, lịch sử người duyệt và rollback từ chối khi schema cũ không thể giữ lịch sử.

### BL-009 · P1 · Đổi ưu tiên che mất vi phạm SLA chăm sóc

- Trả lời một ticket đã quá hạn kèm thay đổi ưu tiên. Trước bản sửa, backend dời hạn từ thời điểm phản hồi nên ticket bị tính nhầm là đúng hạn. Giao diện cũng chưa gửi trường ưu tiên đã chọn.
- Hạn mới tính từ ngày tạo, chỉ có thể siết trước phản hồi đầu và giữ nguyên sau khi phản hồi. Giao diện gửi giá trị đã chọn.
- Regression xác nhận ticket vẫn ghi vi phạm sau hai lần đổi ưu tiên. Browser kiểm tra payload của Admin khi chọn Khẩn cấp.

### BL-010 · P0 · Đơn Commercial mới có giá trị lẻ VND

- Lấy giá danh mục cũ 10.000,50 VND, số lượng 3 và voucher 10%. Trước bản sửa, tiền hàng 30.001,50 VND bị truyền vào checkout, Wallet và COD. payOS lại yêu cầu số nguyên.
- Làm tròn tiền hàng mỗi dòng ROUND_HALF_UP, phân bổ giảm giá theo tổng lũy kế và thứ tự ID dòng. Mức giảm cố định và trần giảm được làm tròn xuống để không vượt cam kết. Hoa hồng làm tròn một lần và Seller nhận phần còn lại.
- Đơn mới được đóng dấu chính sách trong bảng provenance. Hoàn tiền, ứng tiền, công nợ và đối soát cho đơn mới kiểm tra VND nguyên. Ví còn phần lẻ do lịch sử giữ nguyên phần lẻ đó khi thu hồi. Dữ liệu cũ không cần chuyển đổi.
- Regression tái hiện giá lẻ trước bản sửa. Kiểm tra thuộc tính xác nhận tổng phân bổ khớp, không vượt tiền hàng và không thay đổi theo thứ tự đầu vào. PostgreSQL kiểm tra từ chối phí lẻ trên đơn mới, chấp nhận phí lẻ trên hồ sơ cũ và bảo vệ lịch sử khi rollback.

### BL-011 · P1 · Voucher thiếu ràng buộc SKU và ngân sách

- Trước bản sửa, API từ chối các trường mô tả ngân sách và SKU vì voucher chỉ biết phạm vi cửa hàng hoặc toàn sàn.
- Đặt điều khoản Commercial cho voucher do Seller tài trợ. Checkout khóa voucher trước khi cộng các khoản giữ ngân sách. Giá giảm tuy tính theo dòng đủ điều kiện vẫn đi qua phân bổ hiện có của Seller. Bản Backend cũ thấy mã mới là tắt khi không đọc được điều khoản.
- PostgreSQL chạy hai transaction tranh ngân sách cho một lượt. Kiểm tra loại SKU sai và khách ngoài nhóm RFM. Hủy toàn đơn hoặc payOS xác minh không thu vẫn hoàn quota theo đường hiện có. Hoàn một phần giữ phần ngân sách đã dùng cho đến khi có đối soát chi phí riêng.

### BL-012 · P1 · Số điểm đã hết hạn vẫn hiển thị khả dụng

- TEST ghi hai lượt tích 10 điểm hết hạn và 3 điểm còn hiệu lực. API trả 13 vì lấy số dư cuối cùng đã lưu thay cho số dư tính theo hạn của từng lô.
- Số dư khả dụng nay được dựng lại từ ledger. Khoản đang giữ, đã đổi, bị đảo và điểm cần bù có số liệu riêng. Hết hạn không sửa lịch sử và thiếu điểm không tạo giao dịch ví. Quote ràng buộc phiên bản chính sách còn đơn dùng snapshot của lần checkout.
- PostgreSQL kiểm tra hai lần giữ cạnh tranh, replay tích/đổi, giải phóng khi lô hết hạn và ba lần hoàn làm phát sinh điểm cần bù. Ca API hết hạn được tái hiện trước bản sửa. Admin approval và đổi điểm tại checkout vẫn khóa cho đến khi có quyết toán nguồn tài trợ.

### BL-013 · P1 · Giao lại thành công thiếu điểm tích

PostgreSQL TEST cho số dư 6 thay vì 9 khi một kiện giao lỗi được giao lại. Ledger trước đây chỉ tạo một lượt tích mỗi đơn. Backend hiện tính lại quyền lợi từ tiền hàng các kiện đủ điều kiện và hồ sơ hoàn đã thực hiện. Chênh lệch tạo sự kiện mới trên lô điểm. `probe_loyalty` kiểm tra giao lại, hai lần hoàn một phần, replay, hết hạn và hoàn đơn nguồn trong lúc điểm đang giữ.

### BL-014 · P1 · COD nhận trực tiếp còn nợ thừa hoa hồng

Trên TEST, hoàn tiền hàng 4.000đ trước quyết toán, Seller chịu 3.000đ, nhưng công nợ hoa hồng vẫn là 5.000đ thay vì 4.000đ. Bộ lọc cũ bỏ qua chứng từ Seller đã hoàn trực tiếp. Quyết toán Commercial hiện đọc cả chứng từ đó. Regression `test_direct_cod_approved_refund_before_settlement_preserves_commission_adjustment`.

### BL-015 · P1 · PostgreSQL chặn quyết định Single Admin hợp lệ

Đường Wallet qua kiểm tra quyền tại API rồi bị trigger lịch sử từ chối khi người lập cũng là người duyệt. Backend ghi nhận chế độ và người thực hiện trong cùng giao dịch. Trigger kiểm tra role, quyết định và các trường bất biến. Probe PostgreSQL thực hiện và phát lại quyết định bằng một Admin.

### BL-016 · P1 · Hoàn payOS có ảnh bị rollback

Luồng xác nhận đã chi cập nhật hồ sơ APPLIED hai lần. Trigger bất biến từ chối lần bổ sung ảnh. Bản sửa lưu dấu vết ảnh và kết quả nghiệp vụ trong cùng lần chuyển trạng thái. Probe payOS dùng chứng từ TEST, đối chiếu hash và phát lại yêu cầu đã thực hiện.

### BL-017 · P1 · Hoa hồng tính trên ưu đãi ngoài phạm vi voucher

Với voucher giới hạn shop/SKU chồng cùng điểm, cơ sở hoa hồng của dòng ngoài phạm vi là 100 thay vì 90. Checkout hiện chỉ tính phần điểm chịu hoa hồng trên các dòng thuộc phạm vi phiên bản đã duyệt. Regression `test_voucher_commission_basis_is_limited_to_eligible_shop_and_sku`.

### BL-018 · P1 · Hoàn nguyên kiện bỏ sót dòng khách trả 0đ

Ba ca hồi quy thất bại vì phân bổ theo tiền hoàn bỏ qua dòng được tài trợ toàn bộ. Backend hiện kiểm tra chứng từ thu hồi dòng hoặc bằng chứng hủy/trả nguyên kiện. TEST kiểm tra thu hồi 60đ/40đ theo nguồn khi khách trả 0đ, giữ nguyên ưu đãi khi khách giữ hàng, chặn dòng ngoài kiện hoặc thu hồi lần hai. Bằng chứng trong `test_commercial_voucher_adjustments.py`.

### BL-019 · P1 · Backend cũ vẫn nhận voucher đồng tài trợ

PostgreSQL trả về hai cờ hoạt động `(false, true)` sau phê duyệt, nên bản 3f073a1 có thể tính voucher theo chính sách Seller cũ. Điều khoản mới có cờ hoạt động riêng. Khi duyệt mã cũ, trigger chuyển quyền đọc chính sách trong cùng transaction. Probe đọc trực tiếp cả hai cờ của các phiên bản cũ và cờ hiệu lực của phiên bản mới.

### BL-020 · P1 · Tích điểm COD khi kiện thiếu chứng từ đã thu

Một kiện COD giao xong và có trạng thái thanh toán toàn đơn PARTIALLY_REFUNDED được tích 5 điểm dù chưa có chứng từ thu được duyệt. Probe PostgreSQL kiểm tra trước và sau phê duyệt chứng từ đúng kiện và số tiền. Backend đối chiếu theo kiện trước khi tính quyền lợi.

### BL-021 · P1 · Thu hồi ưu đãi vượt quyền lợi Seller hoặc buộc hoàn tiền mặt

Với dòng hàng được tài trợ 200đ, sàn chịu 90đ, hoa hồng tính trên phần sàn là 5đ. Seller nhận 85đ. Quy tắc thu hồi toàn bộ 90đ từ Seller làm vượt quyền lợi đã quyết toán. Kiểm tra tiếp trên PostgreSQL cho thấy hồ sơ trả riêng dòng này bị từ chối khi tiền khách cần hoàn là 0đ. Bản sửa dùng snapshot cơ sở hoa hồng, kiểm tra chứng từ từng dòng và hạn mức ngân sách. Probe kiểm cả hai trường hợp hoàn riêng ngân sách và hoàn kèm 10đ phí giao. Điều chỉnh riêng ngân sách giữ nguyên số dư ví khách và trạng thái thanh toán.

### BL-022 · P1 · Duyệt COD thành công nhưng thiếu điểm trong cùng giao dịch

Browser TEST ghi nhận 0 thay vì 18 điểm ngay sau khi Admin duyệt thu đủ COD. Session tắt autoflush, vì vậy truy vấn chứng từ chưa thấy sự kiện vừa tạo. Backend flush trước khi tính quyền lợi và commit cùng giao dịch duyệt. Ca browser kiểm tra số dư theo tiền hàng của kiện ngay sau duyệt.

### BL-023 · P1 · Ví doanh thu Seller và Thu nhập Driver lỗi render

Trên TEST disposable PostgreSQL 16, mở `/seller?tab=finance` và `/driver` → Thu nhập. API ví GET trả 200, sau đó ErrorBoundary hiển thị “AI FLOWER chưa thể hiển thị”. Console ở baseline `db5cbd4` ghi `ReferenceError: driver is not defined` ở cả hai vai trò. `PayoutForms` dùng `driver` để gắn anchor Seller nhưng chưa nhận prop này.

Bản sửa đặt mặc định `driver = false` và bật prop tại `DriverWallet`. Hồi quy `checkFinanceWallet` thất bại hai lần theo vai trò trên baseline và đạt trên bản sửa. Test kiểm loading, lỗi 503 và tải lại, dữ liệu API thật, số dư 0, danh sách trống, anchor Seller, quyền chéo 403, hạn mức tối thiểu, ẩn nút gửi khi không đủ điều kiện và 7 viewport. Phạm vi tự rà soát gồm giao diện và hợp đồng đọc ví trên TEST.

### BL-024 · P2 · Họ tên và số điện thoại chỉ được kiểm độ dài

Baseline `6a2c62b` chấp nhận đăng ký Commercial với tên `Fixture 123` và trả HTTP 202 vào bước OTP trong PostgreSQL disposable. Bộ hồi quy validator trước sửa có 19 ca thất bại, gồm số/ký tự điều khiển/emoji trong tên, số điện thoại chứa chữ và dữ liệu Unicode chưa chuẩn hóa.

Hợp đồng ghi chuẩn hóa NFC và dấu cách Unicode, chấp nhận chữ và dấu kết hợp, dấu nối hoặc nháy ở giữa cụm. Điện thoại nhận số di động/cố định Việt Nam theo mẫu và số quốc tế dạng + có 8–15 chữ số ASCII, bỏ dấu cách/gạch nối, chuẩn hóa +84 về 0. Quy tắc kiểm hình dạng, chưa xác minh chủ số hoặc khả năng liên lạc. Áp tại đăng ký, hồ sơ, địa chỉ và Admin tạo Driver. Google Signup mới dùng tên hiển thị trung tính khi tên provider lỗi. Danh tính, tài khoản hiện hữu và liên kết đăng nhập giữ nguyên.

### BL-025 · P1 · Checkout ghi người nhận lỗi từ địa chỉ đã lưu

Checkout thay tên/số từ payload bằng địa chỉ lưu sau kiểm tra schema, rồi dùng trực tiếp cho Order và Delivery. Hợp đồng đọc địa chỉ cũ cũng kế thừa hợp đồng ghi. Bản sửa tách đọc/ghi và kiểm hiệu lực trên dữ liệu thực dùng trước giỏ/tồn/voucher/ghi tài chính, sau kiểm replay của đơn đã commit. Địa chỉ lịch sử lỗi vẫn đọc được, khi tái sử dụng phải sửa qua sổ địa chỉ.

`test_contact_validation.py` và ca ASGI `test_contact_writes_via_asgi_preserve_legacy_reads_and_checkout_state` kiểm dữ liệu cũ, HTTP 422 khi gửi lặp, profile đã chuẩn hóa và ledger/OTP/voucher/tồn vẫn nguyên. Browser Commercial disposable kiểm form Register, Profile, Settings, Checkout và Admin tạo Driver ở 390/1440. Academic giữ policy cũ. Phạm vi tự rà soát gồm input ghi và các API đọc dữ liệu lịch sử.

### BL-026 · P1 · Chính sách mật khẩu mới thiếu nhất quán

Rà source RC `fceaba7` thấy đăng ký Commercial yêu cầu 12 ký tự nhưng reset và đổi mật khẩu dùng ngưỡng 6. Đổi mật khẩu thiếu kiểm byte bcrypt và hai API thiếu xác nhận. Dùng chung policy trên Backend và Frontend, kiểm trước khi dùng OTP, giữ nguyên chuỗi đầu vào. Đăng nhập cũ vẫn xác minh theo hash đã lưu. Các ca trong `backend/tests/test_password_policy.py` kiểm ngưỡng Unicode/UTF-8, xác nhận, OTP giữ nguyên khi bị từ chối và mật khẩu cũ sau đổi/reset.

### BL-027 · P1 · Phản hồi khôi phục Commercial phụ thuộc kết quả gửi OTP

Rà source RC và hợp đồng resend cũ thấy lỗi cooldown hoặc lỗi gửi có thể đi thẳng vào HTTP response. Commercial dùng phản hồi và thời gian chờ công khai thống nhất, giới hạn theo IP/tài khoản và ngân sách gửi vẫn áp dụng. Log gửi chỉ ghi kết quả vận hành. Probe PostgreSQL kiểm gửi đồng thời một mã và tiêu thụ một lần. Provider hiện gửi đồng bộ nên độ trễ vẫn có thể khác, chưa đo phân bố độ trễ.

### BL-028 · P2 · Màn hình khôi phục bỏ qua xác nhận và đồng hồ Backend

Baseline dùng 60 giây cố định, chưa có trường xác nhận và chưa chặn mọi lần gửi liên tiếp. UI nhận thời gian từ Backend và Retry-After, tính theo mốc tuyệt đối, khóa thao tác đang xử lý và xóa dữ liệu nhạy cảm khi đổi email hoặc hoàn tất. Browser QA-02 kiểm 390/1440 px, paste/focus OTP, hiện/ẩn, ghi nhớ email mặc định và kiểm tra kích thước các biểu mẫu.

Admin tạo Driver còn dùng chính sách mật khẩu cấp riêng trong `DriverCreateIn`. Quy trình Google tạo mật khẩu ngẫu nhiên nội bộ và giữ liên kết tài khoản hiện có. Phạm vi review QA-02 là tự rà soát source và kiểm tra phòng thủ trên fixture TEST.

### BL-029 · P1 · Mua ngay có thể chọn nhầm toàn bộ giỏ

Baseline QA-02 không trả ID dòng từ POST thêm giỏ. Nếu tải lại giỏ thất bại, trang chi tiết vẫn diễn giải thao tác là thành công rồi mở toàn bộ giỏ. Backend trả ID dòng đã commit, kể cả dòng cộng gộp. UI chỉ mở checkout đúng ID sau khi xác nhận dòng đã tải, hỗ trợ đọc lại giỏ và khóa gửi trùng.

### BL-030 · P2 · Giá quảng cáo và bộ lọc dùng biến thể khác nhau

Thẻ lấy biến thể đầu tiên, bộ lọc lấy giá thấp nhất kể cả biến thể vô hiệu hóa hoặc hết tồn. Dùng một cách tính giá mua, mở chi tiết khi cần chọn mẫu và chặn số lượng vượt tồn có sẵn. Các mẫu đặt trước và làm theo yêu cầu kiểm tra điều kiện lịch giao tại checkout.

### BL-031 · P2 · Tìm kiếm làm mất bộ lọc và chưa đồng nhất tiếng Việt

URL cũ chỉ ghi trường vừa đổi. URL hiện giữ đủ điều kiện, tìm có dấu hoặc không dấu, kiểm ngân sách và chỉ gọi tìm ngữ nghĩa khi khách chọn. Kết quả từ khóa vẫn hiện khi dịch vụ ngữ nghĩa lỗi.

### BL-032 · P2 · Tổng hợp đánh giá gán lời khen sai

Fixture có “Không tươi, không hài lòng” và nhận xét trái chiều vẫn bị gán lời khen độ tươi trên baseline. API chỉ thống kê điểm và số lượng đánh giá xác minh. UI đặt nhãn thống kê và bỏ lời cam kết dịch vụ thiếu dữ liệu.

### BL-033 · P1 · Chi tiết công khai thiếu điều kiện hiển thị

Điều kiện shop đang hoạt động được áp nhất quán với danh sách và các lượt đọc sản phẩm/đánh giá. Trang công khai có 404 riêng, lỗi tải có thử lại. Catalog, session và lỗi tải giỏ được xử lý riêng. Kiểm tra bằng fixture và tự rà soát thay đổi, không điều tra môi trường thật.

Kiểm chứng QA-03 trên TEST: 3 ca hồi quy thất bại với source 6fd82e8 (tìm tiếng Việt, suy diễn nhận xét và ID dòng giỏ). Bản sửa đạt 53 test Backend tập trung, 3 test Frontend và trình duyệt 390/1440 px trên bản Vite với API fixture. CI trên nhánh QA-03 lưu ảnh và chạy lại harness Commercial.

### BL-034 · P1 · Số lượng và danh sách dòng chưa kiểm đúng kiểu và giới hạn

Baseline chấp nhận boolean, số thực nguyên dạng JSON, chuỗi số và giá trị vượt PostgreSQL INTEGER. Danh sách dòng rỗng hoặc có phần tử rỗng cũng có thể được hiểu là toàn bộ giỏ. Backend kiểm số nguyên dương theo kiểu lưu trữ, kiểm cộng dồn sau khóa và từ chối bộ chọn sai. Frontend chặn tập chọn thiếu dòng, chặn dòng hết hàng và yêu cầu xem lại khi số lượng hoặc giá giỏ thay đổi.

### BL-035 · P2 · Giỏ dễ báo rỗng hoặc báo đã đồng bộ khi API lỗi

Giỏ phân biệt tải, rỗng, đang cập nhật, lỗi và dữ liệu cũ. Update/xóa đã commit nhưng lỗi đọc được báo riêng và chỉ đọc lại giỏ. Đồng bộ tình trạng shop, mẫu, tùy chọn, tồn và số lượng. Giữ lựa chọn đã bỏ, thêm trạng thái chọn một phần và bỏ nút lưu không có tác dụng (wishlist hiện theo sản phẩm, chưa có lưu mẫu/tùy chọn).

### BL-036 · P1 · Mất phản hồi checkout làm mất đường dẫn tới đơn đã ghi

Baseline lưu khóa trong phiên nhưng màn hình giỏ trống chặn khôi phục sau reload. Checkout giữ khóa theo tài khoản, chỉ gửi lại ý định trùng và cung cấp tra cứu chỉ đọc tới đúng đơn của khách. Lần đọc chưa tìm thấy đơn giữ trạng thái chưa xác nhận vì request ban đầu có thể còn chạy. Test WALLET đối chiếu cùng mã đơn, số lượng đơn/thanh toán/bút toán, số dư, tồn và công suất trước/sau tra cứu và replay.

### BL-037 · P2 · Báo giá, ví, địa chỉ và trạng thái thanh toán thiếu phản hồi rõ

Phân biệt lỗi sổ địa chỉ, lỗi ví và số dư 0. Báo giá hết hạn hoặc đổi giá phải xem lại trước khi xác nhận. Chuẩn hóa voucher 40 ký tự, ghi chú 2.000 ký tự theo sổ địa chỉ, giữ điều kiện tổng dương. Trang thanh toán đọc trạng thái Backend, chỉ hiện QR/link khi còn chờ, và yêu cầu tra cứu lại sau lỗi tạo link.

Bằng chứng QA-04 trên TEST gồm 12 ca thất bại ở baseline 3cd104a về kiểu số lượng và tập dòng. Bộ hồi quy dùng API fixture cho mất phản hồi trước/sau commit, giỏ stale, địa chỉ và ví 503, giá thay đổi, cùng test Wallet có đối chiếu dữ liệu. Phạm vi tự rà soát, không dùng provider thật.

### BL-038 · P1 · Form sản phẩm cũ ghi đè tồn đã được giữ

Fixture SKU tồn trực tiếp 10, checkout giữ 3, lưu lại form mô tả cũ. PostgreSQL 18 disposable xác nhận baseline c27b9b2 trả tồn về 10, bản sửa giữ 7 sau checkout COD fixture. API Commercial tách tồn khỏi cập nhật metadata của biến thể hiện hữu. Điều chỉnh tồn trực tiếp dùng giá trị đối chiếu và khóa dòng biến thể chung với giữ/nhả tồn. Ngăn đổi loại hàng hoặc chuyển sang lô khi còn đơn mở hoặc tồn cũ cần đối chiếu tương ứng. Không tự chuyển tồn trực tiếp vào lô.

### BL-039 · P2 · Hợp đồng danh mục chưa đủ chặt và nút xóa phụ kiện chưa thực hiện được

Chuẩn hóa tên/SKU, kiểm kiểu số, giới hạn cột, loại hàng, trạng thái, danh mục và mã con của sản phẩm. Giá bán Commercial mới dùng VND nguyên, giá cũ được giữ khi không đổi. Phụ kiện miễn phí vẫn hợp lệ. Xung đột constraint rollback và trả lỗi 409. Giữ phụ kiện đã lưu theo schema, ẩn thao tác xóa hiện không hỗ trợ. Sản phẩm đặt theo lịch có nhãn riêng, giá dùng biến thể có thể bán.

### BL-040 · P1 · Mất phản hồi nhập kho hoặc đổi dữ liệu có thể làm ghi trùng

Kho giá vốn giữ khóa và dấu vân tay ý định qua reload cùng tab. Backend khóa phiếu theo shop và loại nghiệp vụ, đối chiếu lô và nội dung trước khi ghi. Sau commit và lỗi đọc, nút tải lại chỉ đọc dữ liệu. Bổ sung giới hạn cộng dồn và nhất quán ngày Việt Nam cho hạn lô. Giữ quy tắc FEFO/FIFO và đơn giá vốn decimal. Probe PostgreSQL kiểm hai yêu cầu nhập cùng khóa nhận cùng movement, hai điều chỉnh giảm cạnh tranh chỉ một bên đạt và đơn giá giữ 12,50.

### BL-041 · P2 · Seller thiếu trạng thái lỗi riêng và form mật khẩu chưa theo QA-02

Danh mục và đơn hàng tải độc lập. Kho giá vốn hiển thị đang tải, chưa bật, lỗi và trạng thái cần tải lại. Hiện tồn khả dụng, số đang giữ trước bàn giao nếu có nguồn và công suất ngày riêng. Shop chưa công khai có thông báo trong trang quản lý. Form mật khẩu Seller gửi xác nhận và dùng lại chính sách QA-02.

Kiểm tra tự rà soát trên TEST với fixture API và kho disposable. Bộ kiểm tra luồng checkout trong `test_seller_inventory_qa05.py` và kiểm thử Playwright Seller ở 390/1440 px nằm trong workflow hiện hữu.

### BL-042 · P1 · Giữ/nhả tồn lấy bản ORM cũ dù đã khóa dòng

Trên PostgreSQL disposable, phiên đặt đơn đọc lô còn 2 trước khi phiên kiểm kê giảm xuống 1. Khóa dòng lấy được bản mới nhưng ORM giữ thực thể đã nạp. Giữ 1 để lại tồn 1 thay vì 0. Làm mới biến thể/lô khi khóa và flush số lượng vừa hoàn trước khi xử lý dòng tiếp theo. Probe PostgreSQL kiểm giữ còn 0, kiểm kê tăng 4 rồi nhả 1 thành 5, và nhả tồn trực tiếp sau lượt giữ của phiên khác.

### BL-043 · P1 · GPS vẫn ghi khi tài xế ngoại tuyến

Baseline b1428db nhận vị trí qua API sau khi tài xế chuyển OFFLINE. Backend Commercial kiểm AVAILABLE/BUSY sau khi khóa và làm mới hồ sơ. Chặn hồ sơ SUSPENDED và payload OFFLINE kèm tọa độ. Hồi quy SQLite và probe PostgreSQL kiểm hồ sơ đã đọc trước khi phiên khác chuyển OFFLINE, vị trí và thời điểm cập nhật không đổi.

### BL-044 · P1 · Bản ORM cũ trong khóa giao nhận và dữ liệu người nhận sau khi chuyến đóng

Khóa đọc DeliveryJob và DriverProfile làm mới trạng thái khi có khả năng nạp trước. Giữ thứ tự khóa của đơn, chuyến và tài xế ở các luồng hiện có. Không ghi đè hồ sơ đã khóa khi xử lý hết hạn. API Driver ẩn tên, số điện thoại, địa chỉ và tọa độ người nhận sau khi chuyến đóng, đồng thời giữ mã đơn, phí, COD và hồ sơ đối soát. Probe PostgreSQL kiểm hai chuyến Standard hoàn tất cùng lúc, hai khoản thu nhập, COD còn PENDING, không tạo credit ví, cùng các cặp tranh chấp nhận/hết hạn và giao thành công/báo lỗi.

### BL-045 · P1 · Tệp ảnh và trạng thái chuyến có thể không nhất quán

Khóa cùng dòng chuyến khi upload/xóa và khi chuyển trạng thái. Xóa metadata thành công rồi mới dọn tệp trong đúng thư mục. Dọn tệp nếu ghi metadata thất bại trước COMMIT và giữ tệp để đối soát khi kết quả COMMIT chưa rõ. Commercial giữ trần 5 ảnh đã ghi trong ý định UI cũ, áp dụng mỗi giai đoạn của lần giao hiện tại. Trả lại cùng ảnh theo mã gửi idempotent. Ảnh mất tệp hoặc sai kích thước không đủ điều kiện làm chứng từ. Probe PostgreSQL kiểm replay, vượt trần, quyền người khác, GPS, OTP sai/hết hạn, xóa đối đầu hoàn tất và ảnh của chuyến đã đóng.

### BL-046 · P2 · Cấp tài khoản Driver chấp nhận mật khẩu vượt phạm vi bcrypt

Baseline nhận mật khẩu dài hơn 72 byte UTF-8. Backend từ chối trước khi băm và UI kiểm cùng điều kiện. Bảo toàn quy tắc cấp mới tối thiểu 8 ký tự cho Driver và luồng đăng nhập lịch sử. Sửa tên trường biển số từ license_plate thành vehicle_number. Kiểm dữ liệu fixture cho thấy không tạo User/DriverProfile khi mật khẩu sai.

### BL-047 · P2 · Lỗi đọc thu nhập chặn công việc và thao tác chưa rõ kết quả có thể được gửi lại

Driver hiển thị từng luồng đọc độc lập, ngăn polling lặp và phản hồi cũ ghi đè, yêu cầu đọc lại khi kết quả thao tác chưa rõ. Nút hoàn tất cần GPS hợp lệ cùng OTP và ảnh. Hộp thoại sự cố phân biệt đã ghi nhận nhưng refresh lỗi với chưa rõ kết quả. Playwright kiểm API thu nhập 503, ảnh vượt giới hạn, GPS ngoài vùng và mất phản hồi hoàn tất ở 390/1440 px. Bằng chứng trên fixture, tự rà soát.

### QA-07 · Admin, rút tiền và đối soát · TEST từ c6f947f

| ID | Mức | Bằng chứng trước sửa | Bản sửa và kiểm chứng |
|---|---|---|---|
| BL-048 | P1 | Chromium mở được tài khoản Seller ở PROCESSING nhưng hết thời gian chờ trường Thao tác. Quyền xem tài khoản đã che cả form chi. | API trả riêng quyền kết thúc thủ công và quyền xem. Kiểm Seller/Driver, Single Admin và người xử lý khác trong chế độ nhiều Admin. |
| BL-049 | P1 | Khóa lập yêu cầu rút chỉ nằm trong component. Reload làm mất khóa. Lập hồ sơ đối soát và nạp ví Seller cấp khóa mới mỗi lần bấm. | Lưu ý định theo tài khoản và nghiệp vụ, khóa thao tác giữa các tab, giữ khóa khi kết quả chưa rõ. Lưu mã tham chiếu ngân hàng nội bộ cho phục hồi rút tiền. PostgreSQL kiểm hai kết nối, một khoản giữ 500.000đ, một bút toán chi. |
| BL-050 | P0 | Khi provider nhận lệnh nhưng mất phản hồi, hàm tại baseline không lưu sự kiện gửi. Ca cạnh tranh trên PostgreSQL thất bại ở điều kiện chỉ gọi provider một lần. | Commit PAYOS_INTENT trước cuộc gọi. Khóa chi thủ công lẫn gửi mới. Đối soát chỉ đọc provider bằng mã lệnh, kiểm đúng lệnh, số tiền và người nhận. Fixture mất phản hồi giữ đủ tiền cho đến khi xác minh. |
| BL-051 | P1 | Unit test nhận HTTP 200 khi thay khóa yêu cầu nhưng giữ nguyên xác nhận thao tác. | Xác nhận 90 giây gắn thêm khóa yêu cầu. Test kiểm đúng khóa, sai khóa, khác nội dung, phiên và quyền. |
| BL-052 | P1 | UI chỉ lấy trang đầu của danh sách 100. Driver API thiếu offset. Hàng đợi có thể mất hồ sơ khỏi màn hình. | Đọc tiếp bằng offset. Kiểm 101 tài khoản trong PostgreSQL và chứng từ quyết toán thứ 101 trên Chromium. Công nợ lỗi tải được hiển thị riêng. |
| BL-053 | P1 | Hàm khóa kiện dùng lại Order, SellerOrder và quan hệ đã nạp trong phiên. | Đọc lại đơn, giao dịch thanh toán, kiện, giao hàng và chuyến sau khóa đơn. Hai phiên PostgreSQL kiểm trạng thái đã được commit. |
| BL-054 | P1 | Bằng chứng hoàn payOS được ghi trực tiếp vào tên cuối, replay chỉ kiểm file tồn tại. | Ghi file tạm, đồng bộ, công bố nguyên tử và kiểm SHA-256 khi đọc hoặc replay. Test lỗi lưu ảnh, rollback, file hỏng và bảo toàn chứng từ cũ. |
| BL-055 | P1 | PostgreSQL cho phép dùng lại mã chuyển khoản rút Seller cho hoàn ứng COD. Hai phân hệ dùng hai miền khóa khác nhau. | Đối soát mã giao dịch chung dưới một khóa cho rút tiền Seller/Driver, hoàn ứng và hồ sơ tài chính. Test dùng mã đã chi và yêu cầu HTTP 409. |

Bằng chứng gồm `test_single_admin_finance.py`, `test_seller_finance_calendar.py`, `finance_qa07_fixture.py`, `finance-qa07.mjs` và `finance-qa07-postgres.mjs`. Tự review trên fixture. CI là nguồn kết quả theo SHA. Provider chưa cung cấp mã tra cứu hoặc mã vượt 100 ký tự cần tiếp tục giữ tiền để đối soát. Hồ sơ PROCESSING có từ trước bản sửa cần Owner so với sao kê trước khi chọn kênh chi. File hoàn chỉnh còn lại khi mất xác nhận COMMIT cần đối soát với hồ sơ trước khi xử lý.

## QA-08 · Tin nhắn, báo giá, theo dõi đơn và điều hướng

- **BL-056 · P1.** Form dùng prompt và xóa ký tự nên làm đổi giá nhập. API baseline nhận `12.5`, `1e6` và giá vượt cột. Form mới giữ nguyên chuỗi nhập và Backend Commercial chỉ nhận VND nguyên trong giới hạn lưu trữ. TEST `test_messaging_qa08.py` kiểm các ca âm, lẻ, dạng khoa học, chữ và vượt giới hạn.
- **BL-057 · P1.** Chấp nhận báo giá tạo dòng giỏ nhưng trả ID rỗng, bỏ qua tồn kho và vào checkout toàn giỏ. Lưu biên nhận có ID dòng trong tin nhắn hệ thống cùng transaction. Kiểm lại quyền, shop, biến thể, phụ kiện, số lượng cộng dồn và giới hạn tiền. Replay trả lại đúng dòng còn tồn tại. Checkout chặn nếu phí phụ kiện làm đổi giá trọn gói đã xác nhận.
- **BL-058 · P1.** Phản hồi gửi hoặc đọc từ hội thoại cũ dùng chung state với hội thoại hiện tại. Phân phạm vi yêu cầu, bản nháp và sản phẩm ghim theo hội thoại. Hủy lượt đọc cũ, tuần tự hóa polling và giữ vị trí khi người dùng đọc lịch sử.
- **BL-059 · P1.** API đơn phục hồi nhưng lỗi cũ còn chặn màn hình. Tách tải ban đầu, lỗi quyền và trạng thái cũ. Polling, WebSocket và nút tải lại dùng cùng luồng đọc. Ảnh bằng chứng chỉ xuất hiện ở kiện có đúng mã chuyến giao.
- **BL-060 · P2.** Lỗi một API xóa thông báo từ lần đọc trước và đơn đã đóng bị lọc khỏi chuông. Giữ snapshot từng nguồn, báo dữ liệu chưa cập nhật, thêm trạng thái đóng có sẵn từ API và đưa tin nhắn vào đúng hội thoại. Danh sách mở bằng nút và có Escape trả focus.
- **BL-061 · P2.** Chromium 320px tái hiện danh sách hội thoại bị ẩn hoàn toàn vì CSS mobile. CSS mobile cũng ẩn chuông vì selector áp dụng cho nút con đầu tiên. Bố cục mới giữ danh sách cuộn được và đưa chuông trở lại header. Đường dẫn thiếu có trang 404 và nút về workspace theo vai trò. ToastHost xuất hiện cả trong giao diện quản trị.

Hồi quy QA-06 trên QA-08 tái hiện fixture nhận chuyến trả một lượt đọc `DRIVER_ASSIGNED` khi worker bỏ qua khóa bằng `SKIP LOCKED` và transaction nhận chuyến chưa commit. Fixture xác minh lại sau khi cả hai transaction kết thúc, kiểm người được gán và chuỗi sự kiện của đúng một bên thắng.

## QA-09 · CRM, MIS, DSS và trợ lý AI

- **BL-062 · P1.** Báo cáo CRM gán khách mua trước kỳ vào nhóm chưa từng mua và tính `rfm_available` theo trang. Tách lịch sử khỏi kỳ thanh toán, đánh giá theo một thời điểm trong mỗi snapshot và giữ trạng thái RFM khi đổi trang. Seller chỉ có khách thuộc phạm vi Seller.
- **BL-063 · P1.** Seller CRM dùng trạng thái toàn đơn để chọn kiện và số hoàn thiếu hồ sơ hiện thành 0. Dùng kiện đã giao trong phạm vi Seller, gộp mỗi đơn một lần. Loại kiện được chứng minh đã hoàn đủ tiền hàng khỏi số giao dịch Seller. Giữ `null` cho khoản hoàn một phần chưa có hồ sơ và ghi độ bao phủ. Kiểm riêng số hoàn cho khách và phần Seller chịu.
- **BL-064 · P1.** Ticket lưu nội dung rỗng sau trim và có thể ghi hai lần khi mất phản hồi. Dùng khóa gửi theo actor, nghiệp vụ và nội dung qua lịch sử ticket, serialization trên PostgreSQL và phân trang có thứ tự ổn định. Quy trình lưu bằng chứng trên schema hiện có. UI lưu mã và dấu vân tay, nội dung hỗ trợ vẫn ở form.
- **BL-065 · P1.** Preview POTENTIAL không có khách vì nguồn chỉ chứa giao dịch hợp lệ. Cùng điều kiện có/chưa có mua hợp lệ theo phạm vi voucher. Preview đọc lựa chọn consent mới nhất, kể cả đã rút lại. Đếm đối tượng và consent; trạng thái duyệt chỉ nói về cấu hình.
- **BL-066 · P1.** MIS đọc nhiều truy vấn ở các snapshot khác nhau, gán lại nhãn TEST nếu gặp trên LIVE và biểu đồ gộp ô thiếu số với 0. Dùng snapshot PostgreSQL read-only, giữ nguồn gốc, hiển thị số âm, 0 và dữ liệu thiếu riêng. CSV có thời điểm sinh báo cáo trong header. Cảnh báo ghi rõ phạm vi lọc, số dư hiện tại giữ nghĩa riêng.
- **BL-067 · P1.** KPI AI 7 ngày dựa ngày tạo đơn và dùng cả khách chưa đủ theo dõi. Tính theo ngày ghi nhận thanh toán, cận trên nửa mở, khách duy nhất trong mẫu đủ 7 ngày. Fixture PostgreSQL có 3 khách tư vấn, 2 đủ theo dõi, 1 có thanh toán đúng cửa sổ. Chỉ số quan sát.
- **BL-068 · P1.** CRM ghép kết quả ticket và khách hàng nên lỗi ticket che danh sách khách, đáp ứng lọc đến muộn có thể ghi đè. Hai lượt tải có trạng thái/lỗi riêng và bộ lọc mới chỉ hiện snapshot tương ứng. Chromium giữ đúng danh sách mới khi đáp ứng cũ đến sau.
- **BL-069 · P1.** Trợ lý có thể ghi đáp ứng phiên cũ vào màn hình và lịch sử sau khi mở hội thoại mới. Hủy request, xác minh phiên trước khi cập nhật và giữ lịch sử Commercial theo tài khoản. Kiểm mock fallback, ảnh lỗi và ràng buộc catalog đã có. Provider thật chưa xác minh trong QA-09.

- **BL-070 · P2.** Ảnh Chromium 390px tái hiện tiêu đề và nút xuất CSV đè bộ lọc vì kế thừa chiều cao và sticky của header chung. Reset CSS cục bộ, kiểm nút nằm phía trên bộ lọc. Kỳ mặc định CRM gồm cả ngày hiện tại theo giờ Việt Nam.

Đối chiếu fixture hai shop trong `test_financial_mis_reconciles_settled_shop_rows_and_enforces_seller_scope`. Giá trị kỳ vọng/đo được lần lượt là 1/1 đơn, 2/2 kiện, GMV và AOV 150.000/150.000đ, thanh toán và thu ngoài ví 163.500/163.500đ, hoàn khách 12.000/12.000đ, phí giao ghi nhận 15.000/15.000đ, chi giao xác minh 7.000/7.000đ, Seller đã quyết toán 95.000/95.000đ, hoa hồng đã quyết toán 5.000/5.000đ, lãi gộp 8.000/8.000đ trước và 5.500/5.500đ sau điều chỉnh, SLA 1/2. Kiểm cộng CSV, chuỗi ngày và nhóm shop theo cùng fixture. 1 sản phẩm bán được xác minh; kiện hoàn một phần thiếu số lượng được đưa vào cờ cần kiểm tra.

Harness TEST đóng transaction đọc danh tính trên connection checkout trước khi SQLAlchemy thiết lập isolation. Kiểm bảo vệ danh tính khi checkout và trước bước ghi vẫn chạy. Scan giữ ngoại lệ đúng dấu vân tay lịch sử của mã fixture ticket; fixture mới sinh khóa lúc chạy.

Nguồn bằng chứng bổ sung gồm `test_crm_mis_qa09.py`, `test_crm_ai_postgres.py` và `crm-mis-ai-qa09.mjs`. Báo cáo kỳ dùng trạng thái hiện tại. Snapshot lịch sử as-of, quy tắc tiền giao trong chi tiêu Seller CRM và đối soát toàn bộ tổ hợp voucher/loyalty/giá vốn cần nghiệm thu riêng. Đợt này tự rà soát và dùng provider mock/quy tắc.

## QA-10 · Bảo mật, hiệu năng, SEO và accessibility

- **BL-071 · P1.** Các endpoint dùng `File(...)` nhận multipart trước bước kiểm giới hạn của endpoint. Commercial kiểm kích thước khai báo và tổng byte khi đọc stream, theo mức ảnh/video/COD/AI hiện có và phần bao biểu mẫu. Caddy có giới hạn ngoài 32 MiB cho các đường tải lên. Review giữ parser giới hạn riêng và chứng từ tiếp tục đi qua API có quyền.
- **BL-072 · P1.** Phản hồi 422 Commercial ngoài các đường xác thực/tài chính có thể chứa input bị từ chối. Trả chẩn đoán cố định ở các đường này và giữ cấu trúc lỗi form xác thực đã chuẩn hóa. Caddy lọc thêm header phiên và xác thực tài chính khi ghi log.
- **BL-073 · P2.** Tìm kiếm từ khóa nạp toàn bộ biến thể, phụ kiện và lô tồn trước khi lọc. Commercial đọc cột tìm kiếm theo lô rồi tải quan hệ của mã hàng khớp. So sánh JSON, số truy vấn và thời gian trên PostgreSQL 16 ở 1.000/10.000 sản phẩm. Danh mục toàn phần vẫn theo hợp đồng cũ.
- **BL-074 · P2.** Lockfile chứa React Router 7.18.4, thuộc phạm vi hai advisory high của Framework/SSR. Bề mặt hiện tại là SPA BrowserRouter. Khóa bản vá tối thiểu 7.18.5 và quét lại npm. Báo cáo Python trong image ghi nhận các advisory của pip 25.0.1. Khóa bản đã vá pip 26.2 trong build Docker.
- **BL-075 · P2.** Caddy trả HTTP 200 cho đường SPA không đăng ký. Commercial trả 404 với trang React cho URL lạ, đặt noindex mặc định, cho phép bật canonical/index riêng trang chủ trên host chính thức. Giữ favicon và tài nguyên giao diện Google ở URL tĩnh. Test kiểm cả mã HTTP và kiểu nội dung. Sitemap và HTTP status theo dữ liệu sản phẩm/shop đã ẩn còn mở.
- **BL-076 · P2.** Bổ sung liên kết bỏ qua điều hướng trong bốn workspace Commercial và tách tải các trang giao dịch ít dùng khỏi bundle vào trang. Kiểm Tab và Enter sau khi nội dung nghiệp vụ đã tải ở 320/390/1440. Fixture Admin dùng cấu trúc báo cáo MIS hợp lệ để chạy qua màn hình thực tế.

Quét thăm dò axe-core 4.14.1 trên Vite production build với API fixture ở 320/390/1440 px ghi nhận vấn đề tương phản ở trang chủ, Seller và Driver, cùng thứ bậc tiêu đề ở trang chủ và cảnh báo landmark/region trên một số màn hình. Chưa đối chiếu thủ công từng node.

Bằng chứng theo SHA được lưu trong CI. Rà phòng thủ và fixture bởi Codex, không có kiểm toán độc lập. Cấu hình hạn mức tài khoản WebSocket, chuyển container sang UID không phải root và CSP tích hợp provider cần xác nhận vận hành trước khi thay đổi. Phạm vi WCAG, CTA, LCP/CLS và ma trận phân quyền đầy đủ còn chờ kiểm.

## QA-11 · Nghiệm thu tích hợp

- **BL-077 · P2.** Axe-core 4.14.1 trên Chromium tái hiện chữ phụ khó đọc ở trang chủ, tab Seller, cảnh báo GPS và thẻ Driver. Trang chủ nhảy từ H1 sang H3. Hai điều hướng Driver trùng tên và topbar workspace ở ngoài landmark. Commercial nâng tương phản theo vùng, trả cấp H2 cho nhóm tính năng, gán banner cho topbar và đặt tên riêng cho điều hướng tài khoản. E2E kiểm heading, landmark và Tab/Enter đúng thứ tự. Phạm vi quét 320, 390, 1440 px với fixture. Xem [hồ sơ nghiệm thu](docs/FINAL_SYSTEM_ACCEPTANCE.md).

## Final RC · Cổng phát hành TEST

- **BL-078 · P1.** Quy trình QA-11 lưu JSON npm và exit code pip-audit, nhưng job vẫn có thể xanh khi có kết quả chặn hoặc không có báo cáo. Nhánh Final RC bắt buộc phân biệt PASS, FINDINGS và NOT_CHECKED, kèm báo cáo OS cho đúng hai image. Gate chặn npm High/Critical, mọi finding Python chưa có mức độ, và OS High/Critical/Unknown. Trivy được xác minh checksum và gate kiểm tuổi cơ sở dữ liệu. Không mở rộng ngoại lệ Gitleaks. Test policy kiểm báo cáo thiếu, sai digest và có finding.
- **BL-079 · P2.** Benchmark 10.000 sản phẩm QA-11 ghi 8,25 MB JSON từ API danh mục. Commercial trả mặc định 24 và tối đa 100 sản phẩm cho danh sách. Query chọn ID sau điều kiện giá còn bán, đánh giá, từ khóa và phạm vi, rồi mới tải quan hệ của trang. Search dùng URL và trạng thái còn trang. Shop giữ một danh sách ghim riêng có giới hạn. Bộ gọi Python nội bộ hiện có và chế độ Academic giữ hợp đồng cũ.
- **BL-080 · P1.** Bản build Backend CI dùng cờ vá khác default; cùng SHA có thể chạy runtime khác image đã quét. Tái hiện bằng cấu hình Dockerfile và workflow trên `3d28608`, với kết quả Trivy 53 High và 9 Unknown. Chọn image Commercial chuyên biệt, chốt phiên bản Alpine và digest base, dùng cùng Docker Engine ID cho test, migrator và scan. Gate không đổi. Preflight image đạt 0 High/Critical/Unknown sau bản vá Kerberos, OpenSSL và BusyBox. Ma trận ticket/AI bổ sung regression trên dữ liệu TEST, chưa phát hiện bypass từ các API và UI đã kiểm. [Hồ sơ và advisory](docs/FINAL_SYSTEM_ACCEPTANCE.md#rc-security-remediation)

## Phạm vi theo dõi

- [ ] Tiền và thanh toán: đơn 0đ, biên làm tròn và phân bổ phần dư theo thuộc tính, chồng ưu đãi, thanh toán thiếu/thừa, replay và sự kiện sai thứ tự.
- [ ] Voucher và loyalty: dòng/shop/sản phẩm/RFM, tài trợ, ngân sách, quota, hết hạn, nhiều lần hoàn và điểm đã tiêu, khóa đồng thời và rollback.
- [ ] Hoàn tiền và tồn kho: nhiều shop, giới hạn theo số thực trả, reservation hết hạn, overselling, FEFO/FIFO, hàng trả/hỏng và sự kiện lặp.
- [ ] COD, hoàn ứng, công nợ, rút tiền, quyết toán và trạng thái đơn: quyền, số tiền, bằng chứng, idempotency và transaction.
- [ ] Quyền và báo cáo: IDOR, cách ly shop, session, CSV injection, doanh thu, giá vốn, lợi nhuận, RFM và MIS.

## PREP-03B — Điều khoản Commercial v2

- **BL-081 · P2 · TESTED LOCAL/TEST.** Hai bản v1 chỉ nêu OpenStreetMap, trong khi bundle Commercial cấu hình VIETMAP làm lớp chính và có OpenFreeMap dự phòng. Lớp dự phòng cũng có thể thiếu ghi công khi style thiếu metadata và Leaflet giữ ghi công của lớp đã gỡ. Hai bản v2 dùng chung nội dung đã duyệt về lớp bản đồ, dữ liệu kỹ thuật và GPS tùy chọn. Giữ nội dung riêng về địa chỉ, tuyến giao, chứng từ và lưu giữ. Lượt tự kiểm Chromium chạy mặc định, cấu hình VIETMAP và fallback bằng mock. Fixture fallback thiếu metadata thất bại ở baseline 4a0bd46, đạt ở ứng viên với ghi công OpenFreeMap, OpenMapTiles và OpenStreetMap. Từ chối GPS không phát sinh reverse lookup. Ghim thủ công gọi một request reverse qua API. Attribution provider trên mạng thật **NOT_CHECKED**. [Bản lưu v1](docs/COMMERCIAL_TERMS_V1.md) · [Browser regression](frontend/e2e/commercial-map-disclosure.mjs)
- Chốt phiên bản tài liệu hiển thị ở biểu mẫu và xác nhận lại tại Backend. Fixture biểu mẫu cũ chỉ gửi phiên bản lấy từ API được baseline nhận qua email và Google. Ứng viên từ chối trước gửi OTP hoặc tạo OAuth state. OTP/OAuth v1 đang dở yêu cầu bắt đầu lại với v2. Hồ sơ Seller/Driver v1 chờ duyệt và chấp thuận của người dùng Google hiện hữu được giữ trong test. [Hồi quy onboarding](backend/tests/test_commercial_onboarding_catalog.py)

- **BL-082 · P1.** Trên RC 57ef39d, worker thử lại offer hết hạn, còn luồng nhận cuốc dựa vào trạng thái phân công mà không kiểm cutoff theo SLA. Ứng viên TEST áp dụng cutoff cho checkout Commercial mới có cấu hình bắt đầu và dấu hiệu ghi tại checkout. COD chưa thu tái sử dụng hủy theo kiện. Wallet yêu cầu bút toán thanh toán khớp trước hoàn. Tiền thu, ứng COD hoặc trạng thái chưa xác định được giữ lại cho đối soát. Quy trình không phê duyệt hoặc chi trả payOS từ worker. Hồi quy [PostgreSQL và chính sách](backend/tests/test_dispatch_cutoff.py).
- **BL-083 · P1 · TESTED LOCAL/TEST.** Sau khi dừng điều phối để đối soát, trạng thái hoàn một phần ở đơn cha có thể làm giao diện báo đã hoàn cho kiện khác. Regression tái hiện trên `125266c`. Giao diện chỉ hiện đã hoàn sau sự kiện của chính kiện, ghi khi nghiệp vụ hoàn đã đối soát và hủy kiện. Kiểm cả trạng thái chuyến EXPIRED được giữ lại.

- **BL-084 · P1 · TESTED LOCAL/TEST.** Một yêu cầu đã bị từ chối có thể chặn tạo công việc đối soát khi worker dừng giao. Regression tái hiện trên `125266c`. Worker bỏ qua yêu cầu đã từ chối khi kiểm tra trùng, giữ yêu cầu còn hiệu lực và hồ sơ hoàn đang chờ. Fixture payOS cũ và mới có hồ sơ chờ đều không phát sinh bản ghi tài chính trùng. [Hồi quy cutoff PostgreSQL 16](backend/tests/test_dispatch_cutoff.py)

- **BL-085 · P1 · TESTED LOCAL/TEST.** Sau cutoff, trạng thái thanh toán payOS của kiện đã có tài xế nhận vẫn bị gắn cờ chờ đối soát. Regression tái hiện trên `fd0bc15`. Cutoff đóng điều phối cho kiện còn chờ nhận hoặc đã bị dừng, giữ trạng thái thanh toán hợp lệ của kiện đã nhận. [Hồi quy](backend/tests/test_dispatch_cutoff.py)

- **BL-086 · P0 · TESTED LOCAL/TEST.** Trên RC 185f9ed, tắt checkout và provider vẫn để API rút tiền, quyết toán, hoàn tiền và worker dùng được khi hai cờ tài chính bật. Recovery chặn cả đăng nhập và dashboard. Cờ Demo Read-Only kiểm HTTP và WebSocket tại Backend, trả 503 có Retry-After cho callback và tạm dừng worker/retention. PostgreSQL bảo vệ truy vấn đọc. API ví và shop không khởi tạo hoặc sửa dữ liệu khi đọc trong demo. Đăng nhập mật khẩu và đăng xuất vẫn ghi phiên, rate limit vẫn ghi bộ đếm bảo mật. Giữ RBAC, guard #6 và 28 SQL. [Kiểm thử Backend](backend/tests/test_commercial_demo_read_only.py) · [Hồi quy trình duyệt](frontend/e2e/commercial-release.mjs)

## Defense hardening — LOCAL/TEST

- **BL-087 · P1.** Trên e688721, payOS dùng cùng nội dung cố định cho nhiều khoản thu. Wire test dự kiến mã riêng và nhận AIFLOWER. Mã AFD/AFV/AFS lấy từ sequence chung, ánh xạ một-một trong miền 36⁶ reference và từ chối vượt miền trước khi gọi provider. Giữ link/QR đã cấp và bằng chứng xác minh hiện có. Tra cứu Admin tài chính chỉ trả projection đã che thông tin. Hồi quy PostgreSQL tạo hai attempt đơn, hai khoản nạp khách và một khoản nạp Seller cùng số tiền, kiểm callback đảo thứ tự, replay, xung đột tham chiếu ngân hàng, ledger và số dư. [Test payOS](backend/tests/test_payos_checkout.py)
  - **Chốt truy vết từ 382cb4f.** Regression ban đầu báo thiếu `flower_account` ở kết quả tìm kiếm. Chủ tài khoản lấy từ chủ đơn hoặc chủ ví, gồm User ID, tên hiển thị hợp lệ, vai trò và mã hồ sơ. Kết quả tra theo mã ngân hàng hiển thị phần cuối của đúng chứng từ đã tìm. Nội dung VietQR được đọc từ QR rồi giới hạn theo định dạng của sàn, tách riêng với mã nội bộ suy ra từ reference. Danh tính người chuyển khoản chưa được xác minh từ kết quả này. PostgreSQL kiểm hai chủ ví cùng số tiền, đơn và ví Seller cấp đồng thời, callback đảo thứ tự, VietQR legacy, che tên cũ không hợp lệ và từ chối bốn nhóm tài khoản ngoài Financial Admin. Browser kiểm nhãn và liên kết đến hồ sơ nạp ví đang hiển thị. Kiểm lại fixture chat dạng số, chữ và pha trộn. Bộ lọc áp dụng cho văn bản, tối đa 10 tin của cùng người gửi và cuộc trò chuyện trong 2 phút.
- **BL-088 · P1.** Bộ lọc substring chặn “hoa ngọc lan” và bỏ lọt số điện thoại viết bằng chữ hoặc email viết biến dạng. Chuẩn hóa tập trung ở Backend, áp dụng cho tin nhắn và ghi chú chia sẻ/báo giá. Kiểm tối đa 10 tin của cùng người gửi trong cùng cuộc trò chuyện, trong 2 phút. Khóa conversation trước tra lịch sử và lưu. Fixture API xác nhận tin từ chối không được lưu, khác người gửi không bị ghép. PostgreSQL xác nhận hai đoạn gửi đồng thời chỉ lưu một đoạn. Trình duyệt dùng thông báo Backend và giữ bản nháp. [Test API](backend/tests/test_defense_hardening.py) · [Hồi quy PostgreSQL](backend/tests/integration/test_messaging_postgres.py)
- **BL-089 · P2.** Pydantic tự đổi epoch 1893456000 thành 2030-01-01 trên ngày giao và hạn lô. Các schema ghi checkout, tồn kho và voucher dùng định dạng lịch ISO cho request. Các schema đọc giữ nguyên. Hồi quy kiểm chuỗi epoch, số, kiểu sai, ngày không tồn tại, ngày ISO và thời điểm ISO có offset. [Test ngày](backend/tests/test_defense_hardening.py)
- **BL-090 · P2.** Đường đăng ký tài khoản thụ hưởng chấp nhận tên chỉ có dấu chấm và từ chối tên tiếng Việt Unicode phân rã. Chuẩn hóa NFC, yêu cầu có chữ cái, từ chối ký tự điều khiển và thêm kiểm tra ở trường nhập. Giữ khả năng đối chiếu hồ sơ đã lưu. [Test thụ hưởng](backend/tests/test_defense_hardening.py)
- **Giới hạn.** Tự rà theo diff và rào quyền. Kiểm tra chat dạng văn bản. Tên shop, mô tả, đánh giá, ảnh và QR người dùng có thể chứa thông tin ngoài sàn. Chưa đưa các bề mặt này vào bộ lọc hoặc nghiệm thu OCR. Mẫu QR và sao kê của tài khoản ngân hàng Commercial chưa được đối chiếu trong TEST.

## W02 · Chính sách ví

### BL-091 · P1 · Trần nạp cố định và không tách exposure

W01 xác nhận validation, bộ kiểm nạp và CHECK đều chặn ở 1.000.000đ. W02 đưa trần nghiệp vụ vào rule version có bốn lớp và tách quota khỏi cap checkout pilot. PostgreSQL TEST và browser fixture chấp nhận 1.400.000đ/1.500.000đ trong policy, chặn sai kiểu, vượt trần và thiếu lớp. Migration TEST riêng giữ nguyên SQL lịch sử.

### BL-092 · P1 · Khoản Seller tự nạp nằm trong khả dụng để rút

Công thức cũ cộng khoản nạp vào cùng thu nhập quyết toán. W02 tách nhóm vốn nạp, chỉ tính doanh thu chưa chi vào số có thể rút và đánh dấu lịch sử thiếu snapshot. Fixture nạp Seller 1.600.000đ, doanh thu khả dụng 0đ, yêu cầu rút bị từ chối, audit kiểm được dòng nạp được ký khớp receipt.

### BL-093 · P1 · Ghi có khoản nạp đến muộn hoặc không còn đủ điều kiện

Nhánh PAID trước W02 ghi có khi link hết hạn nếu chưa có REVIEW, không tái kiểm policy sau khóa ví hoặc đổi trần. Trên TEST, W02 lưu receipt một lần và đưa tiền vào REVIEW. Đã kiểm khóa ví, giảm trần và hết hạn, callback trùng, sai tiền, reference dùng cho intent khác, tắt tạo mà vẫn nhận tiền hợp lệ. Chưa có quy trình thực thi hoàn khoản REVIEW ra ngân hàng.

Đích kiểm là PostgreSQL disposable và provider mock. Xem [báo cáo W02](docs/W02_PAYMENT_POLICY.md). Toàn bộ CI và Commercial RC chưa chạy lại trên nhánh W02.

## W03 · Ledger và hoàn tiền

### BL-094 · P1 · Callback có chữ ký đến trước khi lưu link thiếu dấu vết đối soát

W02 trả 503 khi link chưa bind, không giữ quan sát ngân hàng. W03 lưu inbox đã xác minh chữ ký và các định danh tối thiểu, duy trì retry và chỉ chuyển sang receipt khi bind khớp. TEST giả lập timeout, chữ ký sai, hai callback tới sớm và một lượt truy lại. Hai lần tới sớm tạo một inbox, receipt thay thế nghĩa vụ inbox đúng một lần.

### BL-095 · P1 · Hoàn qua nhiều kênh cần trần thực trả chung

W03 bổ sung consent gắn hồ sơ, kiểm nguồn thực nhận và loại bút toán hoàn qua ví khỏi tổng hoàn ngoài. TEST hoàn PAYOS sang ví và phần còn lại về nguồn, hoàn hai kiện đồng thời, chống trả lại cùng tham chiếu và giữ PENDING khi ví bị khóa. Chỉ thay đổi ở đích TEST. Xem [báo cáo W03](docs/W03_BACKEND_LEDGER.md).

## W04 · Tích hợp ví và hoàn theo nguồn

### BL-096 · P1 · Hủy trả trước bị chặn với đơn nhiều kiện

Ca WALLET hai kiện chưa phân công nhận 409 trước bản sửa vì guard giới hạn đơn một kiện. Luồng W04 kiểm quyền hủy từng kiện và sử dụng lại trần hoàn cùng các khoản giữ của toàn đơn. Sau sửa PostgreSQL chấp nhận hủy hai kiện lần lượt, giữ kiện thứ hai ở CONFIRMED khi hủy kiện đầu và ghi đúng 100.000đ hoàn theo hai bút toán. Luồng giao lại và guard ngoài W04 giữ nguyên.

### BL-097 · P1 · Khách đủ điều kiện không thể nạp lần đầu

Playwright với API trả id null, available true và hạn mức hợp lệ không thấy nút nạp. UI W04 phân biệt ví chưa khởi tạo và ví đã khóa, dùng chính sách từ API và gửi đúng một yêu cầu mock 1.500.000đ. Khi Demo bật hoặc Backend từ chối, thao tác vẫn bị chặn. Hồi quy Demo cũ trên 567b78d cũng từng mong GET tạo ví. Test hiện xác minh hợp đồng đọc W03 và fingerprint dữ liệu giữ nguyên cả khi tắt Demo.

### BL-098 · P1 · Deadlock khi hoàn Customer và hoàn phí Seller trên cùng kiện

PostgreSQL TEST tái hiện DeadlockDetected. Bút toán Seller chờ khóa ngoại Order trong lúc giữ khóa exposure, còn luồng Customer giữ Order và chờ exposure. Khóa Order và SellerOrder theo thứ tự chuẩn trước khóa ví/exposure. Hồi quy hai luồng cùng ghi có đúng nhóm nguồn, mỗi hồ sơ một bút toán. Đối soát COD kiểm riêng hoàn vào ví và xác nhận hoàn ngoài không cùng tiêu khoản ứng.

Xem [bằng chứng W04](docs/W04_FINANCE_UI.md). Tự phản biện trên TEST, cổng Commercial tiền thật vẫn BLOCKED.


## W04.1 · Nguồn tiền hoàn

### BL-099 · P1 · Khoản thu thêm mang chủ đơn khi chưa có bằng chứng người trả

Ở a9ebff8, nhánh xác nhận trả ngoài của W03 nhận mã giao dịch chi và ghi subject bằng Customer sở hữu đơn. Receipt thu thêm không cung cấp bằng chứng rằng Customer đó có quyền nhận khoản thừa. W04.1 yêu cầu capture gốc APPLIED độc lập, hồ sơ chứng từ người trả/quyền nhận, consent đúng chủ ví và Admin thứ hai. Đối soát PostgreSQL với hai tài khoản cho thấy chỉ ví người trả được ghi có, Payment và ví chủ đơn giữ nguyên, receipt chưa rõ chủ ở REVIEW và replay chỉ ghi một lần. [Bằng chứng W04.1](docs/W04_1_FINANCIAL_CLOSURE.md)

## W05 · Hoàn theo nguồn và nghiệm thu mất kết nối

### BL-100 · P2 · Checkout loyalty TEST thiếu snapshot phiên bản chính sách

Checkout trên PostgreSQL với cơ chế voucher và loyalty thật tính được điểm đổi nhưng lỗi khóa ngoại khi ghi khoản đổi điểm. Bước lưu snapshot chỉ chạy với cấu hình Commercial LIVE. Bản sửa lưu snapshot khi đã chọn chính sách loyalty, giữ nguyên rào chọn chính sách. Hồi quy hai Seller thực hiện checkout, hoàn từng phần rồi hoàn hết, và hủy trước giao. PostgreSQL xác nhận tiền thực trả, phân bổ hai nguồn tài trợ, điểm, quota và tồn kho. [Ca hồi quy](backend/tests/integration/finance_discount_w05_rehearsal.py)

Bằng chứng W05 chỉ dùng PostgreSQL cô lập và giấy tờ fixture. Khoản phí Driver thiếu bút toán gốc, COD thiếu quyền nhận/bàn giao và dự phòng thiếu phân bổ giữ REVIEW. [Nghiệm thu W05](docs/W05_COMMERCIAL_RC_ACCEPTANCE.md)

## W08.3 · Bảo mật và vận hành TEST

### BL-101 · P1 · TESTED · Hồ sơ REVIEW chưa có thời hạn hiệu lực

Một hồ sơ RETURN trên PostgreSQL TEST, được ghi mốc tạo cách 48 giờ từ lúc seed, vẫn chuyển từ PENDING sang RETURNED khi checker hợp lệ xác nhận bằng chứng mock. Quyết định kiểm trạng thái và quyền, chưa có TTL hoặc bước tái xác minh. Không có chuyển tiền. Cổng nghiệm thu hết hạn FAIL. Cần chính sách TTL được duyệt, giữ nghĩa vụ khi hết hạn và hồi quy timestamp, cạnh tranh, audit trước khi đóng. [W08.3](docs/W08_3_SECURITY_OPERATIONS_ACCEPTANCE.md)

### BL-102 · P1 · TESTED · Khóa intake không khóa quyết định REVIEW

Trên TEST với một hồ sơ RETURN mới, tắt `POLICY_RECONCILIATION_ENABLED` vẫn cho phép xác nhận RETURNED và ghi journal bằng chứng mock. Cờ hiện kiểm intake, API quyết định W03 dùng guard khác. Recovery đã chặn quyết định 503 và giữ nguyên snapshot trong ca kiểm riêng. Cổng vận hành tạm dừng quyết định theo nhóm FAIL. W08.4 cần tách quyền ghi nhận khoản đã nhận và quyền chốt hồ sơ, rồi kiểm cả API lẫn phục hồi. [W08.3](docs/W08_3_SECURITY_OPERATIONS_ACCEPTANCE.md)

**W08.4 · Bằng chứng sau sửa.** TTL mặc định 24 giờ và phiên bản xác minh bất biến chặn quyết định đúng mốc hết hạn, hồ sơ 48 giờ, thiếu dữ kiện hoặc phiên bản cũ. Tắt intake hoặc khóa quyết định tương ứng chặn thao tác, kể cả khi đã chuẩn bị ledger rồi khóa được tắt trước bước chốt. Snapshot ledger, số dư, receipt và audit giữ nguyên. Playwright kiểm tái xác minh và yêu cầu checker khác. [Nghiệm thu W08.4](docs/W08_4_SECURITY_REMEDIATION.md)
## W08.4.1 · Phản biện cổng REVIEW

### BL-103 · P1 · Quyết định sau khi hoán đổi người xác minh

Ràng buộc cũ so người duyệt với người lập ban đầu. Sau khi Admin khác xác minh lại, Backend so theo phiên bản mới nhưng DB vẫn có thể từ chối người duyệt độc lập, khiến hai Admin không xử lý được hồ sơ. Ràng buộc terminal và API nay đối chiếu cùng phiên bản, gồm cả quyết định từ chối. Runtime chỉ được INSERT cột lập hồ sơ để giữ PENDING làm trạng thái khởi tạo. Thu hồi quyền phê duyệt trên UI yêu cầu lựa chọn lại rõ ràng. Ca TEST hoán đổi hai người, từ chối phiên bản cũ và replay chỉ ghi kết quả một lần.

### BL-104 · P2 · Biểu mẫu giữ đúng ý định khi quyền duyệt thay đổi

Trong lần phản biện riêng W08.4.1, nhánh UI xử lý khi khóa đóng có thể tự đổi lựa chọn APPROVE sang REJECT. Bản sửa để trống lựa chọn, vô hiệu hóa gửi và yêu cầu người vận hành chọn lại. Unit test kiểm ba trường hợp có quyền duyệt, mất quyền duyệt và người dùng chọn từ chối rõ ràng. Kiểm thử tương tác Browser của thay đổi này còn chờ toolchain build cô lập phù hợp.

## W08.4.2 · Build và đối soát UI

### BL-105 · P2 · Khóa phê duyệt thay đổi khi biểu mẫu đang mở

Finance W04 chỉ đọc capability lúc tải trang. Phản hồi khóa W084 xác định không ghi dữ liệu lại bị giao diện xử lý như lỗi mạng không rõ kết quả. Giao diện đọc lại capability và hàng đợi sau lỗi xác định hoặc khi người vận hành bấm cập nhật. Một phản hồi 503 xác định của W084 trên lần gửi đầu giải phóng khóa thao tác cục bộ. Giữ idempotency của lỗi mạng chưa rõ kết quả. Playwright đã đóng khóa trong PostgreSQL sau khi mở biểu mẫu, kiểm thông báo, số dư, trạng thái lựa chọn và hồ sơ hết hạn.

### BL-106 · P2 · Cài native binding theo hệ điều hành

Cùng một lockfile có binding GNU, musl và MSVC. Bộ node_modules Windows chỉ có binding MSVC. Linux gắn thư mục đó tái hiện lỗi thiếu GNU. npm ci sạch trong từng hệ điều hành chọn đúng binding. Tài liệu hiện yêu cầu Node dòng 22, npm ci và giữ dependency directory riêng. Không đổi package hoặc lockfile.

### BL-107 · P1 · Dependency của image cục bộ

Trivy báo thư viện đi kèm pip, package Alpine của Academic và các module trong binary Caddy. Loại pip khỏi runtime Commercial, chuyển inventory sang importlib.metadata, áp bản vá Alpine cho cả hai frontend image. Giữ cổng Caddy mở tới khi có artifact quét đạt. Chi tiết và giới hạn trong báo cáo W08.4.2.

### BL-108 · P3 · Bộ đếm và nhãn lý do ở trang quản trị

Ảnh TEST trước sửa cho thấy số có hai chữ số trong sidebar bị ngắt thành hai dòng. Layout nay giữ badge nguyên chiều rộng. Nhãn lý do order-overpayment được Việt hóa. Playwright kiểm mỗi chữ số cùng một dòng ở năm viewport khi chạy bộ hồi quy.

## W08.4.3 · Container Frontend

### BL-109 · P2 · Caddy chạy bằng root theo mặc định

Cả hai image Frontend ở W08.4.2 kế thừa user root từ Caddy Official Image. Hai cổng HTTP 8080/8081 không yêu cầu quyền root. Dockerfile giữ phiên bản Caddy chính thức theo digest, tạo UID/GID 10001, cấp thư mục `/config` và `/data` cho user runtime, rồi hạ quyền trước khởi động. Cấu hình Caddy và route ứng dụng giữ nguyên. Bản hardening không cập nhật Go dependency bên trong Caddy. Kết quả chạy và blocker CVE được ghi trong báo cáo W08.4.3.

### BL-110 · P2 · CVE-2026-4738 trong dependency zlib của image

Trivy DB ngày 05/12/2026 nhận diện zlib 1.3.2-r1 ở hai image W07 và cả ba image W08.4.3 trước khi cập nhật. Alpine v3.24 xác nhận gói 1.4-r0 trong kho main. Áp ngưỡng zlib 1.4-r0 khi build Backend Commercial và hai Frontend. Kiểm theo artifact mới. Bản vá zlib độc lập với các phát hiện trong binary Caddy.

### BL-111 · P3 · Nút AI phủ lên bảng lịch sử ví ở 360px

Ảnh Customer TEST trong W08.4.3 cho thấy nút AI nổi phủ vùng mô tả của bảng lịch sử khi bảng nằm ở mép dưới viewport. Playwright không phát hiện tràn trang. Bảng vẫn cuộn ngang và người dùng có thể cuộn cả trang để đọc vùng bị che. Ghi nhận chờ Owner duyệt xử lý vị trí nút trong lượt UI. Không có thay đổi layout trong lần chứng nhận container. [W08.4.3](docs/W08_4_3_CONTAINER_SECURITY_CERTIFICATION.md)

## W08.4.4 · Launcher trợ lý AI trên Commercial

### BL-111 · Sửa nút nổi che nội dung

Commercial chuyển lối vào trợ lý sang điều hướng và trang /ai đã kiểm quyền. Tính năng lịch sử theo tài khoản, so sánh và tư vấn giữ nguyên. Khi rời trang, yêu cầu đang xử lý được hủy và bản nháp chưa gửi kết thúc cùng màn hình. Lượt thử kiểm vùng ví, các trang Customer, điều hướng bằng phím, chiều ngang và viewport ngắn.

### BL-112 · P3 · Landmark main lồng trong trang AI

Trang AI đầy đủ có hai landmark main lồng nhau. Dùng section có nhãn cho vùng chat và giữ một main cấp trang. Lượt nghiệm thu đối chiếu focus tiêu đề, nhãn ô nhập và điều hướng ở viewport hẹp.

### BL-113 · P1 · CA bị ảnh hưởng trong pip bootstrap

Exact image W07 có emSign ECC Root CA - G3 trong certifi đi kèm pip và không có CA đó trong Alpine bundle của Python SSL. App dùng urllib.request. Cài dependency trong build dùng pip và có thể nạp CA bundled. W07 hotfix/W08 candidate ghim wheel pip 26.3 bằng SHA-256, bootstrap chỉ với Alpine CA, rồi gỡ pip khỏi runtime. Không có bằng chứng kết nối LIVE bị ảnh hưởng. [Đánh giá W07](docs/W07_SECURITY_HOTFIX_ASSESSMENT.md)

### BL-114 · P3 · Tải lại liên tiếp khi probe phiên đang chạy trên TEST

Trong Playwright bearer TEST, chuyển tài liệu trước khi StoreContext nạp xong hồ sơ có thể làm mất token TEST và chuyển sang đăng nhập. Harness chờ trạng thái đã xác thực trước khi chuyển route, vì mục tiêu ca BL-111 là kiểm UI sau tải phiên. Chưa xác định cùng hành vi trên môi trường cookie Commercial. Ghi cho Owner xem xét kiểm riêng, không đổi chính sách token ở lượt hotfix. [W08.4.4](docs/W08_4_4_FINAL_SECURITY_REVIEW.md)

### BL-115 · P3 · Dòng hướng dẫn chat bị cắt ở viewport rất thấp

Ảnh TEST 390×320 sau resize cho thấy dòng hướng dẫn phía dưới ô nhập bị cắt bởi chiều cao panel chat. Ô nhập và nút gửi vẫn hiện, focus giữ nguyên. Ghi nhận chờ Owner xem xét cùng đợt kiểm bàn phím ảo thật. Không coi kết quả BL-111 là chứng nhận toàn bộ UI AI. [W08.4.4](docs/W08_4_4_FINAL_SECURITY_REVIEW.md)

## W08.4.5 · Closure BL-114 và BL-115

- **BL-114.** Probe TEST với kết nối bị ngắt khi GET /auth/me trước sửa xóa token và chuyển tới đăng nhập. Hợp đồng mới giữ credential khi lỗi tạm thời, khóa route cần xác thực và cung cấp thử lại. Phản hồi 401 từ Backend vẫn chấm dứt phiên. Hủy probe khi rời tài liệu và bỏ qua phản hồi đã hủy trước khi xử lý trạng thái hoặc ghi marker. Đọc lại phiên khi tài liệu trở về từ back-forward cache.
- **BL-115.** Probe 390×320 trước sửa xác nhận phần hướng dẫn vượt đáy panel. Panel trang AI có chiều cao tối thiểu và dùng viewport động. Viewport rất thấp cuộn trang, còn vùng tin nhắn được phép co để giữ điều khiển và hướng dẫn. Kiểm geometry và focus trên Chromium TEST. Thiết bị có bàn phím ảo thật có cổng nghiệm thu riêng.
### BL-116 · P3 · Phản hồi kiểm phiên sai cấu trúc vẫn mở giao diện riêng tư

- Chromium TEST dùng thiết lập cookie nhận HTTP 200 HTML tại GET /auth/me. Hàm đọc JSON trả đối tượng rỗng, giao diện chấp nhận dữ liệu và không hiện thử lại. Marker trong header của phản hồi GET cũng có thể thay đổi. Backend vẫn áp dụng quyền riêng.
- Xác minh ID và vai trò trước khi chấp nhận hồ sơ hoặc marker. Bỏ phản hồi probe cũ khi marker thay đổi. Tab nạp lại khi phiên chung đổi trong lúc đang khởi tạo.
- Test trước sửa thất bại vì không có nút thử lại. Sau sửa, giao diện giữ khóa, bảo toàn marker và thử lại. Ca hai tab kiểm tra việc bỏ phản hồi cũ và dùng marker mới. LOG ui-review-before-correct-build.log và ui-final.log.

### BL-117 · P3 · Không mở được trình chọn ảnh chat bằng bàn phím

- Nhãn ảnh màu không tham gia thứ tự Tab, input được ẩn hoàn toàn. Trong Chromium TEST, Shift+Tab từ ô nhập không tới nút chọn ảnh.
- Thay nhãn bằng nút có tên truy cập và focus nhìn thấy, giữ bộ chọn tệp native và validation ảnh. Regression xác nhận Shift+Tab tới nút và Enter mở file chooser. LOG ui-review-before-correct-build.log và ui-final.log.

### BL-118 · P3 · Tab Seller thiếu điều hướng bàn phím

Chromium HTTPS trên PostgreSQL TEST tái hiện ArrowRight không di chuyển focus trong tablist quản lý shop. Mỗi tab tham gia thứ tự Tab và thiếu liên kết đến panel. Áp dụng một Tab stop, phím mũi tên, Home/End và liên kết panel. Lõi tài chính và nghiệp vụ không đổi.

### BL-119 · P3 · Card Seller trên mobile thiếu trạng thái bán

Chromium HTTPS trên PostgreSQL TEST tái hiện sản phẩm INACTIVE còn tồn có nhãn Còn nhưng thiếu Đang ẩn. Desktop có trạng thái ẩn; nút Hiện thực tế mở editor. Dùng cùng trạng thái đã tính cho desktop/mobile, giữ số tồn riêng và đặt nhãn Chỉnh hiển thị cho thao tác mở editor.

Bằng chứng W08.4.6 nằm trong W08_4_6_EXHAUSTIVE_QUALITY_ACCEPTANCE.md. Test module frontend/e2e/seller-w0846.mjs kiểm focus, tabpanel và trạng thái mobile/desktop.

## W08.4.6 · Vấn đề còn mở qua review

- W0846-02 · P3 · Source xác nhận profile Customer dùng menu/menuitem trong khi helper mới xử lý toggle và Escape. Thiếu hợp đồng focus và phím mũi tên theo role khai báo. Cần sửa semantic disclosure hoặc hoàn thiện menu, regression browser. Cổng còn mở.
- W0846-03 · P3 · Drawer gắn unseenCount của tất cả nguồn thông báo vào nhãn Đơn hàng. Có thể gồm tin nhắn và sự cố. Cần chọn đúng tập đơn hoặc đổi nhãn. Chuỗi Marketplace chưa Việt hóa. Cổng còn mở.
- W0846-04 · P3 · STATUS_LABEL thiếu EXPIRED, RETURN_PENDING và RETURNED, hàm buildItems fallback về enum tiếng Anh. Cần bổ sung mapping và test thông báo. Cổng còn mở.
- W0846-06 · P3 · AGENTS.md tham chiếu docs/DEVELOPMENT_ACCEPTANCE.md chưa thuộc Git tree hai nhánh mặc dù tệp có tại worktree chính. Clean checkout thiếu hướng dẫn. Cần chốt và theo dõi tài liệu. Cổng còn mở.
- W0846-07 · NEEDS_VALIDATION · /orders/999 error-state chưa có heading nhìn thấy trong một smoke HTTPS. Chưa đủ kết luận lỗi dữ liệu hoặc quyền, cần ca kiểm chờ lỗi ổn định và snapshot.
- CR-W07-01 đến CR-W07-04 · Release BLOCKED · Nhánh được Owner duyệt không kích hoạt workflow đầy đủ, job quét image chỉ kiểm OS packages, còn thiếu govulncheck/contract runtime và chứng nhận lại image đã pull. Đã giữ đúng d57d43b, chưa push. Hồ sơ và diff đề xuất nằm trong docs/W07_SECURITY_HOTFIX_CI_READINESS.md, cần duyệt thay đổi SHA trước push.

BL-118/119 có bằng chứng sau sửa và trong hồi quy full-stack W08.4.6. Các vấn đề còn mở chưa được Owner duyệt hoãn. Thiết bị thật, BFCache persisted=true, accessibility đầy đủ và LEGAL/PAYMENT-PROVIDER tiếp tục chặn cổng tương ứng.


## W08 urgent closure · 06/12/2026 · TEST only

- W0846-02 CLOSED TEST: semantic disclosure/group thay menu giả; Enter/Tab/Escape/focus + account browser regression PASS. Nav trung gian làm lệch layout đã được test bắt và sửa trước bàn giao.
- W0846-03 CLOSED TEST: badge chỉ đếm order/seller-order; drawer “Chợ hoa trực tuyến”; notification tests và real browser PASS.
- W0846-04 CLOSED TEST: EXPIRED/RETURN_PENDING/RETURNED Việt hóa cho hai vai trò; unit trước sửa FAIL, sau sửa PASS.
- W0846-06 CLOSED SOURCE: theo dõi docs/DEVELOPMENT_ACCEPTANCE.md trong Git để clean checkout có checklist.
- W0846-07 CONFIRMED/CLOSED TEST: API404 ổn định thiếu heading/recovery link; bổ sung h1 và đường về lịch sử; giữ error/404/retry thực. Browser trước/sau được lưu.

### BL-120 · P3 · Tương phản chữ ở màn hình Commercial và hồ sơ Driver

Axe trên actual HTTPS TEST phát hiện 216 node contrast ở 42 màn hình ban đầu; kiểm tab Driver thực tế phát hiện thêm hai nhãn contrast4.06. Sửa foreground token và vùng đã đo, giữ background/semantic. Sau sửa 46 route/tab ở 320/360/390/768/1024/1440: axe0, overflow0, pageerror0; media200 và không có HTTP bất thường. Không suy rộng thành toàn bộ dynamic states hoặc thiết bị thật PASS.

### BL-121 · P3 · Bảng CRM cuộn không có keyboard focus

Axe xác nhận vùng danh sách Customer CRM không tiếp cận bằng bàn phím khi cuộn. Thêm tabIndex0, named region và focus outline. Regression actual API/axe sau sửa PASS. Không thay đổi quyền/API/dữ liệu CRM.

### BL-122 · P3 · Hồ sơ Driver lộ mã phương tiện tiếng Anh

Actual profile hiển thị MOTORBIKE và emoji ô tô cho xe máy. Dùng label tiếng Việt cho mã đã biết, giữ mô tả tùy chỉnh và fallback rỗng; không sửa vehicle_type lưu trong DB. Unit và actual Driver profile PASS, không còn nhãn MOTORBIKE.

Evidence LOCAL: C:/AI-FLOWER.tmp/w08-urgent-final-evidence; docs/W08_URGENT_FINAL_ACCEPTANCE.md. Full Backend1259 PASS/17SQLite skips được PG suites cover; Frontend99 PASS. Artifact/hosted CI và real-device/LEGAL/PAYMENT-PROVIDER còn cổng riêng. Không thay đổi LIVE hoặc #4–#6.


### BL-123 · P1 · Academic fresh bootstrap không qua readiness do CRM Commercial

Trên PostgreSQL TEST mới với APP_ENV=academic_demo, bootstrap/seed thành công nhưng API startup từ chối do thiếu bảy bảng CRM. Main import router Commercial đăng ký thêm ORM tables dù router chỉ được mount trong Commercial. Bootstrap Academic và các helper loyalty/voucher của Academic không dùng CRM. Đây là lỗi kiểm tra schema theo profile, không phải thiếu migration LIVE.

Sửa verify_schema_ready bỏ qua đúng immutable set bảy tên CRM chỉ khi settings.academic_demo. Vẫn kiểm vector/index, bảng/cột lõi, bảng mới ngoài set và toàn bộ CRM trong Commercial; không dùng startswith hoặc tạo CRM DDL vào Academic. Unit trước sửa: 2 FAIL/3 PASS; sau sửa: 5 PASS. Full Backend sau bản sửa: 1264 PASS, 17 ca PostgreSQL-only skip trên SQLite, 12 subtests PASS. Các ca PostgreSQL đã được chạy riêng và trên CI trước đó.

HTTPS Academic source-fix trên dependency image ứng viên đã qua bốn vai trò, AI catalog fallback, checkout DEMO, CSRF/cookie/logout, phân quyền và restore; CRM API trả404. Harness bổ sung kiểm tra không có CRM table, Commercial thiếu CRM bị chặn và Academic thiếu users.full_name bị chặn rồi khôi phục cột. Reviewer phát hiện thêm hai lỗi harness: diagnostic chưa bao phủ RESEND_API_KEY và lỗi Docker inspect có thể bị coi là đã dọn tài nguyên. Đã đổi sang allowlisted error categories, positive labelled resource listing và fail-closed khi không xác minh được cleanup; có regression riêng.

Hosted W08 run47667609037 có ba job tiền đề PASS đã được dừng trước publication khi chứng nhận image còn chạy, do finding này. Không gọi lượt bị dừng là RC PASS. Chờ packaged-image/hosted qualification trên SHA sửa cuối. W07 LIVE, Academic LIVE và 28 SQL không thay đổi.

### BL-124 · P2 · Oracle ngày của integration AI phụ thuộc timezone runner

Hosted W08 run47675932116 tại17:25UTC06/12/2026 thất bại ở test semantic PostgreSQL: ứng dụng trả ngày Việt Nam07/12 đúng hợp đồng, nhưng fixture so với date.today() của runner UTC06/12. Ba vị trí dùng ngày host gồm oracle ngôn ngữ “hôm nay”, ngày kiểm slot và ngày kiểm tồn. Không có bằng chứng lỗi runtime hoặc dữ liệu AI ở ca này.

Tái hiện trên PostgreSQL TEST bằng clock UTC cố định ngay trước/sau17:00UTC và chuyển năm: oracle host cũ2FAIL/1PASS trên Windows, sau sửa3PASS. Fixture mới dùng ngày Việt Nam kỳ vọng khai báo độc lập theo từng instant; giữ nguyên toàn bộ assertion ranking, ngân sách, tồn, lịch giao, Express, quyền, privacy và fallback. Linux image UTC cũng qua cả ba biên ngày của parser/thời gian nghiệp vụ, không phải thay thế PostgreSQL/E2E. Reviewer độc lập xác nhận sửa oracle sai, không nới hợp đồng. Không đổi runtimeTZ, business_date, deadline, financial timestamp, provider hoặc dữ liệu LIVE. Hosted qualification trên SHA mới vẫn là cổng bắt buộc; không dùng job bị thất bại để chứng nhận image.

### BL-125 · P2 · Thời gian lịch sử ví phụ thuộc timezone trình duyệt

Wallet.jsx đọc timestamp UTC naive của WalletTransaction.created_at bằng new Date(value).toLocaleString('vi-VN'), trong khi các khoản hoàn W04 hiển thị theo giờ Việt Nam. Ảnh hosted TEST cho cùng khoảng thời gian có ngày khác nhau giữa hai vùng. Chromium component regression với ba timezone UTC/Asia-Ho_Chi_Minh/America-New_York và ba biểu diễn cùng instant (UTC naive/Z/+07:00): trước sửa7FAIL/2PASS, có ảnh và giá trị thực tế. Không có bằng chứng sai số tiền hoặc sai timestamp đã lưu.

Tái sử dụng formatter vietnamDateTime hiện có, không sửa helper hay dữ liệu: timestamp naive được đọc theo hợp đồngUTC, hiển thị Asia/Ho_Chi_Minh. Bốn unit mới kiểm cùng instant, đổi ngày/đổi năm, options không ghi đè timezone và input thiếu/sai. Sau sửa103frontend testsPASS và13browser casesPASS (9timezone +4account/privacy/RBAC/logout hiện có). Đây là component suite dùng API fixture, không được gọi full-stack PostgreSQL. Cổng CI bổ sung chính suite này và ảnh bắt buộc; hồi quy full-stack bốn vai trò vẫn giữ nguyên. Không thay đổi timezone runtime, API, schema, ledger hoặc dữ liệu LIVE.

### BL-126 · P3 · Badge loại giao dịch ví bị xuống dòng ở mobile

Ảnh hosted wallet360px và Chromium fixture xác nhận badge “+ HOÀN TIỀN” có thể bị nén và xuống dòng trong bảng sáu cột. Thêm whiteSpace:nowrap chỉ cho badge, giữ vùng bảng cuộn ngang có tên và keyboard focus; không cắt nội dung hay đổi loại giao dịch. Geometry trước sửa9FAIL, sau sửa9PASS trong suite13ca. Ảnh trước/sau lưu trong wallet-time-before/after-screenshots-final; không suy rộng thành kiểm thử thiết bị thật.

### BL-127 · P2 · Go source scanner bị OOM trên hosted runner

Run47685697749 attempt2 tại e533c146: full regression PASS, nhưng source govulncheck thoát137 sau3,564giây, Docker OOMKilled=true; báo cáo chỉ có config, không hoàn tất inventory/finding. Binary NOT_RUN, publication SKIPPED. Diagnostic ZIP SHA256 3c438403a5fb4db35674ad3b5a5748e52bba208f89c8d05529709df9a028fedb. Đây là lỗi thực thi scanner, không phải kết luận đã tìm thấy CVE hay không có CVE. Cổng fail-closed hoạt động đúng.

Nâng riêng memory cap của container scanner từ1500 lên3072MiB, ghi đúng profile vào diagnostics và sinh CLI --memory từ cùng constant. Giữ nguyên2CPU/180PID/networknone/timeout65phút, govulncheckv1.10.0, source+binary symbol scans, Go1.27.4, dependency graph, database freshness, finding policy và mọi gate downstream. Không thay runtime image, application, SQL hoặc cấu hìnhLIVE. Validator diagnostics từ chối profile cũ/không hợp lệ thay vì sửa metadata để nhận evidence cũ.

LOCAL cùng toolchain/module hashes và DB mới: control1500MiB cũng PASS16,639giây (không tái hiện OOM trên máy này);3072MiB sourcePASS13,476giây vàbinaryPASS54,257giây,162modules,0finding. Không suy diễn cgroup hay host là nguyên nhân sâu hơn vì hosted chỉ có Docker OOM flag. Hai unit bổ sung khóa finite profile/daemon arguments và từ chối old/unknown profile; Windows chạy116tests normal/-O với113PASS/3Bash-onlyskip; Linux116PASS normal/-O, khôngskip. Không dùng LOCAL probe để chứng nhận image mới; release vẫn BLOCKED đến khi CI/security/post-pull trên SHA cuối đạt.

### BL-128 · P2 · Thiếu diagnostics khi kiểm tra banner Demo trên CI thất bại

Run47724934924 tại4d677429: banner Demo sau dashboard không xuất hiện theo locator trong30giây. Khác run47685697749/attempt1 ERR_NETWORK_CHANGED, lượt này không có transport failure trong log. Chưa xác định đây là response mode, visibility, session hay nguyên nhân khác; không kết luận lỗi application hoặc gộp với OOM. Image prerequisite từ chối, publicationSKIPPED; không deploy.

Bổ sung observer chỉ ởE2E: khi assertion cũ thất bại, ghi status/boolean của public storefront-mode, transport category cho tập path cố định, pageerror count, DOM geometry/hidden ancestor và ảnh fixtureTEST. Không đọc/ghi header/cookie/token/body auth, không retry, không đổi locator/timeout/assertion hoặc application. Diagnostics body wait hữu hạn1giây, screenshot5giây; luôn ném lại assertion gốc. Bộ unit kiểm privacy, giữ nguyên PASS/FAIL và response chưa hoàn tất; LOCAL FastAPI/PostgreSQL/HTTPS Demo bốn vai trò PASS với helper mới. Đây là đóng khoảng trống quan sát, **chưa** xác nhận nguyên nhân timeout hosted hoặc gọi lỗi đó đã sửa. Cổng release cần chứng nhận CI và Private QA đúng artifact, giữ log FAIL lịch sử.

### BL-129 · P1 · Tắt Demo đồng thời mở ví và worker chưa được phê duyệt

Confirmed by deployed W07 source review and fresh read-only runtime/DB checks.
COD checkout also accepted WALLET, and removing Demo starts dispatch/retention;
LIVE has positive Customer balances and an unresolved pending-cancellation parcel.
A config-only activation is BLOCKED. New opt-in operational guard isolates explicit
nonfinancial mutations, makes reads SQL READ ONLY, stops workers, closes checkout
and direct Customer wallet mutators. Four-role real HTTP/PG, denied GET write,
positive balance/PENDING refund fixture and duplicate inventory writes PASS.
Remaining: separately qualify COD cash lifecycle and immutable image certification.
See docs/W07_OPERATIONAL_WRITE_SAFETY.md. Status: IMPLEMENTED/TESTED LOCAL,
not released; commercial activation remains BLOCKED.

### BL-130 · P1 · Link nạp cũ còn hạn vẫn hiện khi chỉ khóa tạo giao dịch mới

Confirmed independent review and failing unit pending-link-before.log. Under new
operational guard, wallet_funding.view returned the old checkout_url/QR even though
POST funding/callback were closed. Fixed output gate, preserved status/receipt and
lookup reference; Customer and Seller pending fixtures verified by real HTTP/PG.
UI hides external payment/check action and suppresses automatic reconciliation.
Python -O regression PASS. Saved links outside the application are not revoked by
this fix. Latest LIVE aggregate has no open pending attempts/fundings; no provider
mutation performed. Status: FIXED/TESTED LOCAL; bounded independent final review PASS.

### BL-131 · P2 · Capability thiếu hoặc tải lỗi làm bật lại form tài chính

Confirmed source review. A present malformed operations object and loading/error
state enabled financial UI in the initial uncommitted delta. Backend remained
closed. Strict boolean capabilities and shared fail-closed action boundary now
block financial forms/hooks and pending-funding checks; preserve legacy absent-
capability contract and Academic behavior. Unit malformed/loading/error cases and
real Browser network-abort checks PASS. A secondary GET ledger check still
requested FOR UPDATE inside READ ONLY; the new operational diagnostic uses a
REPEATABLE READ READ ONLY snapshot without that row lock, while legacy paths
retain locking. Both API reads now return 200; a TEST accidental GET write
continues to return 403 with no balance/history mutation. Admin payOS lookup/ledger/filter stay
readable. Status: FIXED/TESTED LOCAL; no LIVE change.

### BL-132 · P2 · Seller mobile: menu đè KPI, chữ và nút AI dồn quá hẹp

Confirmed before screenshot SELLER-360.png and geometry check on synthetic TEST.
Inherited top offset on a relatively positioned menu overlaps the next content;
two KPI columns plus side-by-side AI actions compress text. Scoped Commercial
CSS clears menu top, uses one KPI column and moves AI action below text <=480px.
Before/after screenshots and Browser geometry regression PASS (360/1440 four
roles); no real-device PASS claimed. The original operational allowlist also had
an incorrect address-provider prefix and allowed whole-batch waste that could
change reserved-stock disposition; these pre-release errors were corrected and
covered by route negatives, actual address lookup and P2 lot replay/old-row checks.
Status: FIXED/TESTED LOCAL, certification pending.


### BL-133 · P3 · Lỗi resolver trong probe Browser làm lộ cookie phiên TEST trong chẩn đoán

A local Playwright Node API request could not resolve the private TEST hostname
mapped only by Chromium. Its error included a synthetic TEST cookie in transient
tool output. No LIVE cookie or credential was involved. Subsequent TEST logins
rotated the session; the launcher now performs same-origin Browser fetch and
exports sanitized error kind/step without raw request headers or error bodies.
The final provider-return Browser run PASS. No diagnostic containing the cookie
was added to Git/artifacts. Status: FIXED/TESTED LOCAL launcher; source secret
scan remains mandatory before commit/publication.


### BL-134 · P2 · Job chứng nhận nhánh vận hành thiếu prerequisite riêng

Confirmed independent LOCAL review of the new uncommitted workflow delta: the
certification runner cannot reuse regression's node_modules, Chromium or pulled
PostgreSQL tag. The operational media seed also omitted the shared disposable
media volume. Fixed by npm ci/Chromium executable setup inside certification,
immutable PostgreSQL fixture digest and explicit media mount. All changes apply
only to codex/w07-official-commerce-test; old branch behavior is retained. The
operational contract executes after exact daemon image ID binding and before
scan/seal. Actionlint+ShellCheck and 112 workflow contracts Linux normal/-O PASS;
three Windows-specific skips are covered by Linux. Status: LOCAL source review
PASS; hosted CI/registry certification remain NOT_RUN/BLOCKED.

### BL-135 · P3 · Kịch bản lỗi mạng bị lẫn giới hạn đọc tài chính

Repeated TEST Admin reloads exhausted the existing 30/minute financial-read
budget, producing 429 during the separate storefront-mode failure scenario.
The unsuccessful acceptance is retained outside Git. The Browser harness now
paces the two fault scenarios across normal budget windows, preserves the rate
limit and asserts no unexpected HTTP errors. This is test fault isolation, not
an exemption from API throttling or a claim of unlimited dashboard refresh.
No production policy or application code changed. Status: TEST harness corrected; final bounded full-stack run PASS (75 HTTP,
89 combined inventory checks and eight Browser cases). Hosted certification
and all LIVE commercial gates remain separate and blocked.


### BL-136 · P1 · Hồ sơ hủy/hoàn chưa chặn mọi đường nhận và chuyển tiếp giao

Confirmed on fresh PostgreSQL 16.16 TEST: pending REFUND with
cancel_unfulfilled=true did not stop direct service acceptance, the Driver
accept endpoint or Admin status progression. Dispatcher also committed a route
claim before checking the hold. Five baseline assertions failed with two
positive controls passing. Shared predicate now filters worker selection,
blocks route preparation and refuses forward state transitions under existing
Order/Job locking. Targeted tests include a real parent-row-lock race.
Status: FIXED/TESTED LOCAL; final release/image and complete COD qualification
remain BLOCKED. No LIVE parcel, ledger, balance or receipt was changed.

### BL-137 · P2 · Chốt chuyển tiếp bản đầu chặn nhầm giải phóng offer và trả hàng

Independent review of the uncommitted BL-136 fix found SEARCHING_DRIVER and
RETURN_PENDING also represent safe release/return operations. Five new tests
reproduced rejection, Admin release, timeout-batch and safety-return failures.
Guard narrowed to forward progression; dispatch/search have their own hold check.
All 13 targeted PostgreSQL cases then passed, including eligible work after a
held offer and parent-lock concurrency. Wider dispatch/Demo/handoff suite 46
passes; mock payOS PostgreSQL 38 passes. Safety-return photo-count mock scope is
explicit. The faulty intermediate version was never committed or deployed.
Status: FIXED/TESTED LOCAL with bounded independent review; no COD/LIVE GO.


## BL-138 — Prospective COD and historical financial isolation (P1)

W07 config-only Demo disable would reopen shared Wallet/worker paths. New cohort guards
require PostgreSQL origin, COD method, money version, activation and ID watermark.
API, core service/SQL roots and ORM checks deny legacy writes; workers remain stopped.
LOCAL synthetic evidence: official-cod-release-20261208, 28 cohort tests plus pending
refund races; full Browser COD and history comparisons. LIVE is unchanged. Hosted and
cutover qualification remain required, not PASS by source inspection.

## BL-139 — Approved partial Seller handoff accepted for DIRECT settlement (P1)

Independent review confirmed approval state alone did not prove full cash receipt.
Latest current-attempt Driver/Seller proofs must both be COLLECTED, approved and equal
full goods. The same predicate controls the Admin CTA; parent paid state and full buyer
cash are also required. Regression includes partial, NOT_COLLECTED, stale/replaced proof,
NaN and no Wallet/settlement/obligation change on denial; happy settlement Browser PASS.

## BL-140 — Fully discounted COD parcel cannot complete cash advance workflow (P2)

Zero goods with positive freight cannot use positive-only advance evidence. Shared
quote/checkout validation rejects that parcel before inventory reservation, with a
Vietnamese actionable explanation. Each parcel is checked, not only the order total.
No invented 0-VND proof or broadened financial workflow.

## BL-141 — COD quote and failed-return paths inconsistent with allowed writes (P2)

Guarded quote now rejects points/Platform-funded voucher consistently with checkout;
points control is unavailable in COD-only UI. Exact cohort-bound return-inspection and
cancel-unpaid endpoints are admitted with original RBAC/ownership and service guards.
Failed COD Browser covers advance return, inspection, stock restore and idempotent replay.
Read-only history and prepaid Driver-credit/loyalty roots stay independently fenced.


## BL-142 — Returned damaged flowers could enter available inventory (P1)

Independent review reproduced source path: current return-inspection ID was required,
but its condition was not checked before payload GOOD increased sellable stock. Backend
now requires inspection GOOD for GOOD restock. Synthetic full-stack negative DAMAGED→GOOD
returns409 before movement; subsequent authorized TEST reinspection and matching return
restores stock7→7 with exactlyone movement after same-key replay. Successful delivery
consumes7→6. No Driver credit, historical reservation, receipt or ledger changes. Both
PostgreSQL readbacks are hash-bound to the image/run certification proof, not inferred
solely from Browser HTTP200. LOCAL only; hosted certification remains outstanding.

## BL-143 — Go DB wall-clock freshness blocks unchanged official upstream (P2)

Owner authorized a bounded exception on 2026-12-08. Official Go documentation explicitly
states index/db.json modified must not be compared to wall-clock time for cache validity.
Fresh HTTPS downloads of official index before/after vulndb.zip matched archive metadata
2026-12-04T21:12:45Z; observed archive SHA256
2852263518bdd713669e9933f20b63e6574d361ef7849c77df4038d806bdbe80.
This checksum records downloaded bytes; it is not an upstream signature.
The release exception requires current-run provenance and a recent verified fetch within
a fixed expiry; original timestamps, scanner execution and rejection of every finding remain.
Independent current OSV query covers 170 pinned source graph entries with zero findings.
Caddy source 23ef0d17ecbf79da414e48e2918886d4d1356d34 is 187 commits after fixed v2.11.5;
the independent query uses its corresponding Go pseudo-version, not an older Caddy release.
Redacted evidence: C:/AI-FLOWER.tmp/cod-go-live-20261208/official-upstream.json,
osv-independent-current.json and caddy-v2.11.5-ancestry.json.
Independent source review by /root/release_review; hosted image scans, publication,
checkpoint/restore and LIVE activation require actual subsequent evidence. No claim of
LIVE readiness follows from this entry alone. Residual risk: an unpublished upstream
advisory remains possible; current Trivy pre/post scans and the independent OSV query
reduce that risk without proving absence of unknown vulnerabilities.

## BL-144 — QA-07 omitted the operational-mode fixture contract (P2, CI)

Hosted run 47994483016 on f934bc1713e3d3c0d4fa07d47054ef9322526276 passed
secret scanning, Backend unit tests and Browser QA02–06, then QA07 timed out while
clicking a correctly disabled beneficiary button. Its catch-all API fixture returned
an array for /storefront-mode. StoreContext requires boolean demo_read_only and the
financial UI correctly fails closed on malformed capabilities. This is a TEST fixture
contract defect, not evidence that the production guard should be relaxed.
Correction supplies the actual unguarded TEST response for that endpoint; production
guards, protected-mode negative cases, step-up and all existing expected outcomes stay
unchanged. Independent readonly review: /root/release_review. Actual failure logs,
screenshots and artifact checksums are retained in
C:/AI-FLOWER.tmp/official-cod-live-20261208/hosted/failure-evidence.json.
The failed run is retained as FAIL and cannot qualify any release. A new exact-SHA
hosted run and actual image certification are required after the fixture correction.

## BL-145 — Certification unit fixtures inherited the hosted COD branch (P2, CI)

Run 47996719492 passed all three prerequisite jobs, including the full Commercial
Browser/PostgreSQL regression. Certification unit tests then inherited the real
GITHUB_REF_NAME while using synthetic legacy W07 evidence with no COD contract.
The production gate correctly required cod-contract.json. Reproduction under the
hosted branch environment: test_w07_bound_evidence.py ran 17 tests with 51 errors.
The shared TEST environment now explicitly identifies its synthetic W07 branch;
dedicated COD contract tests continue overriding that branch and requiring full
COD proof, including negative missing/tampered evidence. No production gate,
scanner, assertion or mandatory workflow job is disabled. Before evidence:
C:/AI-FLOWER.tmp/cod-go-live-20261208/retry1/ambient-branch-before.log.

## BL-146 — Image binding step consumed next-step variables too early (P2, CI)

Run 48001410672 passed all prerequisite jobs, certification unit tests and clean
image builds. Bind exact image IDs failed with KeyError COMMERCIAL_TEST_API_IMAGE:
GITHUB_ENV only exports values for subsequent steps, while w07_bind.py executes
inside the current step. Explicit shell exports now provide the same immutable
image IDs to the current process; GITHUB_ENV retains them for later steps.
A Linux Bash regression executes the actual workflow step with a safe child
environment probe and checks both current-process values and next-step file.
It reproduces the same KeyError before the fix. No binding/provenance check,
security gate, mandatory job or vulnerability expectation is relaxed.
Evidence: C:/AI-FLOWER.tmp/cod-go-live-20261208/retry2/bind-env-before.log and
hosted/run-48001410672/147272454846-redacted.log under the release evidence root.

## BL-147 — Public catalog omitted verified units sold (P1, Owner LIVE feedback)

Baseline LIVE 52da87bf27a6e2bc5cf0afaed1ae9d4f6dcc7ae2 exposes no sold_quantity
on product/variant cards. The storefront CTA still says “Xem mẫu” after real COD
activation. The repair adds an explicitly verified count across the shared card,
Home, Search, shop and product detail, with unknown data distinguished from zero.
Successful units require delivered order/parcel/job, matched captured payment,
verified item handoff and Financial Admin settlement evidence. Pending disputes,
goods refunds/returns and unverified historical origins stay outside the count;
freight-only refunds do not invent a goods return. Product/variant quantities use
the same aggregate. No financial, inventory or historical row is rewritten.

Local validation: PASS — 42 focused tests on PostgreSQL 16 and the same 42 on
SQLite, plus 19 affected existing regressions. Actual FastAPI calls cover public
GETs, invalid 422 inputs, POST 405, receipts, refunds, provenance and fixed query
counts when the page grows from 3 to 23 products. The PostgreSQL run exposed and
fixed grouping of the JSON receipt expression with different bind parameters.
Evidence: C:/AI-FLOWER.tmp/live-catalog-backend-final-evidence.log. Independent
critical review: catalog_frontend reviewed the backend and reproduced 31 focused
tests; parent reviewed the final SQL/diff and final PostgreSQL evidence. No LIVE
writes or schema migration. Exact-SHA hosted certification/deployment pending.

## BL-148 — Home suggestions ignored typed catalog queries (P1, Owner LIVE feedback)

Baseline Home.jsx uses four fixed phrases regardless of the input. The repair
introduces one public catalog suggestion API and shared Home/Search/mobile
combobox, Vietnamese accent normalization, catalog-derived products/shops/flower
types/occasions/colors and VND budgets. Results are bounded and ranked; the client
debounces 300 ms, aborts obsolete requests, rejects stale responses and caches only
public suggestions for 60 seconds with a fixed capacity. Empty/error states and
keyboard/ARIA behavior are part of the acceptance scope. Search remains a read
operation; no account, location or financial data enters the suggestion payload.

Local validation: PASS — 118 frontend unit tests, Commercial and Academic builds,
actual Chrome at 390/768/1440 px with explicit intercepted TEST fixtures; keyboard,
IME handling, abort/race, errors, empty data, variant counts and budgets covered.
Axe on the new widget: 0 violations; runtime errors/overflow: 0. Browser evidence:
C:/AI-FLOWER.tmp/live-catalog-frontend-browser.json and screenshots beside it.
catalog_backend independently reviewed the frontend, ran its 6 new unit cases and
inspected screenshots; parent reviewed the final shared API/UI contract. Independent
review found and fixed the no-unit “dưới 500” shorthand regression with a backend
regression test. Grouped VND and ranges require a single eligible variant inside
both bounds. The actual PostgreSQL suite covers this query contract. These TEST
results do not claim a LIVE readback; hosted certification and deployment pending.

## BL-149 — Verified sales aggregate queried Commercial tables in Academic (P2)

Hosted run 48109729825 correctly failed the Academic HTTPS regression: public
catalog GETs returned 500 because the shared serializer queried financial tables
that the Academic bootstrap intentionally omits. The serializer now calls the
verified Commercial aggregate only in Commercial mode; Academic product/variant
sold quantities remain null (unknown), with no fabricated zero and no new tables.
A regression physically removes optional financial tables before actual catalog,
detail and shop requests. Focused regression: 50 PASS. Full disposable PostgreSQL
Academic HTTPS four-role gate: PASS, including Browser catalog/detail at 390/1440,
cookies/CSRF/RBAC, synthetic checkout/processing, logout and backup/restore.
Evidence: C:/AI-FLOWER.tmp/live-catalog-academic-hotfix-https.log. Parent separately
reviewed the minimal mode guard and null semantics. The failed hosted evidence is
retained under C:/AI-FLOWER.tmp/catalog-live-upgrade-20261208/hosted/run-48109729825;
no assertion, prerequisite or scanner was skipped. A fresh exact-SHA run is required.

## BL-150 — Demo PostgreSQL fixture omitted the verified-sales provenance table (P2, CI)

Run 48111595591 passed Backend units, secret scanning and the corrected Academic
HTTPS gate, then the existing Demo read-only PostgreSQL test failed because its
Base.metadata-only fixture omitted commercial_order_origin. The deployed schema
already requires that table; production behavior and provenance checks stay intact.
The isolated TEST fixture now creates an empty provenance table with the deployed
PK/FK and mode/source CHECK contract, including money_version. No origin or sale
row is invented. The existing four-role GET test additionally verifies zero sold
units because none of those fixture orders has verified provenance. Independent
review by catalog_frontend and parent: PASS. Exact affected PostgreSQL batch:
68 PASS, no skips; C:/AI-FLOWER.tmp/live-catalog-cutoff-fixture-fixed.log. Original
failure retained in live-catalog-cutoff-repro.log. Fresh hosted run required.

Run 48113758660 then reached QA-10 and found the same incomplete bootstrap in
the shared disposable integration harness (also missing the deployed rate-counter
table). After existing Docker/DB identity and write guards, prepare_schema now
creates these empty deployment tables with constraints and the expiration index.
No provenance is invented and no production query changes. Independent fixture
review by catalog_frontend and parent: PASS. Official PostgreSQL QA-10 at 1,000
and 10,000 products: PASS with the original assertions; bounded catalog requests
used 7 SELECTs at both sizes. Harness guard regression: 145 PASS. Evidence:
C:/AI-FLOWER.tmp/live-catalog-qa10-bootstrap-fixed.log. Failed hosted run retained;
publication still requires a fresh complete certification.

## BL-151 — Role workspaces and authoritative historical-action hints (P2)

Seller/Admin navigation now separates overview, operations, catalog, finance,
incidents, CRM and MIS while retaining existing controls. URL state, keyboard,
responsive views, explicit KPI sources/periods and source errors are covered.
Backend batch operation capabilities use the existing COD cohort predicate;
independent frontend review found WALLET/PAYOS finance-review hints could be
shown outside the supported method and added method guards plus regressions.
No mutation permission, historical record or financial calculation was changed.
Independent cross review: catalog_frontend reviewed backend; parent reviewed
frontend and fixed mobile money wrapping. Evidence: role-center-browser/results.json
(6 role/viewport combinations, Axe 0, runtime errors 0, writes 0),
role-center-review-closure.log, live-role-backend-evidence.log under
C:/AI-FLOWER.tmp. Backend real PostgreSQL 11 PASS, focused SQLite 12 PASS and
1 PostgreSQL-only skip, existing backend 26 PASS and full journey 2 PASS.
Catalog integration conflict was imports only, preserving both services.
Combined focused backend: 55 PASS, 1 PostgreSQL-only skip; frontend 124 PASS;
Academic build PASS. Release gate remains OPEN until exact-source hosted CI,
image certification, fresh encrypted backup/restore and LIVE readback pass.

Integrated Commercial final review also confirmed an overflow-hidden mobile KPI
clipped full VND values despite page width passing. Scoped <=480px one-column
cards and individual amount bounds/scrollWidth assertions fix it. Independent
catalog_frontend review PASS; current six Chrome role/viewport cases PASS with
Axe0/runtime0/writes0 at role-center-integrated-browser/results.json.

## BL-152 — Zero-cost AI privacy, namespace and input failures (P2, fixed)

New OpenRouter adapter verifies current model/endpoint all-zero prices before
sending a prompt; explicit free allowlist, zero max_price, no retries/model or
paid fallback, actual cost0 and strict schema/model/finish checks. Production
terms flag defaults false; NVIDIA trial production explicitly blocked. Private
inputs require verified strict account ZDR and reviewed endpoints. Gemini
Commercial generation/embedding requires verified free eligibility. Images are
never cached. Independent review found a private-endpoint alias could bypass
NVIDIA trial restrictions; model and endpoint guards now reject it with tests.
Live external Vision is not qualified: Qwen Vision Free unavailable upstream,
Gemma endpoints429; NVIDIA research18calls cost0 but terms exclude production.
No model quality or availability is inferred from those refusals.

Browser SigLIP2 Q4 performs real CPU inference with checksum-pinned public
weights; explicit download consent, only unit768D vectors sent to API, no photo
or vector in localStorage. Separate image table/pinned four-field namespace,
SELECT-only runtime grant, offline ACTIVE Admin import and atomic batch savepoint;
image snapshot changes exclude stale vectors. Existing business/date/stock/budget
eligibility filters precede cosine ranking, with bounded SELECT count. Parent
independent store/migration review found JSON-null gallery iteration failure;
NULLIF normalization and PostgreSQL regression fix it. Independent catalog_backend
final review found optional missing Customer image and10**400 JSON vector could
raise500; both now422 with direct API/store regressions. No business rows changed.
Final5file126PASS,3 PostgreSQL-only skips; separate real-PG store35PASS and
run_disposable migration/index/ranking/ACL/idempotency/batchrollback1PASS.
Actual Chrome390/1440 CPU worker search, quota429 and cancellation PASS; no raw
photo upload, no runtime error, Axe0. Offline index CLI actual CPU1image PASS,
provider calls0/database writes0. Prior frontend115PASS and both builds PASS;
subsequent full exact-source hosted gate still required. Independent final core,
API/browser/import review: live-vision-final-critical-review-evidence.log under
C:/AI-FLOWER.tmp. Store author self-review limit explicitly separated from parent
independent review. Benchmark/resource/legal evidence and remaining LIVE activation
requirements are in docs/AI_ZERO_COST_OPERATIONS.md. No migration/index or AI flag
has been applied to LIVE; this is code acceptance, not release completion.

Followup independent review PASS: pure provider configuration policy now runs
before process/durable quota reservation, so unavailable private/ZDR or free-tier
conditions cannot drain the shared budget or block valid public modes. The factory
rechecks before construction; network metadata remains after reservation. New
regression denies5privatecalls with0counterrows then permits1publiccard charge.
79focused tests PASS; independent83PASS; Academic4PASS. Meta mandatory default
reasoning produced3length/null research failures. Explicit supported minimal
effort plus bounded2048tokens produced17/17validcost0,13/13strictspecies, color
F1.8727, and2correct Vietnamese synthetic tasks. Original failures preserved.
Runtime generation for private Customer/Admin inputs remains closed pending
verified privacy/account/age/region conditions; no consent or legal gate bypass.
Evidence: live-vision-policy-reasoning-independent-evidence.log under C:/AI-FLOWER.tmp.

## BL-154 — LIVE autocomplete facets and hero obscured product choices (P2, fixed in candidate)

Readonly actualLIVE Chrome390/1440 found8palettefacets could crowd products
and animated hero artwork covered lower dropdown rows. Provider-independent
catalog streaming now keeps the best single facet per kind and bounded global
topK products, without changing SQL/budget/visibility or fabricating suggestions.
Focused backend46PASS, independently46PASS; query count remains1. CSS raises
only focused hero text/menu above artwork and removes clipping; decor pseudos
are hidden during focus to avoid horizontal overflow. ActualChrome390/768/1440
hit-tests every8rows, scrolls and clicks last product successfully, with0errors
and0writes. Independent CSS review PASS; no auth/financial behavior changed.
Evidence: catalog-search-layer-fixed/results.json and
catalog-suggestion-simplified-independent-evidence.log under C:/AI-FLOWER.tmp.
Actual HF model range-fetch from aiflower.id.vn alsoPASS206/CORS*/pinned64-byte
prefix, no photos/inference/writes, at live-ux-ai-upgrade/public-model-cors-readback.json.
These fixes await exact-source hosted release; no false LIVE-completion claim.

## BL-156 — Disable unverified legacy Gemini API calls without changing COD (P2, fixed)

Owner zero-cost instruction requires verified free eligibility. ExistingLIVE
Gemini embedding/LLM/Seller/Admin generation were enabled; account eligibility
could not be established. Disabled those4flags plus semantic+hybrid; configured
keys/models retained as inactive fallback. First configuration attempt omitted
hybrid and was rejected by Commercial Settings validation; Railway kept the
previousSUCCESS serving. Corrected the dependency chain, deployed same certified
image successfully and read back all62trackedcontrols: only4GeminiTrue→False.
SeparateactualSSHchecks verify semantic/hybridFalse; publicready/CODTRUE and
DemoFALSE, cohortfloor6/15:30:27.860031/caps/media47 unchanged. No business
write/API transaction. Independent release_review of actual before/after and
Rolebaseline update PASS; oldbaseline retained. Verification receipt under
C:/AI-FLOWER.tmp/zero-cost-ai-hold-20261209/readback.json. Later releases must
check semantic/hybrid separately because historical62projection omits them.

## BL-153 — Catalog cutover probe and local restore transport (P2, fixed)

Independent release_review found the recovery callback probe expected no-store
from ProductionWritePolicy although its actual Recovery503 contract supplies
Retry-After60 and the maintenance JSON body. Probe now checks that exact branch;
external ingress hold and active callback no-store checks remain. Actual embedded
ASGI probe tests pass, including whole-script ASCII transport encoding. The initial
literal Vietnamese was escaped for the existing ASCII-only SSH sender; no policy,
scanner, database comparison or business test expectation was weakened.
Host tool interruption left Recovery held and stopped local Docker. After direct
Railway reconciliation, the same frozen deployment and captured encrypted checkpoint
were retained. A reviewed restore-only helper validates all7checksums/AEAD and
resumes isolated network-none/tmpfs restore without LIVE writes or recapture.
Actual restore PASS:96tables55sequences47media14P2steps, including historical
financial projections. Next image switch used fresh exact data/media comparisons;
no business row exclusions. Evidence under C:/AI-FLOWER.tmp/catalog-live-upgrade-20261208,
checkpoint cod-e1f199e-20261208T232020Z. Independent helper/probe review PASS.

## BL-155 — QA-10 keyboard harness targeted the former Admin MIS landing (P2, CI)

Exact run48187271879/e655e51 passed backend units, secret scan, Academic gate,
PG catalog benchmark and QA02–QA09 browser suites. QA10 keyboard timed out
waiting for financeMISAlerts at /admin because the approved redesign places
MIS under /admin?tab=mis. The harness now loads that explicit workspace, retaining
the same visible MIS heading, first-tab skip-link, banner count, four roles,
320/390/1440 widths and main-content focus assertions. No production route,
permission, expected business outcome, scanner or mandatory step was removed.
Actual local Chrome exact keyboard function PASS across12role/viewport cases.
Failed hosted evidence remains under role-center-live-upgrade-20261209/hosted/run-48187271879.
A fresh exact-source hosted run is required; the failed candidate is not deployed.

## BL-157 — Demo Customer fallback lacked diagnostics (P2 observation, not reproduced)

Hosted48189867046/3d9d246 failed the original Demo banner assertion on Customer
/profile. Both public mode responses were200/true, API failures/pageErrors empty;
actual screenshot shows the global ErrorBoundary, so missing banner is a symptom.
A safe production-build fixture reproduces this same appearance with either a
failed Profile JS/CSS preload or malformed order.items. Hosted root cause remains
unclassified; no transport or application cause is invented. Added bounded console
categories and same-origin hashed public script/stylesheet failure categories,
plus ErrorBoundaryboolean. No raw console messages, auth bodies, headers, cookies,
query values or arbitrary URLs enter logs. Existing assertion/timeout/exact error
rethrow remain unchanged; there is no retry or reload. Five diagnostic unit tests
and125frontendunitsPASS; four actualChromehealthy/JS/CSS/malformedfixture cases
preserve failure semantics and privacy. Evidence: demo-diagnostics-closure under
C:/AI-FLOWER.tmp. Independent parent review of catalog_frontend diagnostic diff
PASS. Failed candidate remains undeployed; fresh hosted execution must establish
whether the defect persists and supply classification if it does.

New exact hosted48196672246/58c9ab6 passed all four Demo roles and QA02–QA10
including12keyboardcases, plus PostgreSQL/Seller/Driver browser journeys.
Independent catalog_frontend inspection of completed regression log confirms
no Demo diagnostic or UI exception; only final SQLite security policy failed.
This establishes the current UI contract passes; it does not establish the
earlier failure's cause. Diagnostics and every original assertion remain.

## BL-158 — Image-index migration rehearsal and final AI acceptance (release gate)

Authenticated network-none/tmpfs restore of checkpointcod-e1f199e-20261208T232020Z
completed. Apply explicit image migration as existing migration owner twice,
index8publiccatalogphotos with matching physical restored-fileSHA, four-field
pinned namespace and Admin1. Before/after comparison proves96originaltables,
55sequencebytes, all original schema metadata and financial projections unchanged.
Only product_image_embeddings and its validated technical metadata/8rows added;
runtimeSELECTonly, cosine selfscore1.0. PASS receipt now written only after
approvedfinallycleanup successfully returns; reviewer identified and parent fixed
prior receipt ordering. Actual rerunexit0 and no residual restorecontainer observed.
Independent release_review of script/inputhashes/isolation/data checks PASS.
Evidence: live-ux-ai-upgrade/image-index-migration-rehearsal.json +.log,
new-schemaSHA588b2945555e2b9dc60f3cf17e870e2736101f2ac209623ee47d1fd708d85aa8.

MergedAI+catalog+Role milestone:1494backendPASS/52environment-specificskips,
54subtests;128frontendPASS; bothAcademic/CommercialbuildPASS; guardedofficial
PostgreSQLimage1PASS andsharedquota1PASS. ActualproductionChrome390/1440 local
CPU image/429/cancel/no-photo-upload/Axe0PASS. PinnedHF CORS from officialdomain
206PASS without photo or inference. Apache2.0 model notice and MicrosoftMIT
runtime license included with product; model weights unmodified. NoGPU/model
load onRailway or paidAPI fallback. HostedexactcandidateCI and freshLIVEmigration
backup/restore are still required; this is not a LIVE AI completion claim.

Local deployment adapter acceptance:216tests and109subtestsPASS. Independent
release_review source review covers one-shot SERIALIZABLE image-index migration,
read-only reconciliation, exact96table/55sequence preservation, eight public
image physical SHA/fresh fingerprints and strict64-to70local-only controls.
Actual serving catalog/COD baseline captured read-only00:57UTC and independently
verified; no intermediate Role deployment is required for the combined release.
Two sentinels still block mutation pending final hosted image qualification.

## BL-159 — Account strict ZDR does not establish endpoint eligibility (P1, prevented)

Owner confirmed strict ZDR enabled on09Dec2026. Fresh official unauthenticated
model/ZDR metadata at00:46UTC lists only one free vision endpoint: Meta through
google-vertex/global, safety_retention=true. No private inference was attempted.
Adapter now checks current official ZDR registry before any private POST and
requires exact model/tag, explicit safety_retention=false and every price zero.
Missing/unknown/true retention, mismatched model/tag and paid pricing fail closed;
public evaluation path unchanged. Eight new regressions; provider46PASS including
proof no private POST on rejection and strict payload on eligible fixture.
Independent catalog_backend review/test46PASS. Evidence: live-ux-ai-upgrade/
zdr-review-metadata-receipt.json, zdr-free-vision-endpoints.json and
live-vision-zdr-registry-independent-evidence.log. Private external generation
remains ineligible; local image search proceeds without customer-photo upload.

## BL-160 — Commercial image retained vulnerable SQLite library (P1, fixed candidate)

Independent read of current hosted48196672246/58c9ab6 dependency artifact16232619176
confirmed sqlite-libs3.53.4-r0 with threeHIGH CVE-2026-119373/119374/119379,
sixMEDIUM and oneLOW. Trivy0.76.2 DB downloaded09Dec00:35UTC; image/source
binding matches this candidate. Earlier48189867046 also had these findings;
successful scanner execution alone was not a clean vulnerability decision.
Added sqlite-libs>=3.54.1-r0 to the existing signature-checked Alpine upgrade.
Same pinned base, Python, requirements, nonroot UID, startup and UTC retained;
no finding suppression or gate changes. Actual complete image build and
nonnetworked runtime probe confirm UID10001/SQLite3.54.1. Fresh local Trivy
OS scan on exact built image found zero vulnerabilities. Independent
release_review diff review PASS; full hosted candidate gates still required.
Evidence: role-center-live-upgrade-20261209/sqlite-fix-scan/receipt.json,
backend-os.json and authenticated current-run dependency artifact receipt.
Combined Seller/Admin and local-image release will replace the current catalog
pair only after full certification; no rejected image deployed and no LIVE SQL
or business controls changed during remediation.

## BL-161 — Local-image caption changed the Academic contract (P2, fixed)

Hosted48201537798/78db5bf failed Academic image UI at academic-ai.mjs:61 because
the shared component unconditionally renamed 'Phân tích ảnh' to the new
Commercial 'Tìm ảnh tương đồng'. Academic raw-file handling remained present;
the absent original button prevented reaching it. Actual local Chrome reproduced
the original assertion failure. Restore the Academic caption conditionally while
retaining Commercial local-consent/capability guards. Original hosted assertion
and API expectations unchanged; no reload, retry or scanner relaxation.
Production-build Chrome390/1440 verifies Academic raw-file multipart/context and
transparent color_fallback, zero capability/model requests; four Commercial
enabled/disabled cases verify no raw upload/no inference before model consent.
128frontendunitsPASS; both production buildsPASS. Source reviewer/implementer
catalog_frontend identified the cause; parent reviewed minimal diff, completed
production browser checks and visually inspected both modes. Evidence:
academic-image-regression-before, academic-image-regression-after,
academic-image-regression-after-production and academic-image-*-build.log.
Fresh hosted exact-source certification still required; rejected image not deployed.

## BL-162 — Commercial UI fixture retained superseded raw-image contract (P2, CI)

Hosted48287819800/7faa5db passed Academic, vector/quota PostgreSQL tests, image
security audits and four-role COD/browser journeys, then checkAssistantAndVideo
waited for the former 'Phân tích ảnh' button. Owner's approved Commercial upgrade
replaces raw upload with consent plus local embedding; the old mocked image-API
fixture supplied neither capability nor browser embedding. Update only this
UI-fault fixture to that approved contract; Academic assertions unchanged.
Fixture substitutes the pinned local-worker boundary, not production code or a
quality benchmark. It asserts no worker/request before consent; exact768finite
unitvector, four-field model pin and retained conversation in multipart; no file,
filename/dataURI/blob; first503 and second200 only after explicit retry; distinct
successful image reply and transparent local-similarity label. No real model or
provider download/inference. Existing conversation, responsive and every video
gallery assertion remain. Actual production Chrome executes the exact hosted
function at390/1440 with all assertionsPASS;128frontendunitsPASS. Evidence:
commercial-local-image-contract/results.json and commercial-image-contract-units.log.
Real CPU/recognition benchmarks remain separate; this UI fixture claims no
species accuracy. Full hosted certification is still required before LIVE.

## BL-163 — New Go advisories blocked the final full-image seal (P1, patched candidate)

Run48291457991/35f passed every regression, Academic/Commercial browser, wallet
restore, operational isolation, Go source/binary execution, P2, runtime and CI04
stage. Final seal correctly rejected8UNKNOWN findings representing6new CVEs:
CVE-2026-97044/97047 in x/net and stdlib, plus97048/97049/97050/97053 in stdlib.
Severity UNKNOWN remains blocking. No image was published/deployed from this run.
Official Go08Dec security release fixes these in Go1.27.5 and x/net0.64.0:
https://go.dev/doc/devel/release#go1.27.5 and reviewed Go vulnerability reports.
The official Go DB API still reports04Dec and its snapshot/OSV query returned0;
that result did not establish absence of newly published advisories. Fresh Trivy
and the official release independently exposed the residual gap. Freshness-only
exception was not used to waive any finding.

Upgrade only pinned Go builder to official1.27.5-alpine3.24 indexb06f2e2c...b968,
and x/net0.64.0 with checksum-database verification. Caddy source commit,
runtime Alpine, nonroot UID, UTC, auth, business code and DB migration unchanged.
Actual offline/readonly build measured CaddySHA015642816cacc8e0494941d9174a2538c1952f2eba1b7a934231df0432c45747;
all3strict binary pins and exact toolchain provenance checks updated accordingly.
Positive fixtures track the approved patched build; stale1.27.4 toolchain/stdlib
are explicitly rejected. No expected-finding, scanner, mode, DB timestamp or
policy deadline changed. Source-lock LF attributes stabilize Windows/Linux bytes.

Same fresh Trivy0.76.2 DB downloaded09Dec12:21UTC: actual old catalog image37ec
reproduces all8findings with Go1.27.4/xnet0.63.0; actual patched full image02a7b693
contains Go1.27.5/xnet0.64.0 and zero vulnerability/misconfiguration findings.
Both reports bind archive config+diffIDs; patched runtimeUID10001, binary checksum
and all162linkedmodules match source locks.136contracttests:132PASS/4Windows
Bash-onlyskips;14certificationtests independentlyPASS. Independent
final_release_check source/provenance reviewPASS. Evidence:
ai-local-release-20261209/go-security-upgrade/full-scan/receipt.json,
archive-bindings.json and contract-tests-final.log. Fresh full hosted certification
and GHCR readback remain required; no LIVE mutation occurred during this fix.

## BL-164 — Local image retrieval and role workspaces LIVE; license route 404 (P2)

Certified68dcc027/run48301262562 completed all5mandatory jobs and57named gates;
pre/post-pull full scans and actual OCI archive/config/layer/provenance qualified.
Encrypted checkpoint cod-68dcc02-20261209T131940Z has7authenticated artifacts;
isolated restore matched96originaltables55sequences47media44links14P2steps.
New pair deployed, then explicit one-transaction image migration added8pinned
SigLIP2Q4 vectors in a separate768Dnamespace. All original records, sequences,
financial projections and media bytes/permissions remained exact; provider calls0.
First transaction result was unknown; read-only reconciliation proved UNAPPLIED,
no other/prepared transaction and no original drift. No blind retry. Independent
review approved exact-transaction reattempt with immutable failed-attempt archive,
fresh proof binding, orphan fail-closed and sanitizedSQLSTATE. That transaction
exited0; complete schema/metadata/vector/delta comparison independently reviewed.
Original root cause remains unconfirmed, not classified as a data-loss incident.

At2026-12-09T13:51:06Z official aiflower.id.vn reopened with qualified pair;
DemoReadOnly/Recoveryfalse, original COD cohort after_order_id6 and limits kept.
Runtime readiness/soleAdmin1/step-up/financial limits and fresh full data equality
PASS before official ingress8081. Auxiliary domain stays8080. #4-#6 preserved;
payOS/PublicWallet/externalgeneration remainfalse. Independent final artifact,
reconciliation and thaw reviews by agent /root/final_artifact_gate; reviewer made
no LIVE calls. Runtime activation made no financial transaction.

PublicChrome390px passed actual catalog/sold/autocomplete reachability+keyboard,
then correctly failed model license GET404; do not label the complete browser gate
PASS. License texts are in the image but commercial Caddy routing excludes.txt.
Fix only explicitly allowlists three distributed license files. Existing unknown
text routes still404; no generic text/file exposure. Add real commercial-proxy
HTTP regression for all3license200/text/plain/expectedcontent and unknown404,
retaining all existing assertions. Local actual qualified image reproduces3x404;
mounted candidate Caddy config returns3x200 with exact committed license bytes,
unknownpaths404. Separate hosted qualification and LIVE readback still required.

Owner confirmed strictZDR. Official public registry refreshed13:44:16Z still has
no strict eligible zero-price vision endpoint; Meta free google-vertex/global
reports safety_retention=true. No customer input or inference sent. External AI
stays blocked; local retrieval is available, not a reliable species recognizer.
No new API purchase, GPU, Railway tier or infrastructure limit change.
Evidence: C:/AI-FLOWER.tmp/ai-local-release-20261209/{release.json,
image-index-migration.json,index-reconciliation-review.json,
index-thaw-independent-review.json,ai-local-upgrade-online.json,
private-endpoint-review/20261209T134416Z-receipt.json,license-hotfix/http-regression.json}.


BL-164 follow-up: run48318352417 correctly failed before certification/publication.
The new license test used Playwright APIRequestContext (Node DNS), which does not
inherit Chromium's synthetic pilot.flower.test host-resolver mapping. Failure was
ENOTFOUND, before any HTTP assertion; neither a runtime regression nor a waived
finding. Use browser page.goto for the exact same3license200/content assertions
and unknown404 expectations, sharing the existing fixture transport/TLS. Preserve
failed run/logs and rerun full hosted certification on the corrected candidate.


BL-164 closure (09Dec2026, LIVE frontend-only release): corrected55ba9a994379f7ec69d140b1e34aa0e85a8eec78
run48320373262/attempt1 passed all5jobs and57mandatory steps. Independent final
artifact review recomputed four authenticated archives, pre/post26report hashes
each, source/binary Go365/366events with0findings, full OCI config/diffIDs and
anonymous pulls. Controlled Go DB freshness exception remains16:59:59UTC; no
extension/waiver or scanner disabling. Exact-image localhost5path regression PASS.

Independent staged-patch review confirmed one non-destructive field only:
WEB source.image72cda859 ->6368956aee906047d60aca83abb4f1555241b9a96d5a386a8002d0f4969d0a5e.
Fresh exact reread preceded explicit Owner-authorized accept. New frontend
905497fd-3a3f-4ab8-8db1-a16978db8c4b SUCCESS15:02:51UTC. Actual post-readback PASS:
API4ee9a470/b70 unchanged, all70flags unchanged, same volume identity/capacity,
same commands/healthchecks, official8081/aux8080. No SQL, freeze or financial write.

Actual official Chrome390/1440 PASS catalog, sold labels, eight autocomplete
options all reachable, keyboard, no overflow, local-only capability and license;
runtimeerrors0/businesswrites0. Inspected real screenshot. Public three license
GETs200 with exact canonical Git SHA; two unknown text paths remain404. Public
homepage/readiness/capabilities200. P2license issue CLOSED for this exact release.
Model index remains8reviewed images in isolated768Dnamespace; no claim of reliable
species recognition or full-catalog model coverage. Protected legacy #4-#6 had
matched the complete checkpoint before reopening; no hotfix business DB write.

Latest official OpenRouter registry15:05:19UTC again returns strict_free_vision=[];
Meta free endpoint google-vertex/global reports safety_retention=true. Provider
activation remains BLOCKED for customer data, including generative Copilots.
No private inference, paid fallback, GPU, infrastructure tier or limit increase.
Evidence root: C:/AI-FLOWER.tmp/ai-local-release-20261209/license-hotfix/retry1/
{independent-final-release-review.json,staged-patch-inspection.json,
accept-source-result.json,frontend-only-after.json,public-browser/results.json,
public-license-http.json,public-ready-after.json}. Original first-transport cause
remains unconfirmed; reconciled migration receipt/data guarantees are preserved.

Operational test-fixture note (P3, resolved; no production code change): post-GO
catalog adapter unit tests depended on the real unreviewed sentinel remaining
present. Qualified sentinel removal exposed7state-dependent failures. Isolate
those tests under TemporaryDirectory with synthetic sentinel/baseline/command
fixtures; preserve every assertion and mutation mock. Targeted17tests+6subtests
PASS, including7SQLtransport/orphan tests; separate independent10catalog tests
PASS. Never recreate a blocking sentinel on the qualified/live operational folder
or weaken production gates to accommodate a unit fixture.


## BL-165 — Public units sold excluded complete historical payOS purchase (P2)

Owner ROUND3 explicitly changes the read metric: public purchased units are
independent of Seller settlement and new-write cohort. Independent agent
/root/final_artifact_gate made two scoped READ ONLY LIVE transactions at
2026-12-09T15:33:31.355770Z and15:34:22.122931Z, fresh bound to API4ee9a470,
WEB905497fd, ai_flower_commercial/system7710514030705856546/data_modeLIVE.
Product7 Christmas Wishes/order1/item1 has quantity1, delivered order+parcel+
delivery+job, verified line receipt1, exact captured payOS attempt/APPLIED
bank receipt and matching amount/reference/transaction, no financial cases;
its PLATFORM settlement also matches ledger/owner/Admin evidence. Order3's2
units FAILED and remain excluded. Old query rejects the real historical unit
because money_versionNULL, ID<=6, preactivation date, methodPAYOS, PLATFORM
custody and positive Seller credit. Never infer quantity from review1/rating5.
Reviewer evidence is the sanitized tool transcript, not a reviewer-created file.

Candidate READ projection now requires delivered goods, exact verified line
receipt, paid amount/status and source provenance. It admits legacyNULL without
rewriting money history; no new financial/write cohort. COD additionally requires
latest strict-JSON-boolean approved collection, actual Admin actor, correct maker
(assigned Driver/own Seller), linked job/delivery/parcel and exact goods+freight.
Prepaid payOS requires stored PAID attempt + exact APPLIED receipt/link/reference/
bank transaction. Wallet purchases require original matching completed debit.
Seller settlement is no longer a purchase prerequisite. Uncertain goods returns
are omitted; monetary refunds never invent returned quantities. Response evidence
states VERIFIED/PARTIAL/UNAVAILABLE/NONE distinguish a verified lower bound from
unknown history; a proven freight-only refund does not erase sold goods. Home,
Search, Shop, ProductDetail and AIProductCard use the same metric/status. No sale
schema, financial data, read/write guard or protected historical record changed.

63actual PostgreSQL16 TEST fixtures PASS, including legacyNULL payOS without
settlement, wrong amounts/bank transaction/REVIEW/missinglink, failed orders,
latest/corrupt boolean/actor/delivery/parcel evidence, quantity/return ambiguity,
constant-query catalog and unknown/partial display. SQLite fixtures also covered.
Tests formerly requiring public settlement/cohort intentionally follow Owner's
new public-read contract; financial-settlement and write-fence tests unchanged.

## BL-166 — Flower search treated rose phrase as pink substring (P2)

Old parse_query removed 'hoa' then matches('hong') searched palette/prose,
returning pink lilies/chrysanthemums/pine. Shared canonical taxonomy now extracts
flower phrases/synonyms before filler removal, distinguishes 'hoa hồng'/'hồng'
(species) from 'màu hồng' (palette), validates product flower metadata/explicit name
rather than marketing description, and uses word-prefix matching for incomplete
queries. Suggestions separate keyword/product/shop items and only canonical
flower labels, never long color prose as species. Public Search/autocomplete and
AI flower filtering share the parser; canonicalize Ly/Lan/Cúc/Tulip etc before
matching. Explicit màu hồng never establishes rose even as a separate component;
primary species uses the same comma/semicolon/slash/plus/ampersand separators.
Existing debounce/race/pagination/listbox controls retained. Thirteen
new taxonomy cases plus existing API/budget/privacy/scale regressions PASS.

## BL-167 — Commercial floating AI disabled; compact history unscoped (P2)

Commercial Layout suppressed the widget. Blindly restoring compact mode would
reuse the unscoped legacy history path. Candidate enables only guest/Customer
shopping routes, hides for menus and never covers cart/checkout/financial/backoffice.
Popup and /ai share the authenticated active thread; history keys and every entry
are account-bound. Unknown-owner legacy compact threads are never reassigned;
guest drafts stay memory-only, login resume is short-lived text only. Account
switch aborts in-flight requests, clears preview/objectURLs and resets render;
no image/blob/vector is persisted. No provider privacy/cost gate changed.

Rebuilt wide assistant with collapsible history, multiline composer, compact
preview/actions, explicit consent and real streamed byte/MB/% progress for weights
and cache verification (no synthetic progress). Model starts only after explicit
consent+send; timeout/cancel releases worker, verified cached weights reused.
Actual Chrome on isolated networkNONE/resource-limited/read-only source at
390/820/1440 executes real pinned ONNX CPU model; continuity, guest auth gate,
account switch isolation, no eager download, vector-only request, multiline,
no overflow/runtime errors and viewport-visible composer PASS. Parent and
independent reviewer inspected six screenshots. This verifies UX/inference,
not flower classifier quality; difficult holdout remains30%baseline and no new
classifier is enabled. OpenRouter private inference stays disabled.

## BL-168 — Operational policy blocks legitimate CRM draft/version actions (P2)

Owner-approved non-payment CRM writes had been omitted from exact SAFE_WRITES.
Open only POST /admin/crm/policies/drafts and /admin/crm/policies/{id}/confirm;
existing handler Admin/RBAC/version locks/approval checks stay authoritative.
LOYALTY confirm remains separate and blocked until its own qualified activation.
UI can load an existing policy into a NEW immutable draft, preserving prior
versions and effective dates. RFM validation rejects bool/fractional/nonpositive/
out-of-bound VND rather than accepting bool as int. Seller CRM now exposes real
buyer name+customer ID after the existing shop scope/404 check; email/phone/
address remain excluded from CRM, cross-shop orders/tickets remain excluded.
Actual ASGI valid/invalid/Admin/Customer/Seller/Driver draft-preview-confirm,
replay and loyalty/wallet denial fixtures PASS. No schema or automatic activation.

## BL-169 — Bounded freshness-only exception for the next commerce update

Owner explicitly authorized controlled GoDB freshness exceptions; new feature
release uses fresh official before/zip/after snapshot16:14:09Z. All three report
modified2026-12-04T21:12:45Z; archiveCRC PASS, SHA2852263518bdd713669e9933f20b63e6574d361ef7849c77df4038d806bdbe80,
metadataSHA221afcad677012a3f68ac331ec309dc9d1fe847647c6acf938c5680988e7da84.
This is observed integrity over verified canonical HTTPS, not an upstream signed
checksum. Go official documentation says modified is not a wall-clock freshness
measure (https://go.dev/doc/security/vuln/database). Upstream still unpublished
newer snapshot; residual risk remains missing/unpublished advisories. Independently
queried current OSV for171source modules including actual patched Go1.27.5,
toolchain1.27.5/xnet0.64.0:0findings at16:14:39Z. This supplements fresh hosted
Trivy plus source/binary scans; neither absence alone proves no vulnerability.

New exception policy OWNER-COMMERCE-20261209-FRESH-UPSTREAM-4H applies only to
explicit official release branch from2026-12-09T16:15:00Z through20:14:59Z;
receipt age<=4h, exact run/context, immutable before/archive/after bytes, no-cache
HTTPS/no redirect, source+binary/Trivy and all-finding rejection retained. No
fake timestamp, skipped scanner/finding or automatic renewal. Synthetic test
clock moves into the new window; expiry/tamper/wrong-branch rejection expectations
unchanged. This does not expire or disable the website; it bounds new artifact
qualification. Existing release remains online; no operational flags changed.

Group1 evidence root C:/AI-FLOWER.tmp/commercial-management-20261209/: live
rootcause in reviewer tool transcript, postgres-catalog.log, frontend-unit.log,
browser-run.log, browser/results.json and six consent/assistant screenshots,
go-upstream/20261209T161409Z-receipt.json and osv-current.json. Independent review
is scoped to this diff; full hosted CI/GHCR/exact artifacts and LIVE readback are
still required. No claim that all Admin/moderation/voucher/payOS/classifier work
is complete. Preserve remaining Owner requirements across incremental releases.

Final scoped independent review by /root/final_artifact_gate identified two
additional P2 taxonomy edges: comma-separated explicit pink color inferred rose;
primary flower split only commas while taxonomy allowed other separators. Both
root causes fixed using shared component splitting and excluding explicit color
phrases. Final local evidence: backend-affected-final.log 110passed/17subtests;
taxonomy-final.log 13passed after these fixes; frontend-unit.log131passed,
0failed/0skipped, including PARTIAL/UNAVAILABLE/NONE sales labels. PostgreSQL
63passed and actual browser six screenshots retained. This is pre-release
validation; hosted exact-SHA CI and deployed official-domain verification pending.

## BL-170 — Full CI exposes AI query overhead and catalog reference mismatch (P2)

Exact candidate45963286a7b34c410505d00f89acf44b28ca3a0f/run48348681062
FAILED and is never qualified/deployed. Backend had two failures: minimal primary
flower projection lacked optional color, and added public-sales reads exceeded
local-image ALL-SQL query ceiling (11 > 8). getattr optional palette and grouped
sales CTE now preserve the original <=8 assertion. Verified lines are unchanged;
UNION ALL zero-unit uncertain rows then SUM/MAX retains variant/product lower
bounds. Local visual product query outerjoins one aggregated row per product,
retains all loaded IDs/evidence and avoids extra per-response/card sales reads.

QA10 PostgreSQL baseline called the serializer without purchase evidence whereas
candidate passed authoritative sales, causing null-versus-NONE0 JSON mismatch.
Both comparison paths now provide the Owner-approved same evidence projection.
Exact full payload equality, row counts, pagination and candidate query count
strictly below baseline remain unchanged. No expected financial result or query
threshold relaxed. Actual local networkNONE PostgreSQL:63tests PASS; focused
SQLite/API129tests PASS. Standalone original QA10 function on verified isolated
1k/10k catalogs PASS for all original assertions; selective10k seven SELECTs vs
baseline83, public paginated24rows sixSELECTs. This is supplemental function
execution, not the guarded hosted integration acceptance, which must rerun.

Independent /root/final_artifact_gate reviewed the SQL, origin/receipt/payment
semantics, lower-bound/uncertain states, eager Product join, budget and QA10
reference change: GO for next commit/fullCI only. No provider, financial writer,
cohort, schema or LIVE flag changed. Full failure evidence retained under
C:/AI-FLOWER.tmp/commercial-management-20261209/release-group1/hosted/run-48348681062/;
local ci-regression-fix.log, postgres-catalog.log and postgres-qa10-standalone.log.

## BL-171 — Generic public catalog search repeatedly inferred flower taxonomy (P2)

Exact4bbbf46184c1e26566fccb90393a7b6bdcd655b9/run48351064836 failed
actual HTTPS catalog benchmark at unchanged360-second deadline. 10k selective
query p95~4084ms, parallel3~12381ms. Backend units, secret scanning, PostgreSQL
catalog equality/SQL benchmark, encrypted restore, four-role finance/concurrency,
media-replacement and payout fixture tests preceding this failure passed; no
artifact qualification, GHCR promotion or LIVE deployment followed the failedrun.

Root cause: matches() always scanned flower aliases for each catalog row, even
when every term was ordinary text, explicit palette or empty. Only canonical
species and mixture branches need that work. Lazy classification preserves the
same predicates and exact result IDs; no timeout/query threshold/expectation was
relaxed. New regression spy proves generic/palette/empty queries never invoke
product_species. Focused140tests+17subtests PASS in networkNONE/read-only/emptyenv
bounded sandbox, including existing AI8-query and Go policy checks. Isolated
10k matcher medians before/after: doquyen3807/142ms, trangtri3765/154ms,
mauhong3768/136ms; same result IDs in all samples. These are CPU matcher numbers,
not actual HTTP acceptance; full hosted HTTPS benchmark remains mandatory.

On10Dec fresh01:48:46UTC canonical HTTPS/no-redirect/no-cache before/archive/after
again returns modified2026-12-04T21:12:45Z. ArchiveSHA2852263518bdd713669e9933f20b63e6574d361ef7849c77df4038d806bdbe80,
metadataSHA221afcad677012a3f68ac331ec309dc9d1fe847647c6acf938c5680988e7da84;
ZIPCRC4892entries PASS. FreshOSV171exact pinned modules including Go1.27.5stdlib/
toolchain+xnet0.64:zero findings. These downloads justify a separately manually
reviewed bounded policy OWNER-COMMERCE-20261210-REVIEWED-UPSTREAM-4H, only
02:00–05:59:59UTC10Dec. Previous exception expired; failed oldrun cannot be
qualified. Owner's ongoing explicit controlled-freshness authority applies.
Independent /root/final_artifact_gate verified source delta, download hashes/CRC,
OSV and24policy/taxonomy tests: GO for new commit/fullCI only. No automatic
renewal/fake timestamp/scanner or finding waiver. Fresh exact-run downloads and
source/binary/Trivy gates must pass within the new window. Residual unpublished/
delayed upstream advisory risk persists; OSV shares possible feed gaps.

Evidence: C:/AI-FLOWER.tmp/commerce-release-20261210/{affected-tests.log,
matcher-benchmark.log,20261210T014845Z-receipt.json,osv-current.json}; prior
failure logs remain under commercial-management-20261209/release-group1/retry1/.
LIVE API4ee9a470 and WEB905497fd remain SUCCESS with original images/controls.
Separate payOS WIP in commercial-management worktree is excluded from this diff.

## BL-172 — Financial browser regression retained superseded shopping AI contract (P3)

Run48451830358/exact67b3b7a933d4b9b916e71626fe215af276cd6b02 FAILED
W041 browser assertion 'Unexpected AI overlay on /'. Owner ROUND3 explicitly
restores floating AI on shopping routes. The old blanket route assertion still
expected zero controls on home/search/sellers. Actual HTTP catalog benchmark now
passes:10k selective p95=256.4ms single/872.6ms parallel3; broad24rows508.2/
1587.8ms; blank52.3/269.2ms. This proves the prior performance fix at actualHTTP,
not that the overall failed run or artifacts are qualified. No deployment.

Update only the obsolete shopping-route test contract: require exactoneFAB,
popup initially closed, keyboard Enter open/close, and no AI controls while the
navigation dialog is open. Preserve verbatim all11wallet viewport/reflow absence
checks, cart/checkout/messages/profile/settings absence, full-AI navigation/focus,
and every monetary/funding/refund/ledger/approval assertion. Menu-close is scoped
to actual dialog to distinguish the header's same-named toggle. No test disabled,
financial expectation relaxed, scanner altered or production code changed.

Independent /root/final_artifact_gate verified Owner authorization, actual diff,
node syntax, original failedrun and isolated real Chromium390/820/1440 retained
results:GO for test-only commit/fullCI. Additional mobile menu keyboard navigation
focus to fullAI heading PASS in same networkNONE/read-only/emptyenv bounded
browser, with real localONNX inference/consent/account isolation unchanged. New
route-browser evidence under C:/AI-FLOWER.tmp/commerce-release-20261210/route-browser/.
Prior failure reports under release/hosted/run-48451830358/. Existing Go exception
02:00–05:59:59UTC10Dec unchanged; new run must satisfy every exact-artifact gate.

Public metadata refresh02:22:05UTC10Dec still finds strict_free_vision=[]; only
freeVision entry inZDRregistry is Meta Muse Ember1.1 ongoogle-vertex/global with
safety_retention=true. No customer/private inference, paidfallback, GPU, tier or
infrastructure limit change. Current indexed local similarity remains8public
images and does not claim flower classifier quality. Metadata public GET only,
zero inference calls; private-endpoint-review/20261210T022205Z-receipt.json.


## BL-182 — Hosted Browser test nhầm link điều khoản (P3, FIX IMPLEMENTED; HOSTED RECHECK PENDING)

- Candidate gốc: `f78bb9918553cc55e385316a8a5f94cdef5592ce`. [Hosted run](https://github.com/phucd3/AI-FLOWER/actions/runs/48594607674), regression job `149323605206`, thất bại tại `frontend/e2e/commercial-release.mjs:479`: locator link điều khoản khớp cả notification mới và footer.
- Sửa nguyên nhân trong worktree `codex/uiux-release-readiness`: giới hạn locator vào `#notification-panel` đang mở. Giữ nguyên kiểm tra cả bốn vai trò, nội dung/href `/terms`, hai banner đã bỏ, cùng mọi assertion tiền/quyền. Không đổi expected result hoặc bỏ test.
- Raw log đã redaction: `C:/AI-FLOWER/output/uiux-release-readiness/hosted-failed-job-149323605206.log`. Chưa gọi hosted gate PASS cho revision sửa lỗi khi chưa có run mới.

## BL-183 — Chi tiết nghĩa vụ hoàn tiền chưa đủ trường gây HTTP 500 (P2, CONFIRMED; REGRESSION PENDING)

- Browser→HTTPS→Caddy→FastAPI→PostgreSQL trên cặp image f78, dữ liệu TEST dùng một lần: GET `/delivery-incidents/4` và `/5` trả 200; `/6` trả 500. Đây là ID fixture tổng hợp, không phải gọi nghiệp vụ ghi trên hồ sơ LIVE.
- Source `_incident_case_views` giả định mọi `request_key` có hậu tố số và `details` luôn chứa channel/goods/freight. Fixture liability đang chờ có `cancel_unfulfilled=true` và chỉ metadata nhận diện TEST; phép parse không có đường đọc an toàn cho hồ sơ thiếu dữ liệu.
- Hợp đồng sửa: giữ nguyên bản ghi, trạng thái, tiền và ledger; biểu diễn trường thiếu là chưa xác minh và khóa quyết định, không suy diễn số tiền 0 hoặc xóa nghĩa vụ. Thêm regression đọc hồ sơ thiếu dữ liệu và xác nhận không có write.
- Bằng chứng: `output/uiux-release-readiness/cod-delivered-readiness2/admin-approval/admin-approval-results.json`; sáu nhóm onboarding khác và DB committed readback PASS. Lỗi này giữ Admin-detail gate FAIL tới khi chạy lại đạt trên image revision mới.

## BL-184 — Capability sự cố chưa phản ánh policy writer đang khóa (P2, SOURCE/API CONFIRMED; BROWSER RECHECK PENDING)

- Trên COD TEST mới đủ cohort, POST request và POST review sự cố (có step-up token gắn đúng path/fingerprint) đều trả 403 theo `ProductionWritePolicy`; GET detail vẫn cấp các cờ review từ state/role mà chưa mask theo policy đó. Backend vẫn chặn writer, chưa chứng minh vượt quyền hay ghi tiền.
- Sửa theo từng capability của sự cố và giải thích lý do khóa ở UI. Không mở thêm `SAFE_WRITES`/`COD_WRITES`; không tắt `business_write_allowed` tổng vì COD direct settlement/dispatch hợp lệ có hợp đồng riêng.
- Lượt Browser f78 ghi trace API thật nhưng test UI dừng do selector `incidentHistory` trùng UL/OL; không báo PASS hoặc coi đây là bằng chứng đã click nút xử lý thành công. Harness sẽ chọn đúng UL và kiểm cả summary khi details thu gọn; không nới hợp đồng closed-policy.
- Bằng chứng: cùng `admin-approval-results.json`, HTTP trace cho parcel TEST mới; source diff/receipt được giữ riêng. Cổng vẫn mở tới regression API+Browser trên revision sửa lỗi.

## BL-185 — Thu bằng chứng PostgreSQL TEST gặp lỗi wrapper (P3, LOCAL HARNESS FIXED AND RETESTED)

- Các lượt đầu bị Docker local log-driver yêu cầu `compress=false`, khác cú pháp GNU/BusyBox timeout, thiếu HBA peer trên network fixture và Docker `cp` không đọc được artifact tmpfs. Đây là lỗi môi trường/harness, không phải test ứng dụng được bỏ qua.
- Giữ nguyên mọi lượt thất bại, bổ sung timeout hữu hạn tương thích, HBA chỉ đúng DB/user trên network internal mới, keepalive hữu hạn và đọc artifact qua fd no-follow/regular/nlink/size checks. Không đổi source f78 hoặc assertion.
- Receipt mới `skip-analysis/pg-run-20261210T165440Z-57aca799d32d/run.json`: dispatch 68, payOS protocol mock 38, image-vector 36, operations 14 PASS; 0 FAIL/ERROR/SKIP. Map đủ 52 SKIP gốc thành 52 ca thực thi PASS trên PostgreSQL16, installed `/app` hash-match exact f78, cleanup PASS. 156 ca targeted có trùng các ca đã PASS trong full suite; không cộng thành số test duy nhất.
- Full Backend mới f78: 1.535 PASS, 52 SKIP, 54 subtests PASS, 0 FAIL. Danh mục gốc, JUnit runtime và các hash đều ở `C:/AI-FLOWER/output/uiux-release-readiness/`; SKIP gốc không bị sửa thành PASS trong log.

### Các cổng release còn mở tại lượt readiness này

- Go vulnerability DB chính thức tải lại `2026-12-10T16:33:41Z`, modified `2026-12-04T21:12:45Z`, age 139,35h, vượt policy48h; hạn cũ `2026-12-06T21:12:45Z`. Không có hạn hiệu lực mới. Đây là scanner DB, tách với PostgreSQL backup/restore.
- Read-only LIVE xác nhận baseline b8 và đúng immutable pair, 70 cấu hình không secret, 47 media files, schema và 32 protected-history projections khớp baseline. Migrator vẫn NOLOGIN. Các kiểm tra này không phải backup/restore mới và không chứng minh quyền đăng nhập migrator; không mở quyền migrator trên LIVE.
- Harness checkpoint đã chứng nhận hiện yêu cầu maintenance/freeze LIVE; không chạy khi cần giữ COD ON và chưa có cửa sổ vận hành mới. Chưa có adapter hot-backup DB/media đã được chứng nhận. Cổng PostgreSQL backup/restore mới BLOCKED, không làm mới timestamp bằng chứng cũ.
- BL-173 P2 handoff/502 vẫn OPEN. Registry chưa publish, digest candidate GHCR chưa phát hành; UI branch bị loại khỏi publication scope theo policy. payOS merchant/provider/reconciliation/late-money/refund readiness BLOCKED độc lập; Public Wallet giữ khóa. Không migration/deploy LIVE hoặc giao dịch tiền thật trong lượt này.

Pre-commit regression trên bản sửa đóng băng: patch-run-20261210T170607Z-b5ca25 đạt 58 PASS, 2 SKIP PostgreSQL, 42 subtests PASS. Hai SKIP không được tính PASS và sẽ chạy trên fixture PostgreSQL của revision mới. Có 18 regression cases mới cho incomplete/non-finite/mismatched liability và policy capability; không đổi assertion/expected gốc. Security/financial source review bởi agent khác ghi tại C:/AI-FLOWER/output/uiux-release-readiness/independent-final-revision-review.md; mọi image/Browser/hosted gate của revision mới vẫn phải chạy lại.

## BL-186 — Nút đóng modal sự cố xuống dòng trên mobile (P3, CONFIRMED; IMAGE RECHECK PENDING)

Reviewer độc lập phát hiện ở ảnh TEST exact03972bf: candidate-03972bfbc516/cod-delivered-final/admin-approval/incident-historical-locked-390.png. Mã đơn dài làm flex-shrink ép chữ Đóng thành hai dòng. Sửa riêng CSS: tiêu đề co và ngắt chuỗi dài; nút không co, không wrap, hitbox tối thiểu64×44px. Không đổi Backend, schema, tiền hoặc quyền. Thêm kiểm tra Browser label một dòng, hitbox và viewport tại các ảnh modal1440/390/820; không dùng ảnh039 làm PASS cho bản sửa này. Candidate phải có SHA/image/hosted receipt mới; các bằng chứng Backend039 chỉ được mang sang khi hash source/dependency trùng và được ghi rõ phạm vi.

## BL-187 — Hàng đợi dùng dữ liệu cũ khi vào tab (P2, CONFIRMED; HOSTED RECHECK PENDING)

Hosted5010 run48603518281 regression149356001736: Seller POSTrequest thành công, GETqueue của Admin xác nhận có parcel/PENDING, nhưng UI chờ mãi nội dung yêu cầu mới tại commercial-release.mjs835. useIncidentQueue trước đây bật từ lúc dashboard mount; vào tab không đổi enabled nên không reload. Sửa Admin/Seller chỉ bật hook khi tabincidents đang mở, dùng cơ chế abort/load sẵn có; không thêm writer/polling/quyền. Giữ nguyên assertion gốc và mọi bước step-up/amount; bổ sung regression vào tab lần hai sau Seller bổ sung để thấy dữ liệu mới. Log FAIL5010 retained tại output/uiux-release-readiness/candidate-5010c8d6b119/hosted-failed-job-149356001736.log. Backend/schema/dependencies không đổi. Chưa coi hosted PASS tới run mới đạt.


## BL-188 — Thiếu thông báo trạng thái tại ví tài chính sau khi bỏ banner toàn cục (P2, CONFIRMED; REVISED IMAGE RECHECK PENDING)

11/12/2026: hosted run48795426977 attempt2 trên df6 đạt regression, Backend unit và secret scan; immutable image certification dừng tại operational-launch.mjs. Authenticated artifact w07-operational-browser có SHA-256 10e9b370f8653da24097bc6bfd51eddaee5dd5beaea4d474ba0fed2c7fe72334. Failure JSON: Seller1440/provider-return/TimeoutError, không HTTP lỗi; Customer1440 trước đó PASS. API operational isolation75checks và inventory89checks đã PASS. Không coi chứng nhận image hoặc GHCR là PASS.

Nguyên nhân: yêu cầu UI/UX đã loại banner vận hành toàn cục. Customer Wallet có PaymentAvailabilityNotice theo ngữ cảnh, nhưng SellerFinance, DriverWallet và AdminSellerFinance chưa có; bài Browser vẫn chờ nội dung trạng thái trước khi kiểm boundary. Khi mode GET lỗi, người dùng trong các khu vực này cũng thiếu thông báo trạng thái lỗi tại chỗ dù guard vẫn từ chối thao tác. Không phát hiện unlock, sai tiền hoặc ghi lịch sử từ lỗi trình bày này.

Sửa nguyên nhân: dùng lại PaymentAvailabilityNotice đúng một lần trong từng panel ví/đối soát tài chính; component trả null trên Academic. Không đưa banner trở lại Layout hoặc dashboard chung. Browser mở tab Thu nhập để kiểm đúng ví Driver, scope thông báo vào panel liên quan, giữ nguyên câu trạng thái mong đợi và mọi assertion link/QR/action bị khóa, fieldset disabled, ledger đọc được, mode-network-failure fail-closed, no forbidden reconcile, không pageerror/HTTPerror/overflow. Thêm kiểm đúng một thông báo theo ngữ cảnh và không có hai banner toàn cục. Backend, giá/tổng tiền, capability, step-up, audit, flags, dependencies, migrations và guard #4–#6 không đổi.

Đây là bổ sung context/status phù hợp yêu cầu bỏ banner toàn cục, không bỏ/nới assertion nghiệp vụ để vượt CI. Cần source review riêng, Browser trên image revision mới, build/scan/hosted/immutable gates mới. Kết quả df6 trước đó giữ đúng SHA/image/time, không restamp. Checkpoint PostgreSQL/media mới và BL-173 vẫn BLOCKED; chưa publish/deploy LIVE, mở payOS/Wallet hoặc dùng tiền thật.


## BL-189 — Hồ sơ đối soát thiếu số tiền hiển thị NaN và tổng chưa xác định (P2, CONFIRMED; REVISED IMAGE RECHECK PENDING)

Reviewer riêng /root/skip_inventory phát hiện trên ảnh real fullstack candidate e506: operational-final/ADMIN-1440.png, thẻ REFUND fixture-only có Tiền hàng, Phí giao và Tổng hoàn hiển thị NaN ₫. Ảnh/receipt gốc và finding E506-RUNTIME-01 lưu tại independent-e506-runtime-review.md/json trong evidence readiness. Không suy ra đây là phản hồi trực tiếp LIVE. Source fixture cố ý không có goods/freight; API projection giữ raw details; money(Number(undefined)) và cộng hai Number(undefined) tạo NaN. Null có thể bị Number(null) biến thành0 không đúng ý nghĩa unknown. Bằng chứng nguyên nhân dựa source/fixture, không gọi là packet capture.

Sửa root cause tại ReconciliationCase bằng helper projection thuần: thiếu/null/malformed/nonfinite giữ unknown; tổng REFUND chỉ được biết khi cả hai thành phần đã biết; funding_return thiếu thành phần không được coi là đủ tiền. Giữ công thức làm tròn lịch sử cho số hữu hạn hợp lệ, phân biệt0 thật, giữ số lẻ lịch sử và không suy entitlement từ giá danh nghĩa. Giá trị vượt độ chính xác cents an toàn được giữ ở diện cần đối soát thay vì tính số xấp xỉ để quyết định. Formatter chỉ scope vào case, không thay data/ledger hay toàn bộ formatter tài chính khác.

Khi dữ liệu chưa đủ: hiển thị Chưa xác định cùng lý do, khóa riêng option phê duyệt/xác nhận tiền, khóa submit nếu lựa chọn tiền bị stale và kiểm lại trước gọi API. Các lựa chọn yêu cầu bổ sung/từ chối còn chịu FinancialActionBoundary và Backend policy cũ; không mở quyền mới. Tổng ngân sách đưa vào confirmation cũng dùng projection đã kiểm, không cộng undefined. Backend vẫn tự quyết định số tiền; không thay capability, one-Admin, step-up, audit, giá, flags, migrations, dependencies hoặc #4–#6.

Regression mới kiểm thiếu/NaN/Infinity/sai kiểu/empty,0 thật, integer string lớn khi chỉ format, fraction lịch sử, tổng thiếu một phần, fallback non-refund và budget thiếu/overflow. Cùng financeW04/operationalMode hiện hữu đạt14 PASS,0SKIP. Browser operational thêm kiểm đúng case f*32 của TEST:3giá trị unknown, option tiền tự disabled (không chỉ dựa fieldset cha), không NaN/Infinity. Không bỏ assertion cũ hoặc sửa fixture để che lỗi.

Run hosted48805680464 của e506 được hủy có journal do defect đã xác nhận, không được gọi PASS hoặc publish. Candidate sửa tiếp theo cần source review riêng, Browser image mới và full hosted/immutable gates mới. Kết quả e506 PG174PASS/52closure, Admin8 và operational8 vẫn là bằng chứng đúng phạm vi cũ; chúng không phủ nhận lỗi nhìn thấy trên ảnh. Checkpoint PostgreSQL/media mới, BL-173 và payOS independent blockers vẫn mở. Chưa thay LIVE/Academic hoặc dùng giao dịch tiền thật.

## CI-QA07-01 — Harness tài chính không tải lại danh sách sau 429 (P2, CONFIRMED; RECHECK PENDING)

13/12/2026 ICT: hosted run [48996939380](https://github.com/phucd3/AI-FLOWER/actions/runs/48996939380) trên ccb3e923911ce0da5713fa583ba51f295ddf75e9 thất bại ở finance-qa07-postgres.mjs khi chờ select trạng thái rút tiền. Backend unit, secret scan và đối chiếu đủ 52 node từng SKIP bằng PostgreSQL của cùng run đã đạt; toàn run vẫn FAIL, GHCR/post-pull chưa được chứng nhận.

Reproduction trên Docker Desktop TEST mới, PostgreSQL riêng, fixture tổng hợp và cặp image dee3a2c có backend/app và frontend/src trùng ccb3e923: cố định thời điểm bắt đầu trong cửa sổ tần suất thực, ghi nhận GET /admin/finance/withdrawals và /admin/finance/drivers trả 429. UI hiển thị thiếu dữ liệu; hàng và select đều không tồn tại. Harness cũ đợi 61 giây sau lần đọc thất bại nhưng không tải lại, rồi timeout. Lượt chạy ở cửa sổ khác đạt Seller trước khi gặp cùng tình huống Driver. Log và ảnh giữ tại output/website-business-qa/online-qualification/finance-focused-red và finance-diagnostic. Không suy từ kết quả này ra lỗi số tiền, mất dữ liệu hoặc lỗi trên LIVE.

Sửa harness: bắt chính xác GET danh sách của đúng vai trò; nếu 429 phải thấy thông báo tương ứng, kiểm Retry-After nguyên trong 1–60 giây, chờ rồi tải lại trang một lần và buộc GET 200. Mọi mã lỗi khác hoặc lần đọc lại thất bại vẫn FAIL. Giữ toàn bộ assertion số dư, một khoản giữ/một lần chi, khóa idempotency sau mất phản hồi, xác minh thụ hưởng, step-up và ba chuyển trạng thái. Không retry POST hoặc thay rate limit. Cần chạy lại browser thực tế và Hosted CI cho revision mới; chưa gọi PASS trước bằng chứng đó.

Mã ứng dụng, schema, dependency, runtime config và hai image LIVE không thay đổi. C439 vẫn có chứng nhận lịch sử riêng; revision CI mới không kế thừa 18/20. Production checkpoint và BL-173 còn BLOCKED. Root tự review riêng diff tài chính/bảo mật của bản sửa harness này; reviewer agent hiện không khả dụng vì giới hạn sử dụng, nên review độc lập cho phần mới còn thiếu.

### CI-ADMIN-01 — Thiếu đường dẫn bằng chứng COD trong step Admin (P2, CONFIRMED; SOURCE FIXED, CI PENDING)

Review độc lập mới bởi /root/qualification_review phát hiện step Business QA Admin navigation ở 5a546e20 chỉ khai báo BUSINESS_ADMIN_EVIDENCE. Parent fixture của cod_only bắt buộc COD_BROWSER_EVIDENCE sau browser, nên sẽ KeyError. Probe local đã cấp biến này, chỉ chứng minh được phạm vi env đầy đủ. Bổ sung rõ COD_BROWSER_EVIDENCE tại thư mục con cod của cùng artifact business-admin-browser; không đổi ứng dụng hoặc assertion. Run 49001721269 được hủy chủ động có receipt do finding đã xác nhận, giữ log và artifact đã đạt, không gọi toàn run PASS. Backend và exact 52-node PostgreSQL closure của run đó được giữ đúng SHA cũ.

Reviewer độc lập đã kiểm diff CI từ dee3a2c, branch/manual-publication guards, pair binding, PostgreSQL closure và GET 429 recovery: chưa thấy nới assertion/gate hay retry POST. Bản sửa env cần bind review vào commit mới và chứng nhận Hosted/immutable/GHCR/post-pull thực tế trước kết luận. Review nguồn không thay nghiệm thu Railway hoặc phê duyệt vận hành.

### CI-VOUCHER-01 — Fixture voucher tìm tag PostgreSQL chưa tải trên immutable runner (P2, CONFIRMED; RECHECK PENDING)

Run 49002427186 tại e5e1163bb0ce208efd033c52aae074243098ad55 đạt regression, Backend unit, secret scan và exact 52-node PostgreSQL closure (174 ca chọn đạt). Job immutable đạt operational/COD và Admin14/14 bằng đúng pair E5, sau đó thất bại trước khi khởi tạo PostgreSQL cho voucher. Log lưu tại output/website-business-qa/online-qualification/hosted-49002427186-150733239059.log; GHCR post-pull SKIP, không có chứng nhận pair E5 hoàn chỉnh.

Nguyên nhân xác định từ control flow và Docker pull: immutable runner chỉ tải pgvector theo digest sha256:484e838076e04939d27d3e176e91c86eea96236126023be8d3059761122e579f. Nhánh operational/cod dùng digest, nhưng voucher_evidence dùng tag PG_IMAGE với --pull never; tag chưa có trong runner. Sửa lựa chọn fixture để voucher_evidence cũng dùng OPERATIONAL_PG_IMAGE đã pin. Nhánh test cũ khác giữ hợp đồng hiện hành, không thay ứng dụng/schema/runtime cloud hoặc bất kỳ assertion nào. Cần probe voucher thực tế và full certification đúng revision mới. Không gọi Docker init FAIL thành test nghiệp vụ PASS, không dùng pair ID E5 làm GHCR digest.

### CI-STARTUP-01 — Form đăng nhập đôi khi không xuất hiện trong Chromium TEST (P2, OPEN; CAUSE UNCONFIRMED)

Run49007255498 tại3a81932b attempt1 dừng ở academic-ai.mjs:23, input email timeout30s. Backend/secret và closure52node/174ca đã đạt. Lượt rerun-failed-jobs một lần trên cùng SHA giữ log cũ: regression đạt, nhưng immutable COD failed-return dừng login-CUSTOMER cùng kiểu timeout. Artifact16633032295, zipSHA2569029e5757b1633f1e7717378f36ae481b90f88f131d19bb8f34e26293b0471da có ảnh trang trắng và failure.json. http_trace rỗng chỉ phản ánh helper request của harness, không chứng minh trình duyệt chưa tự gọi asset/API. Không có giao dịch COD của hành trình thất bại trước login.

Review riêng /root/blank_login_review chưa tìm được nguyên nhân từ entry/build/Caddy: /assets dùng file_server; ErrorBoundary chỉ chạy sau React mount; Commercial fixture đã épHTTP1 nên không thể kết luận chỉ lỗiHTTP2. Probe TEST chỉ guestGET bằng pairdee3 có sourceapp trùng3a đạt48context Windows và48context Linux trong một browser mỗi lượt; lượt riêng20freshLinuxprocess cũng đạt. Kết quả theo số dòngbrowser.json, không dùng nhãn48hardcoded cuối log fresh20 để tăng số đếm. Chưa tái hiện nguyên nhân. Không sửa ứng dụng, nới assertion, thêm reload hoặc retry để che lỗi này.

Bổ sung telemetry vào hai browser harness để lần lỗi có pageerror/requestfailed/crash/disconnect, document/script/CSS status/MIME/content-encoding, DOMreadyState/rootChildren/emailInputs và đường dẫn entry. Capped200events; không lưu headers, request/responsebody, DOMtext, cookie/storage hoặc query. Credential fixture được che. Catch chỉ lưu chẩn đoán rồi ném lại lỗi gốc; test vẫn FAIL. Review riêng phát hiện hai lỗi trong bản chẩn đoán nháp: data/blob URL có thể đi vào metadata và DOMread có thể treo khiến chậm ném lỗi gốc. Đã loại nonHTTP URL, xử lý URL IPv6 không lộquery và giới hạn2s từng DOMread/filewrite. Năm test bảo mật/chẩn đoán đạt cục bộ, gồm renderer treo và bảo toàn identity của lỗi gốc. Đây là cải thiện quan sát, không gọi là sửa nguyên nhân hoặc đóngCI-STARTUP-01. Cần CI trên revision mới và review độc lập trước kết luận; GHCR/post-pull vẫn chưa chứng nhận.


### BL-199–BL-203 — Final website blocker closure (13/12/2026, TESTED local; revision certification PENDING)

Baseline E811/e8114d53f7a87aeac96edb093db809b4ae899ab8 remains certified by official CI49076833445. New application fixes below require a separate commit, full regression/security scans and immutable/GHCR/post-pull certification. No evidence is inherited to a new SHA. LIVE b8 and Academic are unchanged; COD ON, Demo OFF, payOS/Public Wallet LOCKED. No cloud write, deployment, migration, domain move, paid resource or real transaction occurred.

- **BL-199 P2 — Incomplete saved-address coordinates.** Exact E811 real HTTP/PostgreSQL TEST accepted latitude-only POST201 and longitude-only PUT200, persisting a NULL counterpart. Frontend already required paired axes. Add the paired-axis validator only to CustomerAddressIn. Both absent remains valid; output schema and historical rows remain readable. Rejections return422 and preserve complete row snapshots. Do not add a production constraint or normalize historical data.
- **BL-200 P2 — Concurrent first default addresses.** Exact E811 PostgreSQL interleaving committed two distinct default addresses for one customer. Serialize all address-book writers on the owner User row, including create/update/delete and post-rollback duplicate recovery, before acquiring address locks. Match checkout User→address order. Move new-address default clearing after duplicate reconciliation. Regression covers POST/POST, PUT/PUT, POST/PUT, duplicate promotion, unrelated owner concurrency, owner/RBAC and unchanged rows on denial. This is an API-writer invariant, not a new direct-SQL unique constraint or historical repair.
- **BL-201 P2 — Malformed HTTP error body hides status and exposes JavaScript error.** Actual request implementation and E811 Browser TEST reproduced login401/429/500 with JSONnull displaying Cannot read properties of null. Detail arrays containing null also crashed parsing. Normalize the error object and message list, preserve status/Retry-After/code, valid voucher validation metadata and vision reason; use Vietnamese fallback instead of serializing unknown objects. No POST retry was added.
- **BL-202 P2 — Malformed social-links data crashes Settings.** E811 image renders ErrorBoundary fallback on missing/wrong-type linked/providers in /auth/social/links200. This is Settings, not cold Login or the original CI blank page. Only retain two validated arrays of strings before rendering SocialConnections. SocialLogin email/password stays usable for providernull/missing/wrong-type/429/500.
- **BL-203 P3 — Customer logout navigates before cleanup.** E811 Customer login204/me200/logout204 can finish on public guest homepage rather than /login. Delaying the original browser logout request450ms reproduces it: Layout/Settings navigate while Store's user is still set and Login redirects home. Both callers now await a successful same-session completion. Store returns a boolean and refuses to clear a newer token/marker. Ordinary logout401 cleanup belongs to logout; other protected401 still expires normally. SESSION_CHANGED reload and SESSION_REPLACED redirect keep dedicated ownership;503 keeps the current account and displays a Vietnamese notice.

Evidence: [address RED](C:/AI-FLOWER/output/website-business-qa/online-qualification/address-qualification-e8114d53-dda90b8fdf3fa6a3.json), [address GREEN3/0/0](C:/AI-FLOWER/output/website-business-qa/online-qualification/address-qualification-green2.log), [E811 Browser RED15/6](C:/AI-FLOWER/output/website-business-qa/online-qualification/auth-baseline-e811-corrected/browser.json), [delayed logout RED](C:/AI-FLOWER/output/website-business-qa/online-qualification/auth-logout-e811-red2/browser.json), [final Browser GREEN26/0](C:/AI-FLOWER/output/website-business-qa/online-qualification/auth-final-adapter-green3/browser.json), [actual request unit8/0/0](C:/AI-FLOWER/output/website-business-qa/online-qualification/api-malformed-green4.log), [Backend validation54/0/0](C:/AI-FLOWER/output/website-business-qa/online-qualification/backend-blocker-validation2.log). Browser fixtures use isolated PostgreSQL/Caddy, synthetic accounts and restored certified E811 base; revised frontend probe is a local build with source hashes, not a certified new pair. Four roles have real login204/me200/logout204/me401 and correct navigation; fault responses are explicitly browser-local mocks. One cache case permits public font GETs, without credentials/provider calls. Network records omit headers, bodies, query strings and storage values.

Durable tests: test_customer_address_integrity.py; apiMalformedResponse.test.js; auth-readiness.mjs (26 cases, screenshots/console/redacted stacks and timing/MIME/cache metadata). The release workflow now requires the new PostgreSQL target and authentication check on the immutable candidate pair, with artifacts saved even on failure. A route.fetch test draft failed because Node DNS ignored Chromium's synthetic-host mapping; corrected code delays route.continue without replay. That setup failure is retained, not counted PASS; the old raw log contained only disposable TEST session headers and is not used as the public report. A local build against stale shared node_modules also failed; rebuilding in an isolated pinned Node/npm-ci context succeeded without changing dependencies.

Independent reviews: blank_login_review identified and reviewed the malformed-data fixes in separate source review messages; function_review independently reproduced address defects and reviewed logout/CI source and final receipts. qualification_review also inspected address locks/input-only validation and reported no new blocker, but could not finish a separate file due workspace credits. Final Critical Review and exact source/evidence bindings are recorded outside Git in the current qualification directory. These are separate-agent reviews, not an external human audit.

**CI-STARTUP-01 remains OPEN, cause unconfirmed.** Historical failures were Hosted Academic TEST and Hosted Commercial COD TEST at3a81932b, not evidence of a cloud Academic/LIVE failure. Existing artifacts lack a complete waterfall/stack for the original blank screen. Current targeted failures have different confirmed causes; their fixes do not close that issue. Public LIVE/Academic login HTML and local JS/CSS entries returned200 with correct MIME in read-only checks; this does not certify authenticated online journeys. Whole-form validation traceability, online four-role acceptance, production checkpoint and Railway BL-173 remain open. LOCAL checkpoint13/13 was preserved and not rerun.

P5: all15 original artifacts of CI49076833445 (151,454,176bytes) are saved locally before expiry, including backend/frontend TAR, ZIP digests/CRC and per-file hashes. Imported TAR hashes, config bytes and RootFS DiffIDs match the certified seal; Docker Desktop's imported OCI manifest IDs differ from GHCR manifest/config digests and are labeled separately. [Preservation receipt](C:/AI-FLOWER/output/website-business-qa/online-qualification/e811-preservation/PRESERVATION_RECEIPT.json). Go DB's actual48h deadline remains14/12/2026 04:51:05ICT; never restamp it. Any new release must use current security evidence.


### CI-TESTDOUBLE-01 — Saved-address unit fake lacks the new lock interface (13/12/2026, P2 harness, TESTED)

Official run49090033327 at560498646caf660be22ea41d38853c2bf5580db7 reported2FAIL/1606PASS/52SKIP/54subtests. Both failures are test_auth_account_flow.FakeSession.execute missing before the old 404/duplicate replay assertions can run. Production User-row locking is retained. Extend only the fake's execute interface to require SELECTUser.id, FORUPDATE and the authenticated id7; record each acquisition and add assertions that both existing tests acquire exactly one lock. All original expected results, ownership404, no-insert/no-commit/no-rollback assertions remain unchanged. The actual PostgreSQL concurrency regressions remain authoritative for lock behavior; the fake does not claim concurrency coverage.

Targeted test_auth_account_flow.py now18PASS/0FAIL/0SKIP. Full PostgreSQL at56049864 completed49PASS/3SKIP in288.98s on disposable TEST. Preserve the failed official log/JUnit/artifact and cancellation receipt; cancelled run is not PASS and its52-unit-SKIP closure did not execute. New revision and full hosted/immutable/GHCR/post-pull certification are required. The correction changes no application/runtime/schema bytes. No LIVE/Academic action or paid resource.


### BL-204 — Assistant history loses contrast during page entrance (13/12/2026, P2 UI, TESTED local; final image certification PENDING)

Official9e2943f373890d0b8eb5df2afc53486e331cd1ef run49090933171 passed Backend unit and the exact52-node PostgreSQL closure, but regression failed native assistant zoom axe color-contrast on .recentHeader>div>small and .recentEmpty>span. Immutable prerequisites failed and GHCR post-pull was skipped; no certified9e pair exists. Full local PostgreSQL at9e passed49/3SKIP in269.02s; Gemini live remains SKIP.

Root source: styles.css .routeView>main animates pageIn opacity0→1 over420ms. The muted history text is readable at rest, but the parent opacity reduces its rendered contrast. Deterministic Linux Chromium1208 TEST sampled the existing pageIn at140ms, opacity0.866719, and reproduced the exact two selectors from Hosted CI. At100ms, opacity0.745577 also fails the new-conversation button. The original Hosted sample time was not retained, so report mechanism reproduction without inventing that timestamp. This is not the original CI-STARTUP-01 login blank cause.

Fix only .commercial-ui main.aiPage to retain full opacity (no entrance animation); other pages keep their existing behavior. Durable native zoom regression samples an existing entrance animation at140ms before the unchanged axe assertion; it cannot wait away the defect. Add redacted computed style/ancestor and screenshot evidence before the assertion. No contrast threshold, viewport, test expectation, role or business guard was relaxed. Local Linux Chromium synthetic UI passed7assistant viewport cases and3native zoom factors (1,1.25,1.5), with history axe0 and actual DPR/no-overflow oracles. Root inspected before/after screenshots. Final role-center group and hosted immutable/registry proof are recorded separately when complete.

[Matched RED140](C:/AI-FLOWER/output/website-business-qa/online-qualification/zoom-linux/mid-red140/history-axe-1.json) · [Actual animation sample](C:/AI-FLOWER/output/website-business-qa/online-qualification/zoom-linux/mid-red140/animation-sample-1.json) · [GREEN zoom](C:/AI-FLOWER/output/website-business-qa/online-qualification/zoom-linux/green-all/zoom/native-zoom.json) · [Independent review](C:/AI-FLOWER/output/website-business-qa/online-qualification/FINAL_ASSISTANT_CONTRAST_REVIEW.md). Windows branded Chrome extension was unavailable for the native zoom helper; Linux Chromium1208 was used, matching the Hosted browser family/build slot. Earlier import/axe-file fixture setup failures were retained and not counted PASS. No LIVE/Academic changes or paid resources.

### BL-205 — No usable fallback when bootstrap JavaScript fails (13/12/2026, P2 UI; TESTED local, Hosted certification PENDING)

Official run49092269269 at0bad65445f23e87970f397e40cfe1c2b4cf19c70 passed Backend, exact52-node PostgreSQL closure, address integrity3/3 and corrected contrast checks. Regression then failed Commercial Demo-readonly login before React mounted: StoreContext-BsIjHjKR.js and storefront-DFvIaDOf.css reported net::ERR_NETWORK_CHANGED. DOM was complete without React/error boundary or email input; no page error was captured. This is a confirmed bootstrap asset-abort mechanism on Hosted isolated TEST, not a reproduced failure on LIVE or cloud Academic. The host event causing the network change and original3a81932b failures remain unconfirmed. Immutable prerequisites failed; GHCR publication skipped. No certified0bad pair exists.

Add a static Vietnamese loading/error card before the module entry, with a same-page explicit GET reload link. An early listener recognizes only local bootstrap script/modulepreload errors. It does not retry POST, automatically reload, reveal exception details, bypass authentication, alter capabilities or replace successful React rendering. Network failure, missing built entry404 and incorrect JavaScript MIME now leave a usable recovery message. React replaces the card after successful startup.

Browser fixtures now perform bounded GET-only edge readiness before starting a journey: synthetic HTTPS origins only, curl config disabled before all options, no redirect following, real module entries/styles and eager local imports required, status/MIME checked, hashed metadata without response bodies. Linux route/resolver/interface signatures must remain stable for2s within the deadline; sampling errors and late reads cannot pass. Non-Linux reports NOT_APPLICABLE. This reduces startup races but does not prove the Hosted network-event trigger fixed. Original browser assertions still fail on any journey error; no test retry or Chrome network notifier suppression was added.

Evidence: [Hosted failed job log](C:/AI-FLOWER/output/website-business-qa/online-qualification/hosted-49092269269-151011254889.log), [strict E811 RED0/3](C:/AI-FLOWER/output/website-business-qa/online-qualification/bootstrap-focused-e811-red2/browser.json), [desktop/mobile GREEN3/3](C:/AI-FLOWER/output/website-business-qa/online-qualification/bootstrap-desktop-mobile-green/browser.json), [earlier complete browser GREEN29/29](C:/AI-FLOWER/output/website-business-qa/online-qualification/bootstrap-auth-green/browser.json), [helper unit16/16](C:/AI-FLOWER/output/website-business-qa/online-qualification/browser-transport-unit4.log), [independent review](C:/AI-FLOWER/output/website-business-qa/online-qualification/FINAL_BOOTSTRAP_NETWORK_REVIEW.md). Latest focused cases retain one document GET and zero POST before explicit recovery, then require the email/password form after the user's reload. The MIME case uses390x844 and no horizontal overflow; root inspected the actual screenshot. Earlier complete29 cases and latest focused3 are separate runs, not a new32-case total. Probe frontend850e0d64... uses recorded source hashes with E811 backend on disposable PostgreSQL; it is not a certified new pair. A separate unprivileged Linux-container quiet-window probe passed; it does not certify the GitHub runner host network.

Separate-agent review accepted the source and16 unit tests; final commit/pair binding and Hosted results are pending. All new application/source changes require new immutable certification, security scans, GHCR and anonymous post-pull evidence. No cloud writes, deployment, migration, domain change, resource creation or new cost. Online four-role defense remains BLOCKED; Commercial remains NO-GO; production checkpoint and BL-173 are unchanged.

### CI-ADMIN-IMPORT-01 — File-based fixture load misses its sibling helper (14/12/2026 ICT, P2 harness, TESTED; new certification PENDING)

Official49099226584 attempt1 at20fcbd18e251eae5d655c1c6d957e6668ef7d06c completed Backend, regression and secret scan SUCCESS. Backend1624PASS/52SKIP/54subtests; exact52-node PostgreSQL closure174PASS/0SKIP/unresolved0. Full local PostgreSQL of20fc passed49/3SKIP in358.51s. Keep these results on20fc only. Immutable then FAILED Business QA Admin before browser: business_admin_browser.py loaded run_commercial_release.py via spec_from_file_location, whose new top-level browser_transport_readiness import could not resolve. Direct script execution supplies the sibling directory; file-based import does not. Hosted traceback at11:20:38UTC13/12 is in hosted-49099226584-151043520493.log. Missing business browser artifact is consequential, not a separate application failure. Voucher/auth, Go scan, seal and GHCR post-pull were skipped;20fc has no certified registry pair. Do not treat skipped stages as PASS.

Reproduce with Python-I outside pytest, which otherwise adds the integration directory in conftest. Fix only the Admin fixture loader: temporarily add the trusted integration sibling directory during module execution, restore sys.path even if import fails, preserve the original exception, then return the real fixture. Existing image/SHA guards, browser adaptation, fourteen Admin checks, COD fixture, subprocess exit checks and assertions are unchanged. Application, schema, dependency, runtime and cloud configuration bytes do not change in this correction.

Durable regression test_business_admin_import.py loads the real fixture/helper in a fresh isolated Python-I process, denies subprocess/Docker work during import, checks helper identity and path restoration; second case forces an import failure and requires the same original exception and restored path. [RED](C:/AI-FLOWER/output/website-business-qa/online-qualification/admin-fixture-import-red.log), [GREEN2/2](C:/AI-FLOWER/output/website-business-qa/online-qualification/admin-fixture-import-green.log). Full local certification contract suite ran141 tests:136PASS,5SKIP,0FAIL; the five Linux/Bash cases skip on Windows and require actual Hosted evidence, never counted PASS. [Contract log](C:/AI-FLOWER/output/website-business-qa/online-qualification/cert-contract-after-import-fix.log). Independent agent review is recorded separately before publication. New revision requires its own Hosted/immutable/GHCR/post-pull results;20fc is not relabeled.

Current operational status remains website four-role BLOCKED and Commercial NO-GO. Preserve b8, Academic and domain; no cloud writes, maintenance, deployment, migration, paid provisioning or real transaction. Original CI-STARTUP-01 and host network-change cause remain OPEN. Old Go DB deadline remains04:51:05ICT14/12/2026 unless an actual refreshed upstream database and scans prove a new validity period; no timestamp extension.

### BL-206 — Seller products overflow at tablet and mobile widths (14/12/2026 ICT, P3 UI, CONFIRMED LIVE; source fix TESTED, new certification PENDING)

Owner manually authenticated Seller on https://aiflower.id.vn, LIVEb8c0d7c34b5886e4606d39a1da079cf1d09874bd, in the explicitly approved read-only scope with security/rate counters allowed. At954x686 the document repeatedly measures1025px; at390x844 after settled navigation it measures400px. At1280x800 it fits1270px. No product, price, stock, order, financial, chat, image or configuration write was initiated. [Redacted LIVEreceipt](C:/AI-FLOWER/output/website-business-qa/online-qualification/live-b8-seller-readonly-20261214.json). The first requested1280 sample still reported390 during resize and is not a desktop result; a later settled1280 sample is authoritative. One early crop used viewport instead of document coordinates and captured only a public section title; corrected capture contains column labels, without identity data.

Two causes independently reproduced on isolated Linux Chromium TEST with frontend bytes equivalent toC2fd: the absolutely positioned screen-reader-only table heading escapes its static scroll container; a61-character native-select option gives the mobile filter label an intrinsic width larger than available space. Scope the fixes to Commercial Seller: position the product table wrapper relative, and allow only product-filter labels to shrink within max-inline-size100%. Do not hide document overflow, remove labels/options, reduce fonts, change data or disable keyboard behavior. The table stays focusable and ArrowRight scrolls; the long option stays selectable by actual Home/ArrowDown keys and filters7 synthetic products to1.

[Independent RED/GREEN](C:/AI-FLOWER/output/website-business-qa/online-qualification/SELLER_OVERFLOW_REVIEW.md) · [Combined measurements](C:/AI-FLOWER/output/website-business-qa/online-qualification/seller-overflow-probe/combined-measurements.json) · [Durable regression proposal evidence](C:/AI-FLOWER/output/website-business-qa/online-qualification/seller-overflow-probe/PROPOSAL_EVIDENCE.json). New3-viewport E2E cases are additive; previous cases/fixtures/assertions remain. Fresh contexts allow only loopback frontend and mock reads, reject every mutation and require no page errors. RED fails954/390 and passes1280; both scoped rules yield3/3GREEN, preserve accessibility and keyboard filtering. Earlier local static-server missing-asset setup failure is retained, not an application failure or PASS.

C2fd1d1dc9e6d89858741cb4cbf17782df46a9d2 officialCI49152175563 attempt1 isSUCCESS5/5, immutable and anonymousGHCR post-pullPASS, auth29/29. BackendGHCR7d9db6cbbef10b1b0b94557c959b339441377a439e290b71b1fb3a71b7ab4057; FrontendGHCRc348e2a4991dd2eca4527c76272fa521804aadd8b50eaf2275df683e83ea6ce0. That certification does not include this CSS/E2E change and is preserved as historical evidence. New revision requires full mandatory certification on its own SHA/digests. Artifact transport failures are bounded GET-only download failures, not skipped test successes; partial downloads and original logs are retained. No changes to application finance, RBAC, SingleAdmin, step-up, audit, schema, dependencies, runtime, Caddy or Railway.

LIVE issue remainsOPEN until a separately approved operational release. SellerVoucher UI is absent inb8 while C2fd source has it, so current LIVE cannot be credited with the new interface. Customer/Seller/Admin limited read-only views and source reviews are separate from transaction acceptance and new-image certification. Driver still requires proven hardDENIED geolocation in the exact browser before login (both current profilesAVAILABLE); no status toggle or location write is authorized. CommercialNO-GO, productioncheckpoint andBL173BLOCKED; no inherited18/20 or deployment authorization. Go DB deadline must use actual metadata; never extend its timestamp.


### Marketplace M1 and image/layout development — 14 December 2026 ICT

New branch from 7aa6c000; LIVE b8 unchanged. [Current requirement matrix, validation, review and release limits](docs/MARKETPLACE_UPGRADE_STATUS.md). This is TEST source qualification, not deployed defect closure or inherited CI certification.

- **BL-207 P2 — Visual top-K filler admits unrelated flower samples.** Ranking lacked absolute/gap admission. Local calibrated image-family policy now returns EXACT_MATCH/HIGH_CONFIDENCE_SIMILAR/NO_MATCH/AMBIGUOUS without filler and preserves business eligibility. Corrected independent split: validation28, holdout24, no false positives on the small fixture. Missing white-rose and strong-background evidence remains OPEN; image similarity is not species identification. Raw calibration, hash, limits and returned-k denominators are linked in the status matrix.
- **BL-208 P2 — Assistant composer can intersect content at small heights.** Baseline browser geometry and low-height cancellation exposed competing legacy CSS and a shrinking composer track. Scoped grid/intrinsic sizes and separate regions fix the reproduced cases; Chrome14 + Edge14 geometry, interaction16 and real Chromium zoom3 recorded. Physical keyboard/full Backend image journey remain unverified.
- **BL-209 P2 — GPS pin may retain the previous address or stale reverse result.** Provider-preferred address replacement, proof invalidation and request generation checks tested for Customer/Seller, provider failures and GPS race; signed owner proof is bound and one-use. Existing Admin/flagged-location policy is retained. Guarded profile does not expose an enabled owner-confirm writer; no LIVE writer policy changed.
- **BL-210 P1 (unreleased development code) — Account lock races/deadlocks with checkout or delivery audit FK.** Independent review and actual PG race reproduced Shop lock ordering/FOR UPDATE FK cycle. Parent actor/target User and Seller now use NO KEY UPDATE; Shop/Profile remain exclusive and obligations are re-read after waits. Actual concurrent checkout commits then Admin denies409; Driver/Admin event actors can flush then Admin denies409. No business/history change outside isolated fixtures.
- **BL-211 P2 — Palette/species ambiguity and incomplete composition can bypass AI intent.** Shared taxonomy separates rose species from pink color, uses declared constituents, enforces no-mix/exclusions before all retrieval paths, and refuses purity when composition is missing. Legacy ordinary name matching remains. Related147 regression and current133 selected PG cases pass. No catalog metadata was rewritten.
- **BL-212 P2 — Unknown/partial sold evidence can be rendered as zero or paired with another status.** Projection now keeps evidence status/value together and distinguishes uncertain payment/refund/delivery evidence. Missing evidence is not a verified zero. New actual fixture-based sales tests cover these paths; financial history is untouched.

New R05 SLA implements Owner's explicit60/60 choice only for enrolled new parcels; original timestamps/actor and approved reschedule deadline changes are traceable. R06 new account actions retain Single Admin, step-up, session revocation, obligation checks, in-app audit/dedup, no direct financial edit. Independent review also corrected account-detail response race, missing inbox pagination, target navigation, identity remount, SCHEDULED alias and confirmation-dialog operation details.

Backend milestone1688PASS/57SKIP/54subtests; current targeted AI147PASS; PostgreSQL133PASS; image PG46PASS; Frontend171PASS/build. These are scoped receipts, not additive totals or replacement for pending hosted integration/security/immutable certification. Security freshness, production checkpoint/restore/BL-173/freeze and operational approvals stay BLOCKED. Original blank-page incident stays OPEN. M2–M4 are outstanding. CommercialNO-GO; zero new resource cost; no LIVE/Academic writes/deploy/migration.


### Marketplace M2 inventory development — 15 December 2026 ICT

Parent47a32b8, isolated TEST only. [Updated existing status/evidence matrix](docs/MARKETPLACE_UPGRADE_STATUS.md). No LIVE/Academic writes, deployment, migration, paid resources or provider transaction.

- **BL-213 P2 — Same-day inventory needs independent sale date and physical expiry.** Implemented dated FRESH/SAME_DAY lots, explicit current-day admission, lock-wait midnight recheck, no undated/direct fallback, and SALE_CLOSED physical return without fake waste or resale. PRE_ORDER/MTO capacity is owner-confirmed and mode-bound; untyped legacy capacity cannot prove new MTO production. Existing legacy allocation release is preserved. Current-day valuation distinguishes salable/future/closed stock and unknown cost. TESTED in selected units, real API and PostgreSQL; not deployed.
- **BL-214 P2 — Admin confirmation free text may crash or misstate the requested operation.** Actual browser RED reproduced Object.prototype lookup for constructor/__proto__/toString, then enum collisions translated free-text LOCK/CUSTOMER/BANK_REJECTED. Own-key labels and enum-only translation preserve exact free text. Actual browser GREEN has no error/write. Separate-agent review accepted. This is not evidence for the original Login blank-page cause; that incident remains OPEN.
- **BL-215 P1 release condition — Old-image rollback can bypass new dated-stock invariants.** Independent reviewer established old Backend ignores sale_date/unknown SAME_DAY. Application rollback must stay writer-frozen until compatible app/data is proven or use a reviewed compatible rollback build. Additive-schema retention is not sufficient. No rollback/deployment has been attempted.

Final local milestone1725PASS/64SKIP/54subtests; PostgreSQL60PASS network-none/source-stable; Frontend176PASS/build; calendar six widths plus stale-mode/guard/malformed checks; storefront three widths. Prior red fixtures/logs retained. Agent market_admin_arch performed independent bounded financial/security/source review PASS with rollback limitation above. No new Hosted CI/GHCR certification; security freshness and Railway operational gates still block release. Remaining external-shipping/M3/M4 work is not claimed complete. CommercialNO-GO; new website revisionBLOCKED; LIVEb8 retains prior partial read-only observations.

### Marketplace M2 tariff preparation — 15 December 2026 ICT

[Existing requirement/evidence matrix](docs/MARKETPLACE_UPGRADE_STATUS.md). Parenta3e8ad3; Commercial TEST configuration/preview only. No external order, payment, carrier call, Driver job or financial entry. New costUSD0.

- **BL-216 P2, unreleased TEST — Transaction start is not a safe tariff insertion clock.** Separate review found an old transaction_timestamp could satisfy the first nonretroactivity predicate. DB now stamps after the Shop lock, explicitly stamps immediate starts and rejects scheduled past starts. Actual runtime PG regression rejects old-clock insertion with zero rows. Scheduled-start/immediate-end expiry at INSERT maps only recognized temporal failures to409 Vietnamese with rollback; unrelated DB failures remain visible.
- **BL-217 P3, unreleased UI — Unsupported API leaves a dead tariff retry panel.** Routes remain TEST-only; frontend403/404 hides unsupported functionality without LIVE route/guard expansion. Actual Chrome/Edge synthetic404 verifies no panel/write. Select accessible labels and44px controls checked at six widths.

Final local Backend1749PASS/70SKIP/54subtests; selected final PG30PASS; Frontend176PASS, both profile builds; Chrome/Edge synthetic browser checks with expected500/404 separated. SQL-only whitespace normalization near the end of host units was followed by PG execution of final SQL bytes. Independent agent market_admin_arch accepted this bounded configuration/preview slice and verified331 source hashes; no external human audit or immutable certification claimed.

External checkout/capture/receipt/stock issue/settlement/refund/MIS remains OPEN. Seller tracking is not Driver/customer receipt proof. Approved freight-to-Seller policy remains binding. New source cannot inherit7aa6 CI/digests. Go DB remains stale at15/12/202601:39:48ICT, no stale rescan. Original Login blank-page cause OPEN; production checkpoint/restore/freeze/BL173 and operational approvals BLOCKED. CommercialNO-GO; LIVEb8/Academic/domain unchanged.

### M2 prepaid carrier checkout — 15 December 2026 ICT, unreleased TEST

[Existing requirement matrix and scoped receipts](docs/MARKETPLACE_UPGRADE_STATUS.md). Parent3a7141f; shared checkout/pricing/vouchers/stock/payOS ledger reused. New independent shipping dimension and immutable carrier manifest; no DriverJob for external parcels. Many Seller parcels can use one verified payment. Mixed carts currently require explicit method-specific selection; carrier lifecycle, receipt, paid refunds, settlement and MIS remain OPEN.

- **BL-218 P1, development iteration — Shipping permission/dispatch lead can change during a Variant lock wait.** Separate review found pre-lock checks; both methods now lock/refresh Shop→Product NO KEY UPDATE→Variant UPDATE before pricing and eligibility. Real PG Seller-commit/wait regressions cover EXTERNAL→INTERNAL, changed preparation lead and INTERNAL/BOTH→EXTERNAL; no order or Driver job survives rejection. Physical freshness covers the latest estimated arrival; capacity/release uses the snapshotted dispatch date.
- **BL-219 P2, development iteration — Projected manifest data can disagree with its hashed terms.** SQL/API now bind actual tariff ownership/immutable terms, real OrderItem quantity aggregates, date/deadline projections, fee/parcel totals and consumed quote. Runtime malformed INSERT regressions cover deadline, forged ETA/hash, quantities, foreign tariff and missing item keys. SQL NULL semantics use IS DISTINCT FROM for required numeric fields; manifest UPDATE/DELETE remains refused.
- **BL-220 P2, development iteration — Carrier payment page can keep showing pending after expiry/cancellation.** The duplicate external projection was removed. Existing common order/attempt precedence now projects EXPIRED/CANCELLED/UNKNOWN appropriately without writes. Actual PG boundary and reserve→cancel→view cases pass; provider attempt remains unchanged. Existing description-range guards are retained.
- **BL-221 P2, unreleased API — One-segment external option URLs are captured by generic order_id.** Actual first Customer-options regression returned422 instead of role403. Explicit `/orders/external/...` namespace fixes routing; original expected role/validation results retained. Customer options/quote hide internal Seller tariff reasons.
- **BL-222 P3 harness — Concurrent runs reuse a second-based evidence folder.** Observed FileExistsError did not overwrite prior evidence. UUID suffixes now separate outputs; receipts record certified baseline, actual worktree HEAD and stable working-source hashes. Docker-daemon outage is retained as setup failure, not PASS; cached local tools were restored without installation/cloud provisioning.

First full regression1745PASS/4FAIL/93SKIP/54subtests retained; fail-fast payload access and Express source-contract compatibility corrected without changing assertions. Subsequent full1749PASS/93SKIP/54subtests precedes final shared payment projection; related84PASS/12SKIP/42subtests and current admitted PG24PASS follow that fix. Final milestone full/PG receipts are separate. Actual Chrome/Edge Cart→carrier checkout six widths and Seller shipping-mode editor/save checked with synthetic APIs; real Backend/PG tests are separate. No provider payment, LIVE/Academic write/deploy/migration, public Wallet/payout enablement or new paid resource.

All70 historical Backend skips are PostgreSQL prerequisites, reconstructed by independent reviewer and now recorded as actual node IDs/reasons in JUnit; current new carrier cases add PostgreSQL prerequisites. Integration/Gemini/Railway gates are separate and are not silently counted. Candidate7aa6 and LIVEb8 preserved; CommercialNO-GO. Original Login blank-page root cause remains OPEN.

Final prepaid slice full regression1749PASS/94SKIP/54subtests, `prepaid-checkout-milestone-final.log/xml`; current PG24PASS/source stable, `postgres-20261215T021936Z-f98a662832c6`. Exact skip inventory separates70 historical from24 new PG cases; previous93-skip runs are retained. Separate-agent review PASS is bounded to checkout/capture/unpaid cancel; delivery lifecycle, receipt, paid refunds and settlement remain open.


### M2 carrier lifecycle review — 15 December 2026 ICT, unreleased Commercial TEST

Parent38a5dfc; separate read-only agent market_admin_arch reviewed the new stream/API/SQL/shared UI. No LIVE/Academic operation or new certification claim.

- **BL-223 P2 — Receipt DTO bounds can strand a valid carrier purchase.** Independent review found1000-unit/100-line receipt caps mismatched whole-cart checkout. Receipt quantities now match existing Cart signed32-bit range; shared external whole-cart validation enforces100 lines at options/quote/checkout before stock. Real PG1001-unit capture→handoff→exact receipt and101-line refusal pass. No expected assertion was weakened.
- **BL-224 P2 — Read-only carrier UI offers unavailable writes.** POST was already guarded; projection/UI now fail closed on writable=false, unresolved response or actor-role mismatch. PG checks actions=[] under maintenance/demo/operational guards and original POST403/503; Chrome/Edge prove no active writer in readonly state.
- **BL-225 P2 — Runtime notification INSERT can pre-mark a new notice read.** New lifecycle notification source exposed the existing INSERT gap. SQL now rejects initial read_at and stamps creation time for both real Admin and carrier sources. Correct-source runtime probes confirm unread, DB timestamp, exact participant/template, immutable first read and ACL. No dummy Admin NOTIFY action is used.
- **BL-226 P3 — Inbox timezone differs from delivery history.** UTC-naive notification JSON was parsed as browser-local time. Shared inbox now uses existing vietnamDateTime; the operation journal and financial timestamps are unchanged.

Current scoped PG receipt postgres-20261215T024255Z-da0639c8f666:20PASS,340 stable Backend hashes/network none. Failure history includes fixture computed-property setter and missing runtime fixture SELECT grants; negative probes were tightened so missing grants cannot masquerade as expected business rejection. Chrome/Edge synthetic-API lifecycle journeys pass; source-bound full regression is recorded in MARKETPLACE_UPGRADE_STATUS. Physical carrier acceptance, issue/return costing, refund/settlement/MIS, sold/review proof and full M2 remain OPEN. Original blank-login incident remains OPEN without a root-cause trace. Commercial NO-GO.


### M2 genuine external stock proof — 15 December 2026 ICT, unreleased TEST

Parentfd5d9f0; independent read-only agent market_admin_arch reviewed actual diff/dependencies and52-case/343-hash PostgreSQL receipt. No production, financial settlement or carrier-provider acceptance claimed.

- **BL-227 P1 — Carrier BATCH handoff can lack complete physical issue proof.** Empty/released/missing/foreign lots, zero-row INSERT SELECT and direct runtime zero/partial-issue commits are now rejected. Genuine external Event FK plus per-row guards and deferred completeness replace any temptation to fabricate Driver evidence. API failure rolls back event, status, confirmation, issues and notice together.
- **BL-228 P1 — Mutable original allocation bypasses completion.** External OrderItems cannot change BATCH to VARIANT/PRE_ORDER, quantities, lots or identity after snapshot, nor delete/add/reassign an internal line into the manifest. An exact released=true addition needs real pre-handoff cancellation and full original-payment refund evidence for captured orders, including actual receipt checks. Real unpaid cancel/replay remains valid. Paid refund workflow is still OPEN.
- **BL-229 P2 — Cited cost/allocation history retains destructive bootstrap grants.** Explicit runtime revocation, append-only row protection and statement TRUNCATE fences protect all three proof sources. SQL owner/runtime negative probes pass; unknown costs remain NULL and history cannot be removed by down migration.
- **BL-230 P2 — Readiness can accept absent required permissions or throw on a missing function.** Positive SELECT/INSERT/EXECUTE checks, FK/XOR and enabled-trigger checks now accompany forbidden-right checks. OID-based function lookup handles absence; actual API returns503 with no writes and hides handoff with a reason.
- **BL-231 P2 — PostgreSQL NaN can pass old nonnegative costing constraints.** Nonfinite new cost/issue values are rejected; a simulated historical NaN source blocks API handoff409 and retains its original data for reconciliation. No replacement with0. Later finite source discovery never rewrites an unknown issue snapshot.

Final scopedPG postgres-20261215T031146Z-9de0c0f54503:52PASS,343 stable Backend hashes/network none. Browser mocks and PostgreSQL evidence remain separate. Earlier failure logs preserve FK-before-TRUNCATE ordering, PLpgSQL CASE syntax and SQLAlchemy JSON-binding fixture errors; assertions were retained. All remaining finance, returns/MIS, original blank-login trace and final release gates stay OPEN. Commercial NO-GO.


### M2 claim/evidence/BATCH return — 15 December 2026 ICT, unreleased TEST

Parent2581b5e; independent reviewer external_finance_review, read-only separate agent. Actual Browser/FastAPI/PostgreSQL evidence is distinct from provider/auth adapters and exact-image certification.

- **BL-232 P1 — Late delivery after a dispute has no authoritative receipt path.** RECEIVE_DISPUTED now verifies the original exact handoff/line quantities/stock proof, retains DISPUTED and money hold; only request-bound Financial Admin resolution can end the claim hold. Real PostgreSQL and genuine2581DDL/history upgrade tests pass. No Seller report substitutes receipt.
- **BL-233 P1 — Carrier return facts lack physical proof/remaining-unit enforcement.** New append-only authorization/report/verification and genuine external inspection FK reuse bounded inventory RETURN/RETURN_WASTE. Cumulative issue/authorization caps preserve already verified reports and reject overreturn, wrong proof/condition/actor and races. Atomic failure after batch change rolls back the entire movement; original issue/COGS history and dispatch capacity remain intact. VARIANT/PRE_ORDER physical returns remain OPEN.
- **BL-234 P2 — Claim/return capability can advertise an unready writer.** Positive schema/sequence/function/ACL checks, immutable/truncate triggers and matching Admin SingleAdmin/finance/reconciliation prerequisites now gate writes; missing prerequisites leave evidence readable/no actions and POST503. No guard was disabled or widened on LIVE.
- **BL-235 P2 — GOOD inspection later expiry strands the physical return.** Original inspection stays GOOD; API records EXPIRED waste only when actual expiry proves it. SQL independently rejects GOOD/RETURN into expired/closed stock, with SET LOCAL ROLE probe. Recorded GOOD replay after later expiry returns its original movement. No relisting, second return or cost rewrite.
- **BL-236 P2 — Shared Admin confirmation has28.5px password control.** Actual styled browser bounding test failed. Dedicated scoped finance-confirmation.css gives44px controls, viewport bounds and clear claim-specific quantities/condition/responsibility/refund proposal. Six widths pass on the actual TEST HTTP journey; the decision does not mean money has been sent.
- **BL-237 P2 — Reload after unknown evidence ACK can discard retry identity.** Same-parcel GET reload now preserves pending request/key and blocks a new writer until explicit retry. Real API committed the evidence, transport injected one503 after commit, GET reloaded, and exact-key retry returned replay without duplicate claim/notification. Actor/parcel/role identity changes clear stale state.

Private document normalization/context-bound encryption, allowed download routes, quota race, missing key/invalid image/checksum rejection and runtime history ACL are exercised on isolated PostgreSQL. Final scoped36PASS/1browserSKIP + separate realbrowser6groups/31requests; source/runs/scope boundaries listed in MARKETPLACE_UPGRADE_STATUS. Original blank-login incident, financial refund/settlement/MIS and all release blockers remain OPEN. Commercial NO-GO, no LIVE/Academic action or new resource/API cost.


### M2 original-channel finance extension — 15 December 2026 ICT, unreleased TEST

Parent3090cd4; bounded separate-agent review external_finance_review. These findings concern the evolving carrier extension, not a reproduced LIVEb8 incident. Current evidence and exclusions are recorded in MARKETPLACE_UPGRADE_STATUS; Commercial remains NO-GO.

- **BL-238 P1 — Refunded Seller freight can be retained or counted as platform revenue.** Freight refund now reduces the same Seller entitlement before settlement or is recovered afterward; goods net remains separate. Carrier freight/cost pass through Seller, platform commission remains goods-only. Real PG expected/actual400k/20k/60k/55k yields440k Seller/20k platform and380k/20k after freight refund. Goods recovery policy remains OPEN and its writer503, not guessed.
- **BL-239 P1 — Partial whole-order refund freezes a funded sibling Shop.** Per-parcel proof/caps replace the whole-order PAID-only lifecycle assumption. A real two-Seller test exposed an additional initial UI state falsely remaining AWAITING_PAYMENT; fixed without relaxing capture/receipt/stock proof. One Shop can cancel/refund while the funded sibling genuinely hands off, receives and settles; no internal Driver/COD.
- **BL-240 P1 — Financial closure can leave a permanent hold or prematurely release obligations.** One SQL closure projection now requires all authorized cash applied and authorized physical units verified/recorded. API hold, actions and new-claim eligibility use it consistently. Partial cash leaves the hold. No dummy RELEASE event, rewritten inspection, automatic restock or Seller delivery report substitutes evidence. Non-BATCH return and post-settlement payout custody qualification stay OPEN.
- **BL-241 P1 — SQL finance boundary accepts unjustified credit/approval or missing guard prerequisites.** Entitlement derives from immutable goods/commission/subsidy/refund sources and must match ledger/credit; direct APPLIED insert, fake Seller approval and intake intent rewrite are rejected. Individual SELECT/INSERT/UPDATE checks replace PostgreSQL ANY-of privilege misuse; four existing source-history guards and actual function OIDs are mandatory. Real runtime-role negative probes and rollback preserve zero unintended money movements.
- **BL-242 P1 — Filtered MIS loses another Shop's freight during payment allocation; charts can still treat Seller freight as platform revenue.** Full-order manifests now precede filtering; JSON, CSV and trends use Seller/pass-through versus platform shipping fields. Exact filtered/unfiltered two-Shop allocation460k/870k and20k platform trend/CSV oracle pass in the selected PG scope. Full goods/voucher/costing oracles remain OPEN.
- **BL-243 P2 — Admin finance context/queue/UI can mislead or fail during loading.** Private invoice/resolution selectors, validated carrier context, explicit select labels, required source-read handling, post-intake queue refresh, controlled-input keys and44px form controls are implemented. Actual shared UI/FastAPI/PostgreSQL browser and six-width inspection exercise the bounded flow. Initial fixture/selector failures and observed React warning are retained; the final run has no page error/React warning. Disabled Driver/topup panels remain explicitly unavailable, not PASS.

Selected PG33PASS/1browserSKIP and separate final Admin realbrowser1PASS/2groups/52requests are scope evidence, not full M2/provider/auth/Railway/image certification. Original blank-login trace, all release gates and remaining Marketplace requirements stay OPEN.


Final external_finance_review verdict: independent bounded PASS after current33PG/realbrowser/36claim/52stock receipts and all source hashes verified, plus1749PASS/217SKIP/54subtests full Backend and178PASS/build Frontend. Final scope excludes goods recovery policy, non-BATCH returns, mixed methods, provider/payout, allM2 and release/LIVE. All146 historical IDs retain exact source/receipt mapping;52 are requalified on current finance source and94 remain not requalified, with earlier82PASS evidence preserved as history. No broad certification or SKIP→PASS conversion.


- **BL-244 P1 — Carrier Seller inventory-profit report omits freight income and lacks invoice expense-floor verification.** Reproduced on isolated PG after56e7010: actual380k vs expected440k revenue. WIP correction and8 scoped tests pass (`postgres-20261215T135720Z-81320a5109d3`); full financial/browser regression and independent final review remain OPEN. No LIVE impact is claimed.
- **BL-245 P1 — Return/settlement across periods or separate statement snapshots can misstate COGS/profit.** Separate-agent review confirmed pre-settlement GOOD can be missed by a later period and pre-settlement WASTE counted twice across periods; concurrent reads can combine inconsistent facts. Additive immutable return cost-basis proof and read-only snapshot implementation are WIP. Missing proof now propagates UNKNOWN to details/CSV. Period-additivity, race, rollback, SQL/ACL drift and browser oracles are still required; NOT CLOSED. Original history is not rewritten or backfilled.


### M2 current increment after56e7010 — approved policy, bounded evidence, no release

- BL-244 P1 update: real Seller report, CSV and browser now reconcile440k income /25k COGS /415k gross /360k operating for one55k total carrier expense. Expense floor/missing declarations remain fail-closed; evidence is scoped to this carrier-costing slice, not complete post-handoff goods/refund accounting.
- BL-245 P1 update: real pre/post GOOD/WASTE, replay, virtual-period additivity, read-only snapshot, proof-unavailable details/CSV, real old-schema SQL return→upgrade without backfill, runtime positive capture, rollback, competing returns and settlement/dispute lock interleavings are tested. Literal overnight events, old-revision HTTP qualification and pre-return→future-settlement goods-refund closure remain outside acceptance; overall M2 remains OPEN.
- BL-246 P1 — Cost-basis readiness accepted a trigger with the correct name/OID but wrong WHEN/timing/events. Four real PostgreSQL drift tests reproduced FAIL in postgres-20261215T152448Z-444cc2da75f1. The capture now filters actions inside its function; readiness requires exact trigger shape (5/31/34), no WHEN/args/internal trigger, correct OID/enabled state and least privilege. Negative API tests now503 before stock/movement changes. Scoped fix verified in26-case costing group; independent final binding is recorded in current evidence.
- BL-247 P1 — Refund-pricing reader did not reconcile absent subsidy rows or frozen budget/taxability with original funding terms. Separate-agent review identified both gaps; the reader now checks strict types, per-item snapshots, original product-or-SKU eligibility/budget, zero expected taxable funding when subsidy proof is absent, source totals and Seller entitlement. Genuine voucher+loyalty checkout and contradictory original-manifest cases test this reader boundary. New metadata SQL INSERT protection, quantity reservations and executed goods refunds remain OPEN; no claim that a checksum alone proves economic provenance.

The Owner's goods-refund policy is approved; earlier pending-policy wording is historical. The goods money writer intentionally stays closed until complete allocation/quantity/verification/SQL integration. Neither Admin approval nor this calculator is proof of an executed provider refund. Existing no-real-money and LIVE/Academic/candidate protections remain in force.


Final scoped qualification for this increment: full Backend `costing-unit-final-20261215T153631Z`1765PASS/256SKIP/54subtests, source stable; first300s timeout retained as execution FAIL, same full suite rerun with480s budget423.53s. CostingPG `postgres-20261215T153000Z-c5c39cf28c56`26PASS/1browserSKIP; actual Seller browser `postgres-20261215T153232Z-16afaf082bc1`1PASS/13HTTP/6widths/no page or console errors; allocation `postgres-20261215T153318Z-342493f24276`28PASS; finance `postgres-20261215T153134Z-a36ca1b436e3`33PASS/1browserSKIP; claims `postgres-20261215T153134Z-9c9ad4e02b11`36PASS/1browserSKIP; stock/lifecycle `postgres-20261215T153134Z-7fe3f79ec91b`52PASS. These are scoped results, not additive image certification. Frontend178PASS/0SKIP/buildPASS; existing large map chunk warning retained.

`costing-baseline-217-reconciliation-20261215T153727Z.json/csv` individually map all217 baseline SKIPs:121 exact current PostgreSQL IDs PASS,96 not requalified. `costing-current-256-skip-inventory.json/csv` preserves every256 current unit SKIP with its own reason and current exactID receipt where available;39 new prerequisites are separate, never folded into the old33financePASS. Separate-agent final critical review is bounded PASS for costing/physical-return proof and allocator/reader, with source/artifact hashes checked and390/1920screenshots viewed; reviewer contribution of10temporal test oracles is disclosed. Parent validated final full Backend afterward. Executable goods refund, SQL pricing INSERT validation, future-settlement closure, provider and wholeM2/release remain OPEN. Changed-source pinned Gitleaks network-none scan/canaryPASS; final doc/commit binding is stored outside Git. No new GHCR image, Hosted CI or fresh vulnerability scan is claimed.


### M2 final refund integration — 16 December 2026 ICT, unreleased TEST

- **BL-248 P1 — Caller-controlled pricing-only mode bypasses unit execution validation.** Separate-agent SQL review identified a helper mode that must never be accepted as FinancialCase intent. Strict allowed keys now reject it before independently checking original unit/cash/commission/funding allocation. Raw SQL canary and runtime negatives PASS. Exact nine metadata keys, strict types and IS DISTINCT FROM also reject missing-key+junk/NULL replacement at checkout COMMIT; no hash-only authority.
- **BL-249 P1 — Concurrent or uncertain refunds can reuse quantities/cash or release an unresolved transfer.** Parent Order serialization plus pending/applied original-unit allocation now holds one exact plan, including UNKNOWN. Verified failure with protected evidence is required before rejection; replay, concurrent refund, settlement race and injected transaction rollback tests PASS. APPROVED remains a liability, never evidence of transferred money. Positive execution needs immutable original-channel verification; available evidence is MANUALLY_VERIFIED_TEST only.
- **BL-250 P1 — Full cash refund can prematurely restore all points or erase remaining funded-unit entitlement.** Per-unit original funding and exact economic commission are now distinct from voucher budget restoration. Genuine cash[4,0,14]/loyalty[0,1,1] checkout, zero-cash reversal and retained free-unit tests preserve remaining goods and Seller entitlement. Physical receipt subtracts only verified actual return movements, never cash refund quantity. BATCH return before first receipt and after real payout remain append-only with expected recovery/debt.
- **BL-251 P2 — Admin intake keeps stale quantity/quote after verified refund and ambiguous acknowledgement.** Backend availability uses one statement snapshot; shared UI refresh clears selection/amount and reloads holds/refunded/remaining. Real browser lost-ACK after actual commit proves one APPLIED POST, explicit GET recovery and refunded1/remaining1. Original white-login incident is unrelated and remains OPEN without its trace.
- **BL-252 P2 — Cohort CSV lacks explicit current-net columns after refund.** Added existing current-net Seller income and gross-profit values to CSV while retaining original settlement/trend semantics. Real refund after settlement, immutable ledger/debt and virtual two-period oracles reconcile860000 original,380000 recovery,480000 net,50000 COGS and430000 gross. No claim that virtual boundaries are actual overnight events or that cohort trend is transaction-period P&L.

Final evidence: frozen Backend1765PASS/299SKIP/54subtests; Frontend182PASS/buildPASS; workflow39PASS, allocation30PASS, claims36PASS, finance33PASS, stock/lifecycle52PASS, costing26PASS, temporal1PASS and real shared Admin browser5groups/89HTTP. Exact directories and limits are in MARKETPLACE_UPGRADE_STATUS.md and output/marketplace-upgrade/refund-current-skip-reconciliation.json/csv. All299 current skipped IDs separately PASS on actual admitted PostgreSQL/browser; baseline256 retains245 exactPASS plus11 explicitly replaced IDs, not256 inventedPASS. All96 older unresolved IDs have current exactPASS; prior121 history preserved. Claims fixture now uses genuine funding DDL; prior UndefinedTable failure remains recorded, assertions preserved. Its owner-based claims scope does not qualify all runtime ACLs.

Separate-agent final review verifies20 receipt/source/artifact bindings and accepts only this bounded TEST increment; one reviewer-authored temporal test disclosed. WholeM2 non-BATCH/mixed-method/multi-Shop/provider gaps remain OPEN. Go upstream metadata is stale, no fresh image/security certificate. LIVEb8, Academic,7aa6 images and writer locks unchanged; Commercial NO-GO.


### BL-253 P1 — AI image search lacks semantic out-of-domain rejection (Owner report,16 December2026)

OPEN. Owner reports non-flower inputs returning flower product cards. Source inspection at94ccd2d confirms legacy image-search selects catalogue products from palette alone; local SigLIP retrieval has family similarity/gap calibration but no semantic flower/product-domain classifier. Prior small calibration negatives include out-of-catalog flower photos and cannot prove rejection of unrelated objects. Cosine similarity and color are not domain evidence. No production incident reproduction or root trace has yet been collected; confirmed architectural gaps and Owner observation are distinguished.

Work in progress: explicit status/card boundary, local semantic domain admission, decoded-image quality validation and licensed group-disjoint validation/holdout. Required250-case dataset, rejection/false-rejection metrics, Sofia-red versus pale-pink-lily and actual API/browser evidence remain acceptance conditions. Do not close from threshold/LIMIT changes or reject-all behavior. No paid AI/provider, LIVE/Academic change or release approval.


### 16 December2026 — non-BATCH closure and reject-aware AI / redesigned interface (TEST)

- **BL-254 P1 — Non-BATCH physical returns could not be verified or reconciled.** The earlier batch_id/issue-only contract excluded actual VARIANT/PRE_ORDER shipments. Existing Admin verification now captures immutable nonbatch source/quantity/condition/stock delta. All four dispositions, replay, concurrent verification, runtime ACL/rawSQL/drift/overflow rollback and refund→receipt→settlement are qualified on PostgreSQL. Only original VARIANT GOOD can restock; PRE_ORDER capacity and financial history stay unchanged. Exact guard/owner/schema checks address review findings. No fake lots/costs.
- **BL-255 P2 — Physical report omitted non-BATCH return/waste evidence.** Independent review found verified quantities reported as0 when only batch movements were counted. Existing report JSON/CSV/UI now includes known physical amounts; COGS/gross remains UNKNOWN without genuine cost. Expected/actual oracles cover both sources and four dispositions.
- **BL-256 P2 — AI card falsely labels missing/partly unknown stock or PRE_ORDER as out of stock.** Require complete known variant stock before definite zero; preserve preorder/made-to-order labels and UNKNOWN. Independent UI review found the partial0/null edge; actual rendered fixture now covers it with no false out-of-stock label. Add-to-cart eligibility/RBAC is unchanged.
- **BL-257 P2 — Assistant small copy had insufficient contrast and inherited global Times.** Scoped typography, darker secondary copy and clear hierarchy fix the observed2.87:1/3.67:1 contrast to5.31:1/4.64:1. User then supplied a title screenshot with separated Vietnamese diacritics; the final heading uses nonitalic supported sans typography, normal spacing, NFC content and explicit browser checks. Widget/full, mobile/desktop and low-height geometry are recorded. This is TEST frontend, not a LIVE fix.
- **BL-258 P2 — Extreme-aspect valid image could divide by zero in quality sampling.** Independent reviewer identified a legal narrow image producing an empty Laplacian sample. Return LOW_QUALITY_IMAGE for insufficient grid dimensions before division; regression covers48x6400. New40-image quality holdout is separate from earlier failed diagnostic evidence.

BL253 update: two confirmed architectural paths now have rejection boundaries: old palette-only cards are refused without approved semantic evidence; Commercial local vectors pass paired text/image domain admission before catalog retrieval. Validation/holdout results, false rejection rates and real UI/API/PG evidence are recorded in MARKETPLACE_UPGRADE_STATUS.md. WholeBL253 remains OPEN for missing artificial-flower photos/broad identity retrieval acceptance; no LIMIT/threshold-only closure, no reject-all success claim. Consent/quota provider response compatibility was caught by full regression and restored without changing its existing test. Two old palette expectations were explicitly changed only because Owner prohibited color-only card authorization; all budget/species/delivery/stock assertions remain, now exercised with synthetic approved attributes and actual valid photo/auth.

M2 provider remains BLOCKED per official payOS no-sandbox docs; mixed-cart evidence covers selected groups and separate Orders, not atomic combined checkout. Prior299 mapping/11 replacements preserved. Original blank-login OPEN; no LIVE/Academic/candidate change, paid API, new resources or deployment. Commercial NO-GO.

- **BL-259 P2 — Admin non-BATCH confirmation displayed a fictitious empty lot label.** Separate reviewer found the shared confirmation still rendered `lô #` for null batch_id. It now explicitly says `không theo lô`; actual nonbatch browser checks that text and rejects an empty lot label. No approval, amount, stock or permission predicate was changed. Final browser/source binding is required before closing this UI slice.

Final regression after contractual image rejection and provider-status compatibility repair:1776PASS/327SKIP/54subtests, stable source. Original3FAIL run and exact supersession reasons retained; no financial assertion or PostgreSQL skip was relaxed. Final nonbatch confirmation browser includes explicit “không theo lô” oracle. Two secret scanner findings were confirmed as a pinned public tokenizer-file checksum, narrowly permitted by exact digest while retaining default rules and detected canary; no credential was removed from a report.


### BL-260 P1 — Identical catalog photos can authorize contradictory product declarations (16 December 2026, TEST fix under review)

Confirmed: the existing image-family matcher admitted every eligible offer sharing the winning photo without comparing current structured species/color/arrangement/material declarations. A family-identity score therefore did not establish that each offer described the pictured model. Read-only public catalog evidence and two streamed photo checksums at13:11UTC confirm #4/#8 share593485JPEG bytes and SHA256 b677dd05d721deac142f37c8e20ecafb1f1f0c0ea20382fce01ed2e51ad51562 while declaring different flowers/colors. No image upload, business write or AI-provider request was made on LIVE. Actual LIVE source SHA/digest was not exposed; b8 is the Owner baseline.

Owner explicitly confirmed these are intentionally two Shops selling the SAME model, with #4 as the descriptive reference. Duplicate photos across Shops are valid and must not be deduplicated into one merchant. On disposable TEST, compatible offers retain both Shops, SKU identities, independent100000/120000VND prices and2/7 stock. A further real PostgreSQL oracle reproduces the published inconsistent descriptions, changes ONLY the confirmed flower_type/color fields, and proves AMBIGUOUS→EXACT_MATCH with both offers; material remains unknown and no Order/Wallet transaction is created. A concrete TEST-only proposal and original fields are preserved in output/marketplace-upgrade/public-catalog-read-20261216T131113Z/test-metadata-correction.json. LIVE correction still requires separate approval; the Owner clarification alone is not write authorization.

WIP application guard reads current PUBLIC declarations for the winning SHA family in one SELECT, including members filtered from eligibility or beyond the20-card ranking cap. Explicit contradictions return AMBIGUOUS with no cards or fallback; compatible multi-Shop offers remain valid. No product names/IDs are hardcoded into runtime, no threshold/model retuning, new migration or financial writer. Frontend explains inconsistent catalog information and strips stale/suggested cards at the existing rejection boundary.

Scoped evidence: postgres-20261216T131751Z-0a94c4a70d62 image profile72PASS/0SKIP/source-stable, including17 pure metadata cases,9 PostgreSQL cases and46 existing image regressions; actual ASGI API+PostgreSQL rejection returns no products. Frontend192PASS/build and actual model/widget/full-page browser receipts are in the status file. These are uncommitted TEST-source evidence, not a new certified revision or LIVE fix.

OPEN: separate-agent final review is BLOCKED because reviewer turns exhausted workspace credits; no paid upgrade requested. Root self-review is disclosed separately. Missing structured attributes remain UNKNOWN; consistency is not novel visual species/color/style recognition. Conflicting public declarations can conservatively withhold a family, including an otherwise eligible offer; reviewed catalog data is still needed. Large-catalog query latency and broad novel/artificial-flower holdout remain unqualified. BL253 and the Owner's two AI P1 acceptance gates remain OPEN. Commercial NO-GO.


### BL-261 P1 — Same-photo matching accepted insufficient species/color declarations

OPEN / TEST WIP, REVIEW_PENDING. New actual HTTP/PG negative cases prove unknown flower_type or unrecognized color still yielded EXACT_MATCH and two product cards, despite the Owner requiring AMBIGUOUS when evidence is insufficient. Failure receipt postgres-20261216T132618Z-848ead7bcdc2 is retained; expected AMBIGUOUS/empty cards was not relaxed. Minimal structured flower/color evidence is now required after the existing family conflict check, with no inferred material/category, name fallback, popular-product fallback or cross-Shop merge. Frontend explains insufficient catalog information and clears cards.

Final scoped image90PASS, Frontend194PASS/build and actual widget/full browser/model/API/PG PASS are listed in MARKETPLACE_UPGRADE_STATUS. Both eligible same-model Shop offers retain independent Product/Seller/SKU/price/stock; unavailable offers are excluded. Availability filters include stock, suspended Shop, hidden product/inactive SKU, budget, area and a closed delivery date with calendar enabled. This is not broad routing eligibility, Seller-provenance attestation or visual taxonomy certification. Unknown public declarations conservatively withhold the same-photo family. Retained independent holdout78OOD yields0cards while flower domain false rejection remains17.74% (12.24% independent-photo subset); not reject-all acceptance. No metadata/label changes were made to improve those metrics. Current fix lacks independent final review and stays uncommitted; BL253/260/Owner AI P1 gates are not closed.

### BL-262 P2 — Disposable integration bootstrap lacks marketplace Admin prerequisites

OPEN / TEST harness only. Exact test_local_image_vectors.py run failed before collection: schema readiness correctly refused missing admin_operation_audits and operation_notifications. The diagnostic reran the same verified disposable target/schema preparation with exception details visible; no target/safety/readiness assertion was bypassed. Evidence multiseller-integration-20261216T133415Z and multiseller-integration-diagnostic-20261216T133524Z. This is FAIL_SETUP, not an application incident or a passed integration test. Repair requires the actual release-owned prerequisite migration chain in the isolated harness, with its own review; it is outside the current image matcher change. No LIVE migration or production-readiness weakening is authorized. Admitted image-profile/HTTP PG tests separately pass90 and do not substitute for this exact integration target.


### 17 December 2026 — parallel TEST qualification (unreleased, final REVIEW_PENDING)

- **BL-263 P1 — External failed/returned/disputed parcels disappear from Admin operations inbox.** Genuine lifecycle events leave parcelDELIVERING and intentionally create no Driver job, so the legacy selection omitted them. Red4FAIL/1PASS at040746Z-b44993b3fac6 retained. Latest-event plus protected unresolved-claim projection now includes each affected parcel once, omits normal transit/resolved cases and routes Admin to existing ExternalClaimWorkspace. Current050601Z-c49112822239 five PG/API cases and a52463588fcf actual browserPASS. Independent bounded source/receipt review exists; wholeM5/LIVE qualification is not implied.
- **BL-264 P1 — New follower save/quote can deadlock checkout through lock inversion.** Separate reviewer traced actual checkout User→Voucher versus drafted save/hook Voucher→User. Both shared quote/checkout and new paths now lock User before Voucher. Genuine competing save/checkout/unfollow interleavings PASS in current26-case M3 PG group; no financial expectations changed. Final independent binding pending.
- **BL-265 P1 — Initial follower publication can narrow an already-used ordinary voucher.** New publication rejects nonzero used_count OR recorded VoucherRedemption history; existing publication audience remains immutable. Actual historical-redemption/counter negatives preserve existing code/funding/redemption facts. Scope is recorded history/usage, not every unqualified legacy or fully released-history lifecycle; no retrospective ledger/snapshot rewrite. Broader cases and final independent review remain OPEN.
- **BL-266 P2 — Delayed Follow response overwrites another Shop/account view.** Request generation now guards success/error/finally; actual deferred ShopA response after ShopB navigation cannot change its state. Current shared Customer browser050601Z-5c13a4f35e22 PASS. Shop offers/prices/SKU/stock are never merged.
- **BL-267 P1 — Disabling community bypasses persisted follower eligibility.** Central voucher hook is unconditional. On Commercial PG, any3table/guard-function footprint triggers trusted schema checks even when featureoff; follower code then503, partial/drop/disabled guard503. Legacy no-footprint ordinary-code path stays explicit. Current quote→flagoff→checkout/no-write negatives PASS. Arbitrary privileged removal of ALL footprint objects is not covered; rollback must not assume old code understands the new audience.
- **BL-268 P2 — Draft M3 readiness does not detect column-level permission drift.** Independent review identified missing effective column ACL coverage, without asserting an application exploit. Root added exact empty-column-ACL expectation and two real runtime-role/PUBLIC-column grant negatives; current4runtime PG cases PASS including publication/follow/save and owner/RBAC denial. No production permission was changed; final review of this hardening is pending after reviewer credits exhausted.

BL262 setup now TESTED: actual guarded release prerequisite migrations and1+2current PG tests PASS. The later static cleanup assertion false-positive was resolved by a stronger complete effective-privilege probe (expectedSELECT/INSERT), not modifying the existing static guard or allowing destructive cleanup. TEST-only finance fixture rights for existing reservation release and approval SELECT were restored narrowly; no owner fallback or real financial transfer.

BL253 AI P1 remains OPEN. All11old rejected flower cases are individually diagnosed before catalog filtering; fresh independent manifest419abe...0977 and frozen candidate selection were evaluated once. V2 domain138/149flower,0/105clearOODaccepts, FRR7.38% exceeds5%; activeV1 on those same vectors117/149(FRR21.48%),0/105. Candidate remainsOFF and active policy unchanged.15ambiguous labels produce6IN/1OUT/8AMB, explicitly not claimed rejected.80fixed transformed identity queries yield rawTop1100%, pipelineTop1/coverage60%, returned-card identity precision100%; not natural-view SKU/species/color accuracy and not95%pipeline acceptance. No similarity threshold or holdout label was changed to obtainPASS. New optimized candidate needs another untouched holdout; no reuse of these results as independent acceptance.

Full native1808PASS/391SKIP/54subtests, Frontend194PASS/build, image93PG/pure, M3main26PG, runtime4PG, Admin/Seller/Customer browsers, M2refund39/mixed2/reverse1 and M5fivePG/browser evidence/limits are listed in MARKETPLACE_UPGRADE_STATUS.105/391have exact current Backend/test-source-bound supplementalPASS;237historical and49unqualified remain explicit, rawSKIP staysSKIP. Review reports are bounded to their source; final root changes remain REVIEW_PENDING because reviewer credits were exhausted. No purchase, LIVE/Academic write, deploy, paid provider or image certification. Original blank-login OPEN; M2actualprovider/M6, security freshness/checkpoint/BL173 and Commercial NO-GO remain.
### BL-269 P2 — Storefront camera entry opened Assistant instead of marketplace image search

TEST implementation. The Home search handler directly navigated to `/ai`. Storefront camera links now enter `/image-search`, where an opt-in Commercial TEST API uses the existing CBIR and product eligibility. Distinct same-sample Shop offers stay separate. Camera permission, crop and authenticated consultation have explicit user actions. AI P1 quality gates remain OPEN. The current Commercial Caddy camera policy and real-device camera qualification are separate blockers.

### BL-270 P2 — Closing camera cleared the visible preview but retained the photograph used for search

Independent review traced the conditional canvas unmount. The preview now redraws when returning from camera. The browser fixture compares canvas data after closing two unavailable-camera states. Crop controls require confirmation before search. Camera tracks stop on capture, close, unmount, page hide and file selection.

### BL-271 P2 — Account headers were attached to the standalone public image request

Independent review found that the shared client attached an explicit session header even with fetch credentials omitted. The public request now bypasses session headers and auth transitions. Browser coverage checks Cookie, Authorization and X-AI-Flower-Session after real TEST authentication. The endpoint does not take image file bytes. Browser limits, historical failed runs and review scope are listed in the marketplace status.

### BL-272 P2 — Caddy returns 404 for direct Visual Search and its entry document blocks camera

Reproduced on the `9745d71` Caddyfile using the cached certified Caddy binary. `GET /image-search` returned 404 and Home delivered the normal Commercial camera deny policy. The updated route returns 200, including on refresh. Independent review verified the opt-in requires a Commercial build, an explicit local TEST flag, a loopback host and a direct loopback peer. The camera policy is set on the entry document so it remains effective during SPA navigation. The normal public-host policy continues to deny camera and microphone. [Baseline reproduction](output/marketplace-upgrade/final-camera-baseline-20261217T082636Z/receipt.json) · [Caddy and Chrome virtual-device receipt](output/marketplace-upgrade/final-camera-caddy-20261217T081853Z/receipt.json)

Camera switching now uses the device identifier obtained after permission and releases the previous track. The model/API/PG browser fixture asserts a switch across two simulated devices and Back releasing the current stream. The first post-change certified-binary fixture timed out with Chromium's generated fake media. An isolated retry with a deterministic synthetic clip passed and both receipts remain retained. Android, iOS, physical desktop webcam and Railway policy qualification remain blocked or unverified. This result does not close BL-173 or authorize a public camera policy.

### BL-273 P2 — Báo giá voucher Shop nội thành thiếu định danh nhóm checkout

Review độc lập trên diff TEST xác nhận `/vouchers/validate` làm mất `mixed_shop_id` trước khi ký báo giá. Nhóm có voucher Shop hợp lệ có thể nhận token khác phạm vi mà checkout yêu cầu. Bản sửa chuyển Shop đến hàm báo giá và giữ kiểm tra quyền sở hữu, phương thức giao và voucher theo nhóm ở backend. PostgreSQL xác minh API từ chối voucher toàn sàn ở cả đường báo giá lẫn kiểm voucher nhóm. Voucher Shop hợp lệ giảm đúng 1.000 VND và token nhận từ API voucher tạo đúng đơn COD. Phát lại cùng khóa trả lại đơn cũ. [JUnit PostgreSQL](output/marketplace-upgrade/postgres-20261217T111858Z-c589384ee1b0/junit.xml)

### BL-274 P2 — Nhánh Mixed Checkout đọc payload trước cổng thanh toán hiện hành

Hai ca native xác nhận kiểm tra nhóm đọc `mixed_shop_id` trước khi trả lỗi tài khoản chưa được mở hoặc thiếu `Idempotency-Key`. Đã khôi phục thứ tự kiểm tra cũ trước khi đọc phạm vi của nhóm. Cả hai test gốc đạt theo kỳ vọng cũ. Bộ runtime/payOS/phân bổ đạt 59 PASS, 12 SKIP có lý do. [JUnit kiểm tra guard](output/marketplace-upgrade/voucher-reservation-runtime-guards-20261217T123823Z/junit.xml)

### BL-275 P1 — Thứ tự khóa và thời hạn giữ voucher chung có thể tạo trạng thái không nhất quán

Review độc lập phát hiện vòng chờ Shop/Voucher trong bản phát triển và nguy cơ xác thực cũ còn hiệu lực khi chờ khóa. Bản TEST khóa Customer và tái kiểm danh tính, rồi khóa Shop/Product/SKU trước Voucher. PostgreSQL dùng khóa Voucher chung tại điểm ghi Order/hủy, tự đóng dấu giờ và kiểm so khớp phần giảm, tiền, Shop và tập dòng. POST dừng yêu cầu không có phản hồi ghi dấu kết thúc dưới cùng khóa Customer. Ca 11 PASS xác nhận tranh lượt cuối, giữ/trả lượt, chặn hủy khi chưa rõ payOS, replay, refund, settlement và MIS trên dữ liệu tổng hợp. [JUnit PostgreSQL](output/marketplace-upgrade/postgres-20261217T123823Z-5d681cbf28ca/junit.xml)

### BL-276 P2 — Storefront thêm cờ cộng đồng khi tính năng chưa được bật

Lượt PostgreSQL trên `ed62635` tái hiện lỗi hợp đồng `/storefront-mode` trong Commercial demo. Backend chỉ công bố cờ khi bật cấu hình cộng đồng và môi trường không ở chế độ chỉ đọc. Kỳ vọng của test được giữ nguyên. [Lượt tái hiện](output/marketplace-upgrade/refund-prerequisites-dispatch-20261217T141746Z-ecc313db2828/junit.xml) · [Lượt xác minh](output/marketplace-upgrade/refund-prerequisites-dispatch-20261217T145527Z-cce40e817a02/junit.xml)

### BL-277 P2 — Giữ chỗ voucher cước cần kiểm lại proof sau khi chờ khóa

Review độc lập tìm thấy khả năng proof hết hạn trong khi chờ khóa Shop/Product/SKU. Backend kiểm lại chữ ký trước khi tạo lease. PostgreSQL yêu cầu `READ COMMITTED` để phép đếm quota sau khi chờ khóa đọc được hold vừa commit. Các điều kiện này bảo vệ giữ chỗ trước tạo đơn trên TEST. Checkout đã trừ cước và đối soát tài chính vẫn chờ triển khai.

### BL-278 P1 — Giữ chỗ voucher cước cần đối chiếu mức giảm theo chính sách

Review độc lập xác định ràng buộc preview chỉ kiểm tổng, trần và số học từng nhóm. Khi gắn giữ chỗ vào Order trên TEST, PostgreSQL tính lại điều kiện tối thiểu, phần trăm, trần và cách chia VND theo nhóm từ dữ liệu báo giá. API kiểm chữ ký và phạm vi dữ liệu báo giá trước khi ghi. Không dùng bằng chứng này để chứng nhận xác thực chữ ký ở tầng SQL. Phát hành và giữ voucher đã phát hành giới hạn ở nhóm giao qua hãng cho tới khi có nghiệm thu COD/Driver.

### BL-279 P1 — Bằng chứng hoàn và thứ tự khóa khi trả lượt voucher cước

Hồi quy PostgreSQL tái hiện lỗi tên cột quyết toán trong guard release, khiến transaction hoàn hợp lệ bị rollback. Review độc lập phát hiện thêm thứ tự khóa đảo giữa voucher tiền hàng và voucher cước. Bản sửa dùng đúng khóa của settlement, yêu cầu chứng từ hoàn đúng số thực thu nếu đã thu, loại payment attempt chưa rõ hoặc có receipt chờ xử lý ở nhánh chưa thu, và khóa voucher tiền hàng trước mã cước ở cả checkout và hủy. Lượt test cạnh tranh trực tiếp giữa checkout và hủy cùng hai loại voucher vẫn cần bằng chứng riêng.

### BL-280 P1 — Đảo tài trợ cước sau bàn giao cần quyết định và bút toán riêng

Review độc lập xác minh FinancialCase hiện giới hạn tiền cước hoàn theo số khách thực trả. Phần tài trợ cước của sàn vẫn được giữ trong phép tính quyết toán và chi phí MIS. Trường hợp cần giữ hoặc đảo tài trợ sau bàn giao, kể cả khi cước khách trả bằng 0, chưa có quyết định tài chính bất biến và bút toán điều chỉnh sau quyết toán. Shipping Voucher Financial Closure còn OPEN. [Hồ sơ TEST](output/marketplace-upgrade/shipping-voucher-order-checkpoint/verification.json)

### BL-281 P2 — Đơn một nhóm và thay đổi voucher chặn giữ ưu đãi độc lập

Giao diện và API cũ yêu cầu tối thiểu hai nhóm cho kế hoạch voucher toàn sàn. Chrome và Edge trên TEST cũng tái hiện việc giữ voucher cước làm mất proof còn hạn của tiền hàng, khiến nút giữ voucher tiền hàng bị vô hiệu hóa. Bản sửa cho một nhóm dùng cùng vòng đời giữ lượt và tách proof phạm vi khỏi báo giá thanh toán. Khi đổi ưu đãi phải xem báo giá thanh toán mới trước khi tạo đơn. Khi điều kiện giao hoặc dòng hàng đổi thì bỏ proof tương ứng. [Hồ sơ browser và PostgreSQL](output/marketplace-upgrade/stacked-voucher-checkpoint/verification.json)

### BL-282 P2 — Trạng thái mã Shop và tổng ưu đãi có thể hiển thị sai nhóm

Review độc lập phát hiện việc đối chiếu riêng chuỗi mã có thể đánh dấu mã Shop của nhóm khác là đã kiểm tra, và tổng ưu đãi có thể trộn lượt giữ với đơn đã tạo. Bản sửa xác định mã đã kiểm theo khóa nhóm và báo giá còn hạn. Tổng trong màn chọn voucher chỉ gồm phần giảm đã xác nhận cho các nhóm chưa tạo đơn.

### BL-280 — Đảo tài trợ cước sàn cho kiện qua hãng trên TEST

Kết luận tranh chấp và FinancialCase lưu mức đảo độc lập với tiền hoàn cho Customer. Guard PostgreSQL kiểm tổng tiền theo kiện và kết luận, đứng chung khóa Order với quyết toán. Case chưa thực hiện giữ trần khả dụng. Case đảo thuần không đổi Payment, không tạo chứng từ chuyển tiền và không trả lượt voucher sau bàn giao. Quyết toán trước hoặc sau khoản đảo dùng cùng tài trợ ròng; sau khi Seller đã nhận quyết toán, ghi thu hồi hoặc công nợ qua ledger hiện có. Review độc lập xác định cần khóa khả năng thao tác nếu thiếu guard kết luận, closure hoặc tài chính và không hiển thị bước chuyển khoản cho khoản đảo thuần. Bản sửa giữ riêng tài trợ trên kiện đã quyết toán và khoản đảo trước quyết toán. Phạm vi cước do Seller tài trợ và COD/Driver còn OPEN. [Hồ sơ TEST](output/marketplace-upgrade/shipping-grant-reversal-checkpoint/verification.json)

## BL-204 — Minimum payable thiếu ngưỡng theo Order (P1)

Customer trên baseline `435a687`. Hồi quy gọi bộ tính Backend với tổng 1 và 999 VND, không có dữ liệu khách thật. RED nhận được giá trị này vì guard cũ chỉ yêu cầu tổng dương. Chính sách Owner yêu cầu tối thiểu 1.000 VND trên từng Order thương mại và ngưỡng cao hơn khi phương thức đã được xác minh.

Bộ tính mới dùng cùng quy tắc cho báo giá, kiểm voucher và tạo đơn. Luồng kiện qua hãng định giá theo cước thực trả từ giữ chỗ. Voucher cần điều khoản cho phép giới hạn mức giảm. Khoản giảm tượng trưng bằng 0 không tạo redemption. Money snapshot SQL đối chiếu Order và Payment lúc commit. Checkout giữ nguyên giao dịch cũ, refund, ledger và điều kiện mở payment.

Bằng chứng và phạm vi chốt theo [hồi quy](output/final-defense-readiness/FINAL_REGRESSION_REPORT.md) và [đối soát](output/final-defense-readiness/FINANCIAL_RECONCILIATION.md). Tài chính TEST dùng dữ liệu tổng hợp và provider mô phỏng. Merchant-specific payOS vẫn BLOCKED. Cổng COD hiện hành vẫn yêu cầu tiền hàng dương trên từng kiện, nên ca tiền hàng bằng 0 chỉ được chứng minh ở cấu hình cho phép và Shipping Financial Closure còn OPEN.

## BL-205 — Phân bổ voucher chung có thể hụt mức giảm có thể tài trợ (P1)

Lượt phản biện tái hiện trên oracle một nhóm 1.000 và một nhóm 9.000 VND, không có cước. Tính 500/4.500 rồi cắt nhóm đầu làm hụt 500 VND dù phần hàng đủ điều kiện của nhóm hai còn khả năng phân bổ. Bộ phân bổ đã chuyển phần còn lại theo sức chứa nhóm đủ điều kiện, sau đó tính lại allocation nguyên VND và nguồn tài trợ. Thêm regression `test_mixed_cap_redistributes_to_eligible_capacity_before_reducing_voucher`.

## BL-206 — Trạng thái điều chỉnh voucher và báo giá cước cũ (P2)

Trong draft, giữ voucher cước có thể để lại proof tính tiền theo cước gốc. Giá đã giữ theo nhóm cũng từng mất dấu điều chỉnh trên báo giá cuối. UI yêu cầu báo giá mới sau khi giữ hoặc bỏ voucher cước. Backend ký số cước/method đã báo, kiểm lại số cước trong giao dịch ghi và bảo toàn thứ tự khóa voucher tiền hàng trước voucher cước. Khi điều chỉnh phân bổ, lưu dấu ở snapshot của nhóm giữ lượt và hiển thị lại trên giá đơn. Lượt review riêng đã kiểm lại logic trong diff. Hành trình ba lớp ghi Order với hai voucher hàng và hoàn theo từng voucher vẫn BLOCKED.

## BL-207 — Ghi Order ba lớp voucher giao qua hãng (P1)

Checkpoint a7f53c1 chứng minh phép tính xem trước. Lượt RED trên PostgreSQL với dữ liệu tổng hợp xác nhận kế hoạch dùng hai redemption cũ va vào unique index theo Order. Phương án triển khai giữ một redemption toàn sàn ở cấu trúc hiện hành và thêm chứng từ riêng cho Shop. SQL đối chiếu bảng Shop với snapshot kiện, từng cart line và OrderItem bất biến, nguồn tài trợ sàn, Payment và tổng Order. Trigger theo dõi hủy trước bàn giao và hoàn theo số lượng. Không ghi giảm tiền Shop như tiền Customer được hoàn hoặc như chi phí tài trợ sàn.

Kiểm thử theo vai trò Customer, Seller và Admin qua REST/PostgreSQL. Oracle giao qua hãng 500.000 tiền hàng, Shop giảm 50.000, sàn giảm 90.000, cước gốc và ưu đãi cước đều 35.000, tạo Order/Payment 360.000 VND. Hồi quy có retry, từ chối tổng client sai, hủy chưa thanh toán, hoàn toàn phần trước bàn giao và hoàn một nửa sau settlement với thu hồi 202.500 VND. Chứng từ gốc và ledger settlement bất biến. Hỗ trợ một kiện độc lập và mã Shop Seller tài trợ trong Commercial TEST; giữ lượt voucher sàn xuyên nhiều Order khi đồng thời có Shop, điểm thưởng phối hợp và provider thật còn mở.

Lượt phản biện phát hiện bản nháp có thể cho hủy tổ hợp hai voucher tiền hàng khi đã giữ yêu cầu payOS mà không có voucher cước. Cổng hủy hiện kiểm cả chứng từ Shop và giữ Order, stock, voucher nguyên trạng đến khi xác minh. Hồi quy thêm ở `test_unresolved_payos_attempt_blocks_cancel_when_only_goods_vouchers_are_stacked`. Kiểm SQL cần đúng TEST provenance, role, dấu cấp quyền và trigger; bảng chứng từ bất biến và down migration từ chối xóa khi có dữ liệu.

## BL-208 — MIS vẫn tính hàng hoàn 0 VND vào số đã bán (P2)

Tái hiện bằng FinancialCase PostgreSQL thật với hàng do Seller và do sàn tài trợ. Thanh toán giữ trạng thái PAID vì không có dòng tiền hoàn khách. Điều kiện MIS cũ xét tiền hàng hoàn dương nên vẫn tính số lượng gốc. Điều kiện mới nhận chính xác quantity JSON dạng số nguyên dương của FinancialCase đã áp dụng. Hàng hoàn kiểu này đi vào nhóm cần rà soát số lượng theo policy hiện hành. Bút toán cước 0 VND hoặc chứng từ không có số lượng hàng hợp lệ không làm giảm số lượng bán. Cover API MIS, kiểm kê và negative controls.

## BL-209 — Ví Driver hiển thị sai báo cáo COD đã bị từ chối (P2)

Tái hiện trên PostgreSQL: báo cáo thu COD dương đã có kết quả REJECTED vẫn hiện trong số tiền chờ đối soát. Projection chọn lần báo gần nhất theo kiện rồi chỉ giữ bản ghi thu dương chưa có quyết định. Hồi quy bao gồm từ chối, báo lần mới, duyệt và lần mới nhất NOT_COLLECTED. Kiểm số dư, quyền lợi và trạng thái tài chính dùng bằng chứng cũ; thay đổi này ở projection báo cáo.

Các nhóm Shipping Financial Closure còn mở gồm giữ trước tiền Seller, COD nội thành theo cước gốc, phí bù Driver/remittance, thu hồi tài trợ nội thành và đối soát tài chính xuyên bốn vai trò. [Hồ sơ hồi quy](output/final-defense-readiness/FINAL_REGRESSION_REPORT.md)

## BL-210 — Số tiền báo giá bị ngắt dòng ở 320 px (P3)

Ảnh Chrome trên TEST cho thấy 50.000, 30.000 và tổng 800.000 VND bị tách chữ số dù trang không tràn ngang. Nhãn voucher và số tiền cùng co trong flex, trong khi container cho bẻ chuỗi ở mọi ký tự. Đã để nhãn xuống dòng và giữ từng giá trị tiền nguyên một dòng. Hồi quy trình duyệt đo hình chữ nhật dòng của mỗi số tiền tại cả sáu viewport. [Báo cáo hồi quy](output/final-defense-readiness/FINAL_REGRESSION_REPORT.md)

## BL-211 — Ví Driver vẫn tính khoản ứng COD sau quyết toán trực tiếp (P2)

PostgreSQL TEST trả 1.600.000 VND ứng chưa xử lý cho hai kiện, trong khi chứng từ của kiện đã quyết toán cho thấy Driver thu hồi đủ 800.000 VND. Projection mới đối chiếu khoản ứng, lần giao, Driver, kiện, Payment COD, báo cáo thu được duyệt và quyết toán DIRECT. Ca hồi quy có xác nhận Seller đến sau khi duyệt tiền khách và một kiện khác vẫn chờ quyết toán. Bản sửa thay đổi báo cáo số dư, giữ nghiệp vụ ghi sổ hiện hành. [Bằng chứng](output/final-defense-readiness/STRICT_PROFESSOR_AUDIT.md)

## BL-212 — Báo giá nội thành mất proof khi tiền Driver có phần lẻ VND (P2)

Báo giá cước nguyên VND từng bỏ proof nếu cước nhân tỷ lệ Driver có phần thập phân. Dùng chung quy tắc thương mại làm tròn HALF_UP một lần trong proof. Ca nội thành 9.003 VND ở tỷ lệ 80% lưu quyền lợi Driver 7.202 VND trong dữ liệu báo giá. Preview tách cước gốc, cước khách và phần ưu đãi của từng nguồn. Ghi đơn COD nội thành với voucher cước và quyết toán Driver vẫn còn mở. [Đối soát](output/final-defense-readiness/FINANCIAL_RECONCILIATION.md)

## BL-213 — Trang sản phẩm hiển thị lệch điểm đánh giá tại biên làm tròn (P3)

Hai vị trí trên trang sản phẩm hiển thị 4,0 với 20 đánh giá hợp lệ có điểm trung bình 4,05, trong khi API trả 4,1. Helper hiển thị chung làm tròn từ tổng điểm nguyên về một chữ số thập phân theo hợp đồng Backend. Chrome và Edge xác nhận 4,1 ở cả hai vị trí tại sáu viewport trên API loopback và fixture SQLite. [Bằng chứng](output/final-defense-readiness/STRICT_PROFESSOR_AUDIT.md)

## BL-283 — Mã chứng từ cước và rút tiền chưa được kiểm trùng hai chiều (P1)

Lượt phản biện chỉ đọc xác định schema TEST có thể cài đối soát cước mà thiếu bảng ví Driver. Nhánh rút tiền từng thoát sớm trước khi kiểm chứng từ cước đã duyệt. Bản sửa khóa theo mã chứng từ ở cả hai hướng, kể cả khi chưa có schema ví Driver. Dữ liệu tổng hợp trên PostgreSQL kiểm từ chối cùng một mã ở lần ghi kế tiếp. [Bằng chứng](output/final-defense-readiness/STRICT_PROFESSOR_AUDIT.md)

## BL-284 — Hoàn dòng miễn phí do voucher Shop có thể bỏ sót phân bổ (P2)

Đơn nhiều dòng có thể thanh toán dương trong khi một dòng được Shop giảm hết. Công thức phân bổ theo giá tiền đã thu không tính được dòng giá 0. Bản sửa đối chiếu đủ số lượng dòng đã thu hồi, ghi điều chỉnh Shop riêng theo chứng từ gốc và giữ chính sách ngân sách. Xử lý một lần, không sinh giao dịch hoàn tiền Customer khi thực thu bằng 0.

## BL-285 — Đảo tài trợ Seller làm thay đổi lợi nhuận gộp ban đầu trên MIS (P2)

Phản biện phát hiện báo cáo dùng khoản tài trợ sau đảo ở cả cột ban đầu và cột sau điều chỉnh. Bản sửa đọc giao dịch CAPTURE cho giá trị tại quyết toán, ghi đảo tài trợ vào giá trị ròng và dùng cùng số liệu cho JSON và CSV.

## BL-286 — Dừng tạo checkout mới chặn xử lý nghĩa vụ nội thành đang mở (P2)

Tài xế và Admin cần tiếp tục xác minh tiền nộp, tiền bù và hồ sơ đảo tài trợ của đơn TEST đã giao trong lúc tạm ngừng checkout mới. Bản sửa kiểm lại TEST, quyền tài chính, chế độ khôi phục và chứng từ theo kiện hiện có. Cổng tạo checkout mới giữ các điều kiện riêng.

## BL-287 — Tên truy cập của trường phương thức phát hành voucher cước (P3)

Chrome tái hiện tên truy cập gồm cả nội dung các option khi label bọc select. Gắn label theo ID và xác minh lại bằng selector theo tên truy cập trên cả hai trình duyệt.

## BL-288 — MIS đếm dòng Shop miễn phí đã hoàn vào số lượng bán (P2)

Lượt đối chiếu độc lập phát hiện đơn COD thu đủ vẫn giữ trạng thái PAID khi dòng hoàn có giá 0 VND. MIS chỉ xét số tiền hoặc `unit_allocation`, nên bỏ sót dòng miễn phí nội thành đã có chứng từ. Ca PostgreSQL giao thành công, quyết toán rồi hoàn cả dòng tái hiện `refund_has_item_units=false`. MIS nay dựa thêm vào bút toán điều chỉnh voucher Shop gắn với FinancialCase đã áp dụng trên TEST. Hồi quy kiểm số lượng trước và sau khi hoàn 0 VND, cùng ca chỉ đảo tài trợ cước trước đó. Ca Seller cũng đối chiếu phần cước giảm từ 8.703 xuống 8.303 VND sau đảo và lợi nhuận gộp ban đầu giữ nguyên.

## BL-289 — Làm mới trang voucher trả HTTP 404 qua Caddy (P2)

Chromium chuyển trang được trong SPA, nhưng Caddy trả 404 khi mở trực tiếp `/vouchers` và `/vouchers/?saved=true`. Regex danh sách route thương mại thiếu route có trong `App.jsx`. Đã bổ sung đúng route và thêm hồi quy HTTPS cho đường dẫn có và không có dấu gạch chéo. Kiểm Caddy cục bộ trên 28 yêu cầu xác nhận hai đường dẫn trả 200, đường dẫn con ngoài hợp đồng vẫn trả 404.

## BL-290 — Catalog công khai tính hàng đã hoàn 0 VND vào lượng bán (P2)

Trên PostgreSQL, ca có biên nhận giao hai sản phẩm và hồ sơ hoàn đã áp dụng với `unit_allocation.quantity=1`, tiền hoàn hàng 0 VND, vẫn trả hai sản phẩm đã bán. Sửa catalog dùng chung điều kiện chứng từ giữa bảng xếp hạng nội bộ và catalog, gồm phân bổ số lượng đã áp dụng và bút toán Shop nội thành. Chỉ loại kiện khỏi số lượng đã xác minh khi có chứng từ tương ứng. Ca tài trợ cước, số lượng dạng chuỗi và hồ sơ chờ duyệt vẫn giữ kỳ vọng cũ.

BL-208 trong `dfc90437` xử lý MIS kiện qua hãng với nguồn `unit_allocation`. BL-288 trong `e916a79` nhận thêm nguồn chứng từ Shop nội thành tại MIS. BL-290 phát hiện cùng giả định về tiền hoàn ở truy vấn catalog độc lập. Hai mục lịch sử cùng số BL-208 có nội dung khác nhau. Đối chiếu bản ghi MIS bằng commit và tiêu đề mục.

## BL-291 — MIS báo đủ điều kiện quyết toán khi còn thiếu chứng từ cước (P2)

Hai ca PostgreSQL có đủ chứng từ tiền khách, nhưng chứng từ tiền nộp hoặc bù cước chưa được duyệt. MIS báo `ELIGIBLE` trong khi dịch vụ từ chối quyết toán. Báo cáo và hàng đợi Admin dùng chung điều kiện chứng từ với dịch vụ ghi. Kiện hoàn toàn bộ có chứng từ hợp lệ đi theo hợp đồng quyết toán nội thành. Kiểm cờ sẵn sàng, lý do còn chờ và trạng thái sau khi duyệt trên cùng fixture.

## BL-292 — Nhãn MIS mô tả nhầm hồ sơ hoàn có số lượng (P3)

Admin và Seller thấy thông báo thiếu số lượng ngay cả khi PostgreSQL có chứng từ hoàn dòng hàng. Sửa nhãn phản ánh chính sách rà số lượng bán của kiện có hoàn. CSV bổ sung cờ chứng từ và thông tin điều kiện để đối chiếu với JSON.

## BL-293 — Màn đối soát COD mở nút quyết toán trong lúc hồ sơ hoàn đang chờ (P2)

Phản biện độc lập tìm thấy báo cáo COD dùng cờ riêng chỉ xét tiền thu và chứng từ cước. Hàng đợi Seller Finance và API ghi áp dụng thêm điều kiện chờ hồ sơ hoàn, trạng thái Seller và chứng từ quyền lợi Driver. Đã dùng chung kiểm tra điều kiện cho Admin, gắn nút với đúng báo cáo thu còn hiệu lực và hiển thị lý do chờ. Hồi quy giữ phản hồi từ chối ở cả hai hướng tài trợ khi có hồ sơ hoàn chờ, rồi kiểm nút trở lại sau khi trạng thái đó được giải quyết.

Lượt review kiểm thêm lúc bật cổng vận hành. Kiện đã có snapshot cước TEST không được dùng quy tắc COD thông thường khi đối soát nội thành bị khóa. Fixture dùng đơn đủ điều kiện theo cohort COD và xác nhận API giữ nút quyết toán ẩn.

## BL-294 — Giao diện khởi động chờ vô hạn khi mô-đun treo hoặc lỗi trước khi React chạy (P2)

Trên build Commercial `bfd8725`, Playwright giữ yêu cầu mô-đun entry hoặc cho mô-đun TEST ném lỗi trước lần render đầu tiên. Sau 15 giây mô phỏng, giao diện vẫn báo đang mở. Listener cũ chỉ xử lý lỗi tải tài nguyên từ phần tử script hoặc modulepreload. Đã thêm mốc 12 giây để thông báo dự phòng chuyển sang trạng thái lỗi nếu React chưa thay thế nó. Đường tải lại vẫn do người dùng chọn và test xác nhận không có yêu cầu ghi hay tải lại tự động. Ca 404 và sai MIME giữ hành vi cũ. Đây là bằng chứng phục hồi trên TEST. Nguyên nhân của sự cố đăng nhập lịch sử vẫn OPEN.

## BL-295 — Kiểm tra phiên không kết thúc khi máy chủ giữ kết nối (P2)

Trên route hồ sơ của build `bfd8725`, giữ GET `/auth/me` không trả lời làm giao diện kiểm tra phiên chờ quá 15 giây mô phỏng. Phiên chỉ nhận tín hiệu hủy khi rời trang nên màn thử lại không xuất hiện. GET xác minh phiên nay có hạn 10 giây và tiếp tục nhận tín hiệu hủy từ component. Hồi quy xác nhận lỗi kết nối và timeout đưa ra nút thử lại, phiên khách được chuyển đến login khi máy chủ trả 401, không gửi thao tác ghi.

## BL-296 — Kiểm tra phiên không chạy khi trình duyệt thiếu `AbortSignal.any` (P2)

Reviewer riêng mở `/profile` trên build `01b8b89` trong Chromium loopback với `AbortSignal.any` tắt. Mong đợi GET phiên được gửi và khách chưa xác thực được chuyển về login. Thực tế màn báo lỗi chung xuất hiện trước request. `api.me()` gọi phương thức ghép tín hiệu đồng bộ trước khi trả Promise. Hàm đọc có thời hạn nay chuyển tiếp tín hiệu hủy bằng listener một lần, xử lý tín hiệu đã hủy và dọn listener cùng timer khi hoàn tất. Ca thêm `session-probe-without-abort-signal-any` tái hiện trên `01b8b89` và đạt trên build đã sửa ở Chrome và Edge. Hạn GET phiên giữ 10 giây.

## BL-297 — Danh mục phân trang không có đường thử lại khi GET bị giữ (P2)

Reviewer riêng giữ phản hồi GET danh mục đã lọc. Sau 60 giây mô phỏng ở 320 px, Edge vẫn báo đang tải. Mong đợi thông báo lỗi và nút thử lại. Tín hiệu trước đây chỉ được hủy khi unmount hoặc thay bộ lọc, nên khi kết nối treo nhánh báo lỗi không chạy. GET phân trang nay có hạn 15 giây và giữ hủy theo component. Ca `catalog-page-times-out-and-retries` kiểm timeout, bấm thử lại, nhận dữ liệu và giữ nguyên document. Ca RED thấy nút không xuất hiện trên `01b8b89`, Chrome và Edge đã qua ca GREEN trên build có bản sửa.

## BL-299 — Hủy chỉnh sửa tên hồ sơ vẫn hiển thị bản nháp (P3)

Customer fixture mở hồ sơ, bấm Sửa, điền tên và bấm Hủy. Mong đợi tên đã lưu hiển thị lại. Build `01b8b89` giữ tên nháp trong input đã khóa và không có request ghi. Profile đọc cùng một state nháp ở hai chế độ. Khi thoát chỉnh sửa, trường nay hiển thị tên từ phiên đã tải và xóa lỗi của lần lưu trước. Ca `profile-name-cancel-validation-and-persistence` kiểm Hủy, lỗi chữ số và lưu tên tiếng Việt, rồi refresh để đối chiếu PostgreSQL.

## BL-298 — Thông báo lưu địa chỉ Shop mô tả sai nguồn xác minh và tình trạng hàng đợi (P3)

Trên build Commercial `01b8b89`, Seller lưu hồ sơ Shop bằng trình duyệt với API và PostgreSQL TEST. Ca có nguồn xác minh `ADMIN` nhận thông báo VIETMAP. Ca không có tọa độ nhận thông báo đã chuyển vào hàng đợi Admin, dù API hàng đợi bỏ qua địa chỉ thiếu fingerprint. Kỳ vọng là hiển thị đúng nguồn do API trả và nêu rõ việc thiếu dữ liệu vị trí.

Form trước đây chỉ đọc cờ `routing_verified` và gắn một nguồn cố định cho nhánh đã xác minh. Bản sửa dùng nguồn xác minh từ phản hồi và chỉ mô tả tình trạng dữ liệu cho Shop chưa xác minh. Hồi quy xác nhận cả hai ca thất bại với bản gốc rồi đạt sau sửa, lần lượt trên Chrome và Edge ở các viewport 320, 360, 390, 768, 1024 và 1440 px. Fixture kiểm cả tên Shop đã lưu trong PostgreSQL. [Mã kiểm thử](frontend/e2e/professor-seller-actions.mjs)

## BL-300 — Thẻ sản phẩm che nút phân trang tìm kiếm (P2)

Chrome và Edge ở 320 px, tìm từ khóa khớp 26 sản phẩm trên PostgreSQL TEST. Mong đợi nút Trang sau mở trang 2. Trace Playwright ghi link phủ thẻ sản phẩm chặn click trong cả hai trình duyệt. Thanh phân trang dùng chung `searchTips` với đoạn giới thiệu, gồm lề trên âm làm thanh nằm đè lên hàng sản phẩm. Thêm khoảng cách dương riêng cho thanh phân trang. `guest-catalog-pagination-and-route-state` kiểm click thật, hai chiều và sau refresh, đồng thời kiểm điểm click ở sáu viewport.

## BL-301 — Thông báo đã lưu quản trị tài khoản bị xóa trong lần tải lại chi tiết (P3)

Admin fixture lọc tài khoản, sửa tên và xác nhận bằng mật khẩu. POST trả thành công, tên và một nhật ký đã ghi trong PostgreSQL, nhưng thông báo xác nhận không hiển thị trên Chrome. Hàm mở lại chi tiết xóa thông báo đã đặt ngay trước đó. Đặt xác nhận sau khi chi tiết tải lại. Hồi quy kiểm xác nhận hiển thị, tên sau refresh và đúng một dòng audit. Phạm vi kiểm chỉ áp dụng cho thao tác cập nhật người dùng TEST.
## BL-302 — Tìm kiếm ngữ nghĩa chờ vô hạn khi phản hồi treo (P2)

Chrome build `116126d` trên loopback giữ POST tìm ngữ nghĩa với tài khoản Customer tổng hợp. Sau 25 giây mô phỏng, nút còn bận và thông báo thử lại không xuất hiện. Search chờ request không có thời hạn. Yêu cầu xếp hạng danh mục nay kết thúc sau 20 giây, tiếp tục hiển thị kết quả từ khóa và cho phép gọi lại. Ca RED/GREEN `semantic-timeout-keeps-keyword-results-and-enables-retry` kiểm nút, trạng thái fallback và số lần gọi. Luồng trò chuyện AI giữ hợp đồng cũ.

## BL-303 — Phản hồi ngữ nghĩa cũ ghi đè từ khóa đang xem (P2)

Ở trang 2 của truy vấn A, người dùng gửi tìm kiếm ngữ nghĩa rồi chuyển sang B. Phản hồi A được thả sau khi URL đã ở B. Build `116126d` quay lại A vì callback dùng tham số cũ. Search nay hủy yêu cầu khi bộ tham số URL đổi, bỏ qua phản hồi hết hiệu lực và giải phóng nút. Ca `late-semantic-response-cannot-restore-previous-query-or-page` kiểm giữ truy vấn và số trang hiện hành.

## BL-304 — Seller và Driver thiếu đường mở hộp thông báo Admin (P2)

Trên FastAPI và PostgreSQL TEST, Admin gửi thông báo tới hai vai trò và API trả đúng bản ghi. Chrome và Edge vẫn từ chối `/settings` với hai vai trò và chuông thiếu liên kết tới hộp nhận. Commercial nay cho hai vai trò mở hộp nhận riêng qua mục chuông và route đã có. Giao diện Settings của Customer giữ quyền hiện hành. Kiểm Admin bị từ chối, Guest chuyển đăng nhập, nhận đúng vai trò và đọc lại sau refresh bằng fixture.

## BL-305 — Hộp thông báo giữ lỗi sau khi đánh dấu đã đọc thành công qua retry (P3)

FastAPI ghi đã đọc rồi test làm mất phản hồi. Lần bấm kế trả thành công và giữ nguyên timestamp, nhưng Chrome và Edge còn hiện lỗi trước đó. Hộp nay xóa lỗi cũ khi bắt đầu thử lại và hiện lỗi của lần mới nếu cần. Ca Browser kiểm thông báo đã đọc, không còn alert và dữ liệu còn sau refresh.

## BL-306 — Checkout báo sai nguồn xác minh điểm giao (P3)

Chrome mở Checkout và Customer xác nhận điểm giao đã ghim. POST proof và PUT địa chỉ đều trả 200, PostgreSQL lưu `OWNER_CONFIRMED`, số Order bằng 0. Màn hình `116126d` báo VIETMAP tự xác minh. Nguyên nhân là frontend chỉ xét cờ đã xác minh. Bản sửa dùng nguồn do backend trả, tách rõ Admin, chủ địa chỉ và VIETMAP. Khi chưa có proof hoặc cần Admin rà soát, hiển thị theo dữ liệu nhận được. Ca browser `checkout-owner-verification-message-matches-saved-source` đối chiếu thông báo, SQL và trạng thái sau tải lại.
## BL-307 — Hộp thông báo không phục hồi trong trang khi GET đầu bị treo (P2)

Admin tạo thông báo thật trên PostgreSQL TEST. Chrome build `424c907` giữ GET đầu của Driver. Sau 25 giây mô phỏng, hộp vẫn ở trạng thái đang tải, không có lỗi hay nút thử lại. GET hộp nhận nay có hạn 15 giây và cho thử lại trang hiện tại. Lỗi tải danh sách tách khỏi lỗi đánh dấu đọc. Ca hồi quy giữ một GET trước backend, bỏ lỗi khi bấm Thử lại và nhận đúng nội dung đã lưu.

## BL-308 — Thẻ sản phẩm che nút phân trang của Shop (P2)

Chrome mở Shop có 28 sản phẩm công khai trên PostgreSQL TEST. Nút Trang sau hiện và enabled ở 320 px, nhưng link phủ thẻ sản phẩm nhận click vì thanh phân trang dùng lề trên âm của đoạn gợi ý tìm kiếm. Shop nay dùng khoảng cách dương từ kiểu phân trang danh mục đã có. Ca `shop-pagination-travel-and-hidden-storefront` kiểm qua lại hai trang, giữ trang sau tải lại, 404 cho Shop bị ẩn và điều hướng về danh sách Shop.

## BL-309 — Trang payOS thiếu thời hạn và giữ QR qua thời hạn ở tab mở (P2)

API nay trả thời hạn hiệu lực khi link còn thanh toán được. Trang thanh toán hiển thị giờ Việt Nam, giữ số tiền trong phần trạng thái và ẩn QR cùng link sau thời hạn tại tab đang mở. Kết quả `PAID` vẫn đến từ kết quả đối soát backend. Hợp đồng trạng thái đã hết hạn và đã thanh toán giữ phản hồi không có link. [API](backend/app/services/payos_orders.py) · [Trang thanh toán](frontend/src/pages/PaymentResult.jsx) · [Ca đối soát](backend/tests/test_carrier_voucher_stack_pg.py)

## BL-310 — Checkout chưa thông báo trước ngưỡng payOS cấu hình cao hơn 1.000 VND (P3)

Báo giá đã trả ngưỡng hiệu lực. Checkout nội thành và giao qua hãng nay hiển thị ngưỡng cao hơn của payOS trước khi tạo đơn, kể cả khi tổng tiền không cần điều chỉnh voucher. [Kiểm thử thông báo](frontend/test/minimumOrderPayable.test.js)

## BL-311 — Tổ hợp voucher cước nội thành với payOS còn thiếu luồng quyết toán trả trước (P1, sửa trên TEST)

Checkout nội thành hỗ trợ payOS khi đủ điều kiện. Hợp đồng voucher cước nội thành hiện gắn với allocation, dòng tiền Driver và bằng chứng nộp COD. Router, frontend và các ràng buộc SQL cùng giới hạn tổ hợp này ở COD. Bản sửa Commercial TEST thêm chính sách phát hành riêng cho payOS. Mã COD đã phát hành giữ điều khoản. Bằng chứng quyết toán trả trước liên kết receipt, số tiền cước, quyền lợi Driver và chuyển động ví Seller. PostgreSQL kiểm voucher toàn phần và một phần của hai nguồn, đảo tài trợ, MIS và đường hủy/hết hạn. Release và provider thật còn chờ. [Checkout](backend/app/api/routes.py) · [Đối soát COD nội thành](backend/app/services/local_shipping_remittance.py)

## BL-312 — Cấu hình COD có guard của LIVE từ chối khởi động đồng thời với payOS (P1, sửa TEST-only qua isolated pilot guard)

Đối chiếu source `b8c0d7c` và `dcf9a65`, yêu cầu COD đang dùng phụ thuộc operational guard, còn chính guard này chặn khởi động khi bật tạo link hoặc đối soát payOS. Public storefront báo guard có hiệu lực. Bản sửa TEST-only hoàn thiện cô lập pilot trong khi `commercial_operational_guard_enabled=true`: (1) `config.py` bắt buộc `commercial_data_mode='TEST'`, `commercial_cod_after_order_id`, exact `2.000 VND`, allowlist customer + SKU và khóa tắt `public_payos`/`payout`/`wallet_funding`/`seller_funding`; (2) `ProductionWritePolicy` chỉ mở đúng tuyến webhook và `create_link`/`reconcile` cho đơn pilot hợp lệ; (3) `payos_routes.py` chặn mọi callback non-pilot/funding trước khi ghi DB (`require_finance_closed()`); (4) `payos_orders.py` khóa suất pilot nguyên tử bằng `pg_advisory_xact_lock(414914059, 2000)`, kiểm `payment.amount == 2000`, giữ suất đã tiêu thụ kể cả khi đơn hủy/hết hạn, và cho phép `_cancel_locked_order` đóng đơn pilot chưa thanh toán; (5) kiểm sớm SKU và suất pilot ngay tại `delivery_quote`, `order_quote` và `checkout`. **Còn mở trước LIVE:** chưa chạy E2E Chrome/Edge thực tế qua guard trên PG16 và chưa thiết kế/duyệt phạm vi LIVE. [Cấu hình](backend/app/config.py) · [Middleware](backend/app/production_policy.py) · [Kiểm thử](backend/tests/test_bl312_isolated_pilot_guard.py)

## BL-313 — Quyền lợi Driver trả trước dùng đơn vị lẻ trên Order áp dụng VND nguyên (P2)

Trên FastAPI và PostgreSQL Commercial TEST, Customer tạo đơn payOS nội thành 509.003 VND với cước 9.003 VND. Sau webhook mô phỏng hợp lệ, Driver nhận, lấy hàng và xác nhận giao bằng OTP cùng chứng từ. Driver earning ở tỷ lệ 80% lưu 7.202,40 VND, phần còn lại là 1.800,60 VND. Nhánh không có voucher dùng cách làm tròn lịch sử cho mọi đơn. Đơn Commercial PAYOS đã ghi `money_version=1` nay dùng `ROUND_HALF_UP` theo VND nguyên. Fixture đối chiếu 7.202 VND trên earning và một credit ví, phần còn lại 1.801 VND, quyết toán Seller giữ tiền tại nền tảng, MIS và không có sự kiện thu/nộp COD. Cách làm tròn lịch sử và điều kiện Shipping Financial Closure COD giữ nguyên. [Kiểm thử](backend/tests/test_prepaid_driver_payos_pg.py)

## BL-314 — Hoàn cước trả trước cần bằng chứng và giữ quyền lợi Driver (P1, sửa trên TEST)

Review riêng xác nhận cấu hình nhiều Admin có đường áp dụng hoàn thiếu chứng từ chuyển khoản, và kiểm đảo tài trợ chưa cộng phần cước đã hoàn. Chính sách payOS nội thành mới yêu cầu mô hình một Admin. Hoàn có dòng tiền chỉ nhả reservation sau khi áp dụng kèm chứng từ. Quyết định đảo tài trợ thuần khi khách không được hoàn tiền cần phê duyệt, dùng sổ điều chỉnh và giữ credit Driver đã ghi. Ca giao thất bại yêu cầu kiểm hàng trả về. [Kiểm thử](backend/tests/test_prepaid_driver_payos_pg.py) · [Đối soát](backend/app/services/local_shipping_remittance.py)

## BL-315 — Lỗi hoàn cước sau đảo tài trợ mô tả nhầm thao tác (P2, sửa trên TEST)

Cước khách trả 7.003 VND, quyền lợi Driver 7.202 VND. Sau khi đảo 1.000 VND từ 2.000 VND tài trợ ban đầu, còn 1.000 VND nguồn tài trợ. Có thể hoàn tối đa 801 VND theo nguồn hiện có. Hoàn 802 VND thiếu 1 VND. Hoàn hết 7.003 VND thiếu 6.202 VND. Dùng cùng phép tính cho tài trợ Platform và Seller. Credit hoàn tài trợ Seller đã ghi, biên nhận Customer, quyền lợi Driver và quyết toán Seller có hồ sơ riêng.

Lỗi API 409 nay nêu thiếu tài trợ và hướng dẫn đối chiếu hồ sơ rồi xác nhận nguồn bù với Owner. Form Admin giữ dữ liệu khi API chặn. TEST PostgreSQL kiểm mốc 801/802, phân quyền, hai yêu cầu 401 VND đồng thời, replay, từ chối hồ sơ giữ chỗ và chứng minh các bút toán đã ghi giữ nguyên. Nguồn bù khi hoàn vượt mức vẫn cần quyết định nghiệp vụ. [Kiểm thử](backend/tests/test_prepaid_driver_payos_pg.py)

## BL-316 — Hosted CI cho candidate không thuộc danh sách nhánh chạy thiếu cổng (P1, sửa cấu hình cục bộ)

Trigger push giữ phạm vi cũ. Chế độ full certification do Owner chọn thủ công, kiểm SHA đầy đủ và chạy các cổng bắt buộc gồm hồi quy, PostgreSQL, browser, Docker/OCI, dependency và OS trước khi seal. Publication và pull lại theo digest chỉ chạy với lựa chọn publish đã được duyệt. PostgreSQL tổng hợp kết quả theo test ID và chặn khi thiếu bằng chứng. Còn các node browser/bridge chưa có cách chạy trên runner chuẩn, độ mới cơ sở dữ liệu Go, xác nhận ngân sách artifact và hosted run trên đúng SHA. [Workflow](.github/workflows/checkout-address-release-regression.yml)

## BL-317 — Chưa có bằng chứng đóng hồ sơ payOS nội thành khi ngân hàng chưa rõ kết quả (P1, sửa TEST — đã hoàn thiện chứng từ bất biến)

Đã tái sử dụng nguyên state machine `external_refund_workflow.execution_state()` (`APPROVED → PROCESSING → UNKNOWN → FAILED_VERIFIED → REJECTED`) và cơ chế lưu chứng từ ảnh bất biến (`_validated_photo` + `os.link` write-once) hiện có cho hoàn tiền mặt `local_payos`. `FAILED_VERIFIED` bắt buộc `reason='NOT_EXECUTED'`, ảnh chứng từ ngân hàng, `movement_ref`, và `verified_amount == goods + freight`; flush `SellerFinanceEvent` + DB trigger `^failed-proof:[0-9a-f]{64}$` trước khi ghi file, bỏ wall-clock khỏi bytes đối chiếu để tránh khóa cứng retry, so khớp cả `movement_ref` khi replay và mở endpoint đọc kiểm SHA-256 `GET /admin/finance/reconciliation/{case_id}/failed-evidence`. Không chấp nhận `evidence_ref` tùy ý. **Còn mở trước tiền thật:** chưa diễn tập/chứng nhận trên dữ liệu ngân hàng thật và chưa chạy E2E UI Admin. [Quyết định Admin](backend/app/api/seller_finance.py) · [Migration trigger](backend/migrations/20261221_local_payos_refund_execution_test.up.sql)

## BL-318 — Kiểm Browser giỏ hàng đọc snapshot trong lúc tải lại (P3, sửa test TEST)

Ca Customer đặt các dòng qua hãng xác nhận chỉ gửi một POST và giữ dòng giao nội thành. Khi quay về giỏ ngay sau commit, test đếm bốn dòng snapshot cũ trước khi GET giỏ hoàn tất. Giao diện hiện thông báo tải và khóa bước checkout trong thời gian này. Test nay đợi thông báo tải biến mất rồi giữ đúng kiểm tra một dòng còn lại và bước vào checkout nội thành. Kiểm lại trên Chrome, HTTP thật và PostgreSQL 16 cô lập. [Ca Browser](frontend/e2e/external-mixed-real.mjs)

## BL-319 — Pilot payOS có thể điều chỉnh voucher theo ngưỡng QR và báo sai khả năng tạo link (P2, sửa TEST)

Khi pilot riêng có cùng sàn QR đã xác nhận và trần, voucher chỉ dùng ngưỡng đơn chung khi tính giảm. Sau khi áp dụng đúng điều khoản, checkout chỉ chấp nhận đúng số tiền pilot. Báo giá đầu có thể trả số tiền tham khảo để khách chọn ưu đãi, phương thức khác hợp lệ hoặc quay lại giỏ. Báo giá này chưa cấp token nếu giá trị chưa đạt. API tạo link và màn trạng thái kiểm cùng số tiền. Giữ nguyên giá, phương thức đã chọn và bằng chứng các link cũ. [Ngưỡng](backend/app/services/minimum_order_payable.py) · [Kiểm thử](backend/tests/test_minimum_order_payable_pg.py)

## BL-320 — Hoàn cước trả trước chưa xác định bên chịu phần thiếu trước khi đảo tài trợ (P1, chặn an toàn / chờ hạ tầng quỹ Platform)

Review độc lập trên SHA db8d015 tái hiện ở hàm kiểm tài trợ rằng yêu cầu hoàn toàn bộ cước 7.003 VND có thể qua kiểm khi chưa đảo tài trợ, dù phần còn lại chỉ cho phép giữ đủ cước Driver tới mức hoàn 1.801 VND. Ca hoàn toàn bộ thiếu 5.202 VND. Nếu đã đảo 1.000 VND thì giới hạn 801/802 giữ đúng và thiếu 6.202 VND nếu hoàn toàn bộ.

Bản sửa trên TEST tính chính xác `shortfall_vnd` khi có yêu cầu hoàn cước (`requested_freight_refund > 0`) trên kiện `DELIVERED` trả trước: chặn `409 PAYOS_FREIGHT_REFUND_FUNDING_CONFLICT` kèm `shortfall_vnd`, `driver_entitlement_vnd`, `retained_freight_vnd`, `retained_subsidy_vnd`, `compensation_status='REQUIRES_OWNER_FUNDING_SOURCE'` và `platform_ledger_available=False`. Oracle PostgreSQL xác minh: trước đảo `1.801` được phép, `1.802` chặn (`shortfall_vnd=1`), `7.003` chặn (`shortfall_vnd=5.202`); sau đảo `1.000`, `801` được phép, `802` chặn (`shortfall_vnd=1`), `7.003` chặn (`shortfall_vnd=6.202`); hai yêu cầu `401` đồng thời chỉ một `201`, một `409`. Yêu cầu đảo tài trợ thuần (`freight=0`) giữ thông báo 409 riêng.

**Blocker kiến trúc còn mở:** Schema hiện tại chưa có bảng quỹ/số dư tài trợ Platform (`platform_ledger_available=False`) để ghi giữ chỗ và đối soát quỹ Platform thật. Theo nguyên tắc không tạo số dư hoặc công nợ giả, chưa triển khai ghi sổ FinancialCase bù hoàn tự động cho Platform-funded / Shared-funded / Seller-funded trước khi có schema ledger được Owner phê duyệt riêng. Hồ sơ chuyển tiền chưa rõ kết quả ngân hàng tiếp tục giữ reservation, chờ đối soát và không retry (xem BL-317). [Đối soát](backend/app/services/local_shipping_remittance.py) · [Kiểm thử](backend/tests/test_prepaid_driver_payos_pg.py)

## BL-321 — Bộ chọn voucher cước nội thành payOS thiếu cờ capability và ràng buộc phương thức ở bước preview/hold (P1, sửa TEST)

`MixedCheckout.jsx` chưa truyền `local_shipping_payos_vouchers_enabled`, `ShippingVoucherPreview.jsx` lọc cứng `COD`, và `shipping_voucher_preview.py` chưa ràng buộc `payment_method` trong HMAC proof cũng như chưa kiểm tương thích phương thức ở bước preview/hold.

Bản sửa: (1) gắn `payment_method` (`COD`/`PAYOS`) vào chữ ký HMAC v2 (`shipping-voucher-preview-local-v2`), binding hash của hold và response `preview()`; (2) chặn cross-method (`422`), tước/đổi phương thức (`409`), chặn proof `payment_method=None` cho voucher `PAYOS` (`422`, xử lý P2-1), và chỉ phát hành proof nội thành cho `payment_method in (None, 'COD', 'PAYOS')` (xử lý P2-2); (3) `MixedCheckout.jsx` dùng chung `holdGroupAllowed` và `activeShippingHold` cho cả `freightSavings` và `shippingShare`; (4) `ShippingVoucherPreview.jsx` và `VoucherOfferTerms.jsx` hiển thị rõ phương thức áp dụng, thông báo khi cờ payOS tắt và vô hiệu hóa preview ngay khi đổi phương thức. Không thay đổi điều khoản voucher COD cũ. [Preview backend](backend/app/services/shipping_voucher_preview.py) · [Checkout UI](frontend/src/components/MixedCheckout.jsx) · [Bộ chọn voucher](frontend/src/components/ShippingVoucherPreview.jsx) · [Kiểm thử](backend/tests/test_local_shipping_voucher_finance.py)

### Hồi quy lỗi E2E tại e23ac82

- **BL-312, P1.** Checkout, ORM, hàm giữ điểm và ghi attempt từng dùng điều kiện đóng COD hoặc tài chính ở các bước khác nhau. Bản sửa chỉ cấp phạm vi giao dịch cho đúng Order thuộc pilot TEST có dữ liệu PostgreSQL và provenance hợp lệ. Khóa advisory ở mức giao dịch và điều kiện trước commit kiểm một kiện, số tiền 2.000 VND, allowlist và watermark. Kho, link, receipt và truy xuất cùng idempotency key giữ phạm vi Order. Guard vận hành tiếp tục bật. Transport payOS mặc định từ chối chế độ này, chỉ fixture tiêm provider simulator. [Kiểm thử PG16](backend/tests/test_bl312_guarded_payos_pg.py)
- **BL-317, P1/P2.** UI Admin nay dùng capability hoàn payOS nội thành, kiểm trạng thái và bằng chứng đã xác minh. Ảnh và metadata lưu chung một tệp bất biến, digest trong event. Ghi vào tệp tạm cùng thư mục, fsync và publish một lần trước DB commit. Sau lỗi commit phải rollback rồi giữ khóa Order và đọc lại event đã commit trước khi dọn tệp. Quyết định người có quyền tiếp theo cũng là điểm đối soát tệp còn lại sau process crash. Reader hỗ trợ định dạng e23ac82. Khi rollback về image cũ cần kiểm tra khả năng đọc chứng từ mới và bảo toàn file trước khi đổi cặp image. [Định dạng chứng từ](backend/app/services/refund_failure_proof.py) · [Kiểm thử hoàn cước](backend/tests/test_prepaid_driver_payos_pg.py)
- **BL-321, P2.** Preview từng kiểm tender trên Shop ngoài phạm vi. Hệ thống nay xác thực proof và nhóm, lọc eligibility và tender trước khi định giá, rồi đối chiếu số tiền đã xác nhận với các nhóm được cấp voucher. Hold mới chỉ ràng buộc nhóm được cấp, còn replay nguyên dạng của hold cũ tiếp tục đọc được. [Kiểm thử PG16](backend/tests/test_shipping_voucher_mixed_tender_pg.py)
- **BL-321, P2, Browser.** Khi mở hai nhóm nội thành, Chrome gộp nút radio dịch vụ vận chuyển vì cả hai nhóm cùng tên và cùng DOM owner. Nhóm thứ hai không giữ được lựa chọn tiêu chuẩn. Dùng tên radio theo phạm vi nhóm như bộ chọn phương thức thanh toán hiện có. [Checkout](frontend/src/pages/Checkout.jsx)


## BL-322 — Pilot payOS thật thiếu quyền ghi tách biệt dưới operational guard (P1, bản sửa mặc định đóng)

Hồ sơ vận hành ngày 30/11 ghi 66.200 VND và một receipt đã áp dụng. Guard trên LIVE b8c0d7c giới hạn luồng ghi tài chính, từ chối cấu hình payOS cùng guarded COD và trả 503 cho webhook bị chặn. BL-312 giải quyết việc tách luồng trên TEST với provider simulator. Chế độ đó giữ kiểm tra provenance TEST và điều kiện đóng transport thật. [Hồ sơ vận hành](docs/FINAL_RELEASE_OPERATIONS_2026-11-30.md)

Cấu hình pilot LIVE riêng yêu cầu đúng một Customer Owner và một SKU, tổng 2.000 VND theo giá và cước có thẩm quyền. Giữ guard và COD. Registry PostgreSQL ghi một suất bất biến cùng Order và watermark, trong cùng transaction với checkout. Attempt được commit trước một lần gọi nhà cung cấp. Sau mất phản hồi, tra cứu hoặc đối soát attempt đã lưu. Quyền nhận webhook và quyền đối soát Admin có step-up hoạt động riêng sau khi khóa phát hành. Suất vẫn bị giữ sau hủy hoặc hết hạn. Giao dịch lịch sử và các luồng ví, payout, seller funding, hoàn cước giữ rào hiện hành. [Chính sách pilot](backend/app/services/limited_payos.py) · [Ca hồi quy](backend/tests/test_limited_live_payos_pg.py)

Cước nội thành hiện có bắt đầu từ 7.200 VND ở lựa chọn tiêu chuẩn và 12.000 VND ở lựa chọn nhanh. Với cước này, một đơn nội thành 2.000 VND không khả thi. Ca thành công sử dụng báo giá tổng hợp có ghi dấu trong fixture TEST. Pilot tiền thật cần Owner xác nhận một phương án giao nhận hiện hữu hoặc phê duyệt chính sách riêng và nghiệm thu trước khi thu. Rollback chỉ dùng runtime tương thích, giữ Order, attempt, receipt và đối soát các sự kiện mới hơn checkpoint. [Cước](backend/app/services/delivery_tariff_service.py) · [Runbook](docs/DEPLOYMENT_RUNBOOK.md#pilot-payos-giới-hạn-trên-aifloweridvn)


## BL-323 — Pilot payOS đóng cứng tổng 2.000 VND (P1, sửa cục bộ)

Giới hạn cũ so sánh đơn với 2.000 VND trong config, checkout và registry. Mức này là ngưỡng tối thiểu của payOS. Pilot mới nhận báo giá Owner duyệt, gồm một Customer, một Shop/SKU, số lượng một, địa chỉ, dịch vụ, ngày/khung giờ, tiền hàng, cước, tổng VND và hạn. Checkout tính lại và khóa báo giá trước khi tiêu thụ suất. Trước link đầu tiên, Backend kiểm lại tồn đã giữ, giá, cước và điều kiện tuyến. Khi số tiền hoặc điều kiện thay đổi, cấp link dừng. Suất đã dùng, khoản thu và số tiền bất biến tiếp tục dùng cho webhook, đối soát và kiểm toán. [Migration](backend/migrations/20261223_limited_live_payos_approval.up.sql) · [Kiểm thử](backend/tests/test_limited_live_payos_pg.py)

## BL-324 — Lưu địa chỉ Shop chưa tạo xác nhận trong guarded Checkout (P1, sửa cục bộ)

Luồng cũ lưu thông tin Shop dù thiếu bằng chứng khớp với ghim. Checkout dùng bản xác nhận cùng phiên bản nên báo chờ xác minh. Seller nay xác nhận địa chỉ chính thức trong modal và Backend lưu qua bản xác nhận hiện có. Khóa 168 giờ dùng thời gian PostgreSQL, giữ nguyên hạn khi gửi lại và chặn cập nhật trước hạn. Đơn mới gắn địa chỉ và tọa độ với phiên bản đã chốt. Đơn cũ còn giao mà thiếu snapshot giữ nguyên điểm lấy cho đến khi xử lý xong. Dữ liệu lịch sử và cờ rủi ro Admin được duy trì. [Backend](backend/app/services/seller_pickup.py) · [Frontend](frontend/src/pages/SellerDashboard.jsx) · [Migration](backend/migrations/20261224_seller_verified_pickup.up.sql)


## BL-325 — Hồi quy tính tuyến Driver với dữ liệu kiện không gắn ORM (P2, sửa cục bộ)

Bản đầu đọc thuộc tính tọa độ trên model Delivery và làm bảy ca tính tuyến, giữ SLA và phân công thất bại khi đầu vào là đối tượng tuyến đơn giản. Hàm chiếu địa chỉ dùng snapshot hoặc hồ sơ legacy cho Delivery có lưu trữ và đọc tọa độ Shop từ dữ liệu tuyến thông thường khi không có bản ghi cần tra. Các kỳ vọng ETA và giới hạn chuyến giữ nguyên. [Driver](backend/app/services/driver_service.py) · [Ca hồi quy](backend/tests/test_dispatch_sla.py)


## BL-326 — Checkbox bị áp kích thước của ô nhập trong modal Seller (P3, sửa cục bộ)

Ảnh TEST cho thấy checkbox xác nhận địa chỉ nhận viền rộng từ CSS biểu mẫu. Các luồng dùng checkbox HTML nay dùng cùng kích thước, trạng thái chưa chọn, đã chọn, chọn một phần, vô hiệu hóa và focus bàn phím. Các xác nhận quan trọng đặt ô chọn cạnh nội dung và cho phép bấm cả vùng nhãn. Giữ ngữ nghĩa, yêu cầu bắt buộc, quyền và hành vi gửi form hiện có. [Kiểu dùng chung](frontend/src/checkbox.css)


## BL-327 — Checkout từ chối tuyến giao ngắn của SKU 9 (P1, sửa cục bộ)

LIVE xác minh điểm nhận và trả tuyến VIETMAP 0,22 km. Hàm cước làm tròn về 0 rồi báo không có phí. Quyết định của Owner áp dụng bậc cước 1 km cho tuyến hợp lệ có quãng đường tính cước dưới bậc thấp nhất. Với tuyến cùng điểm đã xác minh, adapter tạo tuyến 0 km không gọi API mạng. Provider trả 0 giữa hai điểm khác nhau hoặc trả lỗi vẫn bị chặn. Bán kính dùng số gốc, ETA dùng thời gian tuyến và snapshot, biểu phí, công thức ví Driver giữ hợp đồng hiện có. [Cước](backend/app/services/delivery_tariff_service.py) · [VIETMAP](backend/app/services/vietmap_road_distance.py) · [Kiểm thử](backend/tests/test_limited_live_payos_pg.py)
