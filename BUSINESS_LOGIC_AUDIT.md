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

## Phạm vi theo dõi

- [ ] Tiền và thanh toán: đơn 0đ, biên làm tròn và phân bổ phần dư theo thuộc tính, chồng ưu đãi, thanh toán thiếu/thừa, replay và sự kiện sai thứ tự.
- [ ] Voucher và loyalty: dòng/shop/sản phẩm/RFM, tài trợ, ngân sách, quota, hết hạn, nhiều lần hoàn và điểm đã tiêu, khóa đồng thời và rollback.
- [ ] Hoàn tiền và tồn kho: nhiều shop, giới hạn theo số thực trả, reservation hết hạn, overselling, FEFO/FIFO, hàng trả/hỏng và sự kiện lặp.
- [ ] COD, hoàn ứng, công nợ, rút tiền, quyết toán và trạng thái đơn: quyền, số tiền, bằng chứng, idempotency và transaction.
- [ ] Quyền và báo cáo: IDOR, cách ly shop, session, CSV injection, doanh thu, giá vốn, lợi nhuận, RFM và MIS.
