# Audit nghiệp vụ AI FLOWER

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


## W07 CI — Independent review remediation (LOCAL/TEST, 06/12/2026)

Theo các mã CI-01 đến CI-06 do Owner cung cấp; không cấp lại mã BL đã dùng ở nhánh khác.

- CI-01 · P1 · Gate nhận runtime/bindings thuộc image khác inventory. Đã tái hiện trước sửa và bổ sung kiểm daemon/exported config/ordered DiffIDs/archive bytes/context.
- CI-02 · P1 · Go inventory không liên quan vẫn đủ điều kiện. Đã ràng buộc Caddy binary trích từ image, graph/checksum/build-info/toolchain/scanner/DB.
- CI-03 · P1 · Thiếu OS exit và tái dùng scan trước publish có thể qua post-pull. Đã tách receipt/thư mục từng phase, kiểm đủ exit/report/freshness và registry digest.
- CI-04 · P1/P3 · Chưa thực thi đầy đủ image-config/Dockerfile checks. Gate đã sửa; image release BLOCKED do Backend root DS-0002 HIGH và hai image thiếu HEALTHCHECK DS-0026 LOW. Không miễn trừ.
- CI-05 · P1 · Runtime proof thiếu kiểm soát bắt buộc và safety assert có thể bị tắt bởi Python -O. Đã yêu cầu đủ trường và dùng kiểm tra explicit.
- CI-06 · P2 · Review phát hiện raw failure artifact có thể lộ config, chẩn đoán lỗi sớm thiếu stage và attempt JSON ghi dở. Đã có sanitized outcome-only diagnostic, atomic replace và regression.

Bằng chứng trước/sau, 50 unittest thường/-O/Linux, Docker P2/runtime, Go 162 module, lint và review độc lập: [W07 CI remediation](docs/W07_CI_INDEPENDENT_REVIEW_REMEDIATION.md). Chưa chạy hosted CI/GHCR. Không đổi LIVE hoặc dữ liệu nghiệp vụ. Các finding runtime giữ BLOCKED chờ Owner duyệt xử lý.


## W07 CI-04 — Runtime hardening (LOCAL/TEST)

- CI04-R01 · P1 · Commercial build context lacked the P2 manifest/SQL and the new health probe. Reproduced Docker COPY failure; added an explicit 40-SQL allowlist (28 P2 + 12 bootstrap), excluding W02–W05 overlays. SQL contents unchanged.
- CI04-R02 · P2 · First local Frontend health probe followed redirects before rejecting the final response. Reproduced 15 requests to a synthetic redirect target while exit=1. Replaced wget with one bounded numeric-loopback HTTP/1.0 request; regression requires zero redirect-target requests.
- CI04-R03 · P2 · A rollback filesystem probe using rglob could silently skip unreadable directories and report a vacuous success. Replaced enumeration with exact snapshot file paths and retained UID/mode evidence. Old root image under cap-drop ALL cannot read UID10001 private media; this remains an operational rollback constraint.
- CI04-R04 · P2 · CI04 proof initially accepted incomplete matrices. It now binds health timing/status/body-related failures, actual default Caddy 8080, PID1 port 8081, legacy directory/file metadata, exact rollback URI/config/revision and Owner compatibility gates. Missing/swapped proof fields fail closed.
- CI04-R05 · P3 · Windows autocrlf could break the directly executed Frontend shell probe. Added a narrow LF attribute. No broad line-ending rewrite.
- CI04-R06 · P1 · A non-exec shell retained PORT=8080 while Caddy used 8081; the PID1-based probe falsely accepted a healthy maintenance listener with a dead application listener. Reproduced exit=0 on the prior image. The probe now reads the sole Caddy executable's environment, rejects duplicate/invalid PORT and proc-read failures, preserves NUL record boundaries, and verifies process identity before/after the request. Real-Caddy negative/positive fixtures cover hold-only, wrapped app and an unrelated multiline environment value. Previous image certification is superseded.
- CI04-R07 · P2 · Raw netcat input reached EOF before a proxied health response, causing Caddy HTTP499 and a false unhealthy result. The same endpoint returned HTTP200 using a normal HTTP client. A private FIFO now keeps the send side open until the bounded response completes. The real Caddy reverse-proxy matrix is the regression; no health expectation was weakened.
- CI04-R08 · P2 · Independent review reproduced Backend liveness accepting complete JSON in an incomplete HTTP frame (Content-Length99, body15 bytes). The new regression failed before the fix. Both probes now require bounded, complete HTTP framing; Backend rejects absent/duplicate length, encoding headers, invalid/oversized length and short bodies. Actual socket fixtures include valid JSON with inflated length, independently from malformed JSON.

Owner authorized runtime changes from d90fba0. Backend now defaults to UID/GID10001 with private writable home/media directories; application, migrations and CA remain root-owned/readable. Liveness uses /health, independent of readiness and database availability. No startup chown, privileged container, sudo or chmod777.

Interim evidence: 57 workflow unit tests; Backend 1252 passed/17 PostgreSQL-only skips, closed separately by 38 payOS and 25 dispatch/Demo PG tests; Frontend94; four-role browser; encrypted P2 restore/up-down-up and real socket Recovery/DB-outage checks. Clean-image certification is pending; final results belong to docs/W07_CI04_RUNTIME_HARDENING.md and its external evidence manifest. No hosted CI/GHCR/LIVE action occurred.

Final runtime image source e0e9ca5af4a8f3e383f3739e57719f4bf790d582: actual-image certification PASS LOCAL (29 health cases, five volume fixtures, ten strict HTTP framing cases, P2 14/14, exact graceful exit0, fresh Trivy/config/secret/SBOM and Go source/binary). Workflow regression is 59 tests, Windows/Linux normal and optimized. Reviewed baseline Gitleaks false positives remain explicitly disclosed. Owner release approval, hosted CI/registry certification and real target ownership/rollback qualification remain open; no LIVE volume ownership change or quality exemption. See the dedicated report for full-harness final exit and warnings; TEST fixture outcomes do not certify Railway or historical financial obligations.

### CI04-R09 · P1 · Runtime timezone changed historical delivery OTP derivation

Independent Owner review identified TZ=Asia/Ho_Chi_Minh added by CI04. LOCAL immutable W07 image defaults to UTC; e0e9ca5 uses UTC+7. Four synthetic naive UTC expiration boundaries produced a 25,200-second epoch difference and OTP_KEY_MISMATCH, including pre-upgrade OTP verification. The new strict cross-image gate fails before remediation. Minimal fix removes the new TZ override, retaining existing zoneinfo and explicit Vietnam business timezone logic; no OTP algorithm, expiration, financial timestamp or historical record is edited. New mandatory proof covers legacy -> candidate -> rollback, exact expiration, UTC/VN day boundaries, delivery calendar, voucher, JWT session and financial/receipt clocks. Source/API inventory and before/after identity/security evidence belong to docs/W07_CI04_R09_TARGETED_REVIEW.md. Prior e0 image certification is superseded for release by this confirmed regression. No LIVE access or OTP regeneration.

### CI04-R10 · P3 · Timezone certification accepted malformed OTP digest

Owner review reproduced a common 64-character non-hex value across all three profiles passing the length-only check. Regression before remediation also accepted a 64-element list and uppercase digest, and raised TypeError for null/integer inputs instead of controlled rejection. Validator now requires a string and exact lowercase SHA-256 hexadecimal via fullmatch([0-9a-f]{64}); profile equality still rejects a valid-format digest swapped in one stage. Negative tests cover common malformed replacement across all profiles, short/long/newline/uppercase/null/integer/list values and individual stage swaps. No application, Docker context, runtime, SQL, financial or OTP business logic changes. Existing sealed LOCAL evidence is revalidated under the new certification code, not relabeled or rebuilt. Warning disposition and commit chain are recorded in docs/W07_CI04_R10_FINAL_NARROW_FIX.md. Canonical format/equality do not authenticate a fabricated, consistently replaced valid-format digest; no such authenticity claim is made.

## M1-R11 — Go failure diagnostics (LOCAL/TEST, hosted cause UNKNOWN)

- **R11-Q07/P2:** Owner independent review of 30bbf09/blob073d38e9595b240f837f63fd90151a7c0a52dc8b reproduced a live child/open pipes when the first or second Thread.start raised; execute retained IN_PROGRESS instead of the capture failure class. Reproduced locally with the exact Git blob and real sleeping subprocesses (fixture teardown reaped all). Popen ownership now includes reader construction/start, failure reaps the child, joins only started readers, closes unbuffered pipes, and persists CAPTURE_ERROR/FAILED with binary NOT_RUN. Added three regressions covering both start positions, construction and execute propagation. Linux110 normal/-O PASS; Windows107PASS/3POSIXskip each. Resource limits/security policy unchanged; this does not establish the historical hosted failure cause. Owner's urgent directive separately authorizes continuous CI/GHCR and safe cutover gates.

- **R11-F01/P2:** baseline shell fixture source exit42 became wrapper exit1. Helper now retains Docker CLI and observed process exits separately, plus signal/timeout/OOM/lifecycle and independent cleanup outcome. Full shell fixture after fix returns42, sourceFAILED/binaryNOT_RUN; no certified Go record.
- **R11-F02/P1 release-evidence:** historical run47631393540 uploaded only Trivy-oriented diagnostics, without raw Go exit/result. Added bounded pretty-printed JSON-stream parsing and allowlisted DIAGNOSTIC_ONLY envelope; missing/malformed/provenance/foreign-image/context data do not become zero findings. Raw stderr is private scratch, never in upload/archive tree.
- **R11-F03/P1 release-evidence:** success-only certification upload skipped on Go failure. Kept certification/archive/registry success gates intact, added always() only to the single sanitized pre-diagnostic path, with safe generation-failure exit1/fallback and cancellation/runner-loss limits. No permission or publish policy relaxation.
- **R11-Q01–Q05:** independent source review caught intermediate raw-stderr archive exposure, attach-versus-process misclassification, masked cleanup failure, stale-init finalization and overinterpreted partial report counts. Fixed and regression-tested; primary error/exit survives cleanup errors; confirmed absence requires successful exact-name empty listing, not a nonzero inspect.
- **R11-Q06/P2:** actual pinned govulncheck streams contain identical OSV advisory repeats (361 records/329 unique/32 duplicate bodies). Initial strict parser incorrectly rejected them. Before/after actual-report outputs retained; identical bodies now counted, conflicting same-ID/singleton/finding duplicates still rejected. Existing certification code and no-findings policy unchanged.
- Baseline64 workflow tests preserved. Final Linux normal/-O107 PASS each; Windows104 PASS/3 POSIX skips of107 each, with those3 executed on Linux. Actionlint/ShellCheck/syntax/diff checks, controlled exit137/OOM distinction, and real pinned source/binary Go scans passed LOCAL; no new runtime image certification. Source2/raw-history3/policy0 remain distinct; no ignore added.
- Full scope, tests, warnings, checksums and local SHA pointer: [R11 report](docs/W07_M1_R11_GO_SCAN_DIAGNOSTICS.md). Historical hosted root cause remains UNKNOWN and M1/GHCR BLOCKED. No push, CI mutation, registry publication, Railway/LIVE data operation or financial transaction.


## W07 — Official-production isolation delta (LOCAL, 07/12/2026)

IDs BL-129–BL-132 are reserved after checking W08's existing maximum BL-128.
No finding below asserts a new LIVE mutation or a completed production release.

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
