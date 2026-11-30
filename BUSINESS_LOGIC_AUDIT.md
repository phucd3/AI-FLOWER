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

## Phạm vi theo dõi

- [ ] Tiền và thanh toán: đơn 0đ, biên làm tròn và phân bổ phần dư theo thuộc tính, chồng ưu đãi, thanh toán thiếu/thừa, replay và sự kiện sai thứ tự.
- [ ] Voucher và loyalty: dòng/shop/sản phẩm/RFM, tài trợ, ngân sách, quota, hết hạn, nhiều lần hoàn và điểm đã tiêu, khóa đồng thời và rollback.
- [ ] Hoàn tiền và tồn kho: nhiều shop, giới hạn theo số thực trả, reservation hết hạn, overselling, FEFO/FIFO, hàng trả/hỏng và sự kiện lặp.
- [ ] COD, hoàn ứng, công nợ, rút tiền, quyết toán và trạng thái đơn: quyền, số tiền, bằng chứng, idempotency và transaction.
- [ ] Quyền và báo cáo: IDOR, cách ly shop, session, CSV injection, doanh thu, giá vốn, lợi nhuận, RFM và MIS.
