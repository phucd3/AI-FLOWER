# Bằng chứng định tuyến

## Live smoke và checkout cô lập · 21/11/2026

- Backend nạp được `VIETMAP_API_KEY` từ cấu hình dotenv khi cwd là `backend`. Tiến trình shell ban đầu chưa export biến. CLI nhận key từ environment ưu tiên hoặc `--env-file` chỉ định. Không ghi key, query string hay response gốc.
- Route v4 thật tại `https://maps.vietmap.vn/api/route/v4`, `vehicle=motorcycle`, hai điểm công khai `10.7758,106.7036` → `10.7798,106.6990`. Kết quả `AVAILABLE`, **1.156 m**, **139,485 giây**, lượt đầu hoàn thành sau **216 ms**. [VIETMAP Route v4](https://maps.vietmap.vn/docs/map-api/route-version/route-v4/)
- Báo giá và checkout COD trên SQLite/ảnh dùng một lần gọi transport HTTPS thật riêng biệt. Cả hai nhận cùng 1.156 m và 139,485 giây. Phí **12.000 ₫**, ETA **3 phút**, tổng đơn thử **212.000 ₫**, từng kiện khớp số thu Payment, một dấu tiêu thụ quote, không có booking bên ngoài. Hồ sơ điểm công khai phục vụ test, độc lập với danh sách địa chỉ vận hành.
- Timeout được chèn có kiểm soát qua transport ở cả báo giá và checkout. Hai lượt thử trên từng thao tác rồi báo giá ineligible, phí rỗng và không phát token. Checkout trả 503 `ROUTING_TIMEOUT`, không có đơn. Hành trình thành công sau đó vẫn revalidate và tiêu thụ cùng quote một lần. Nhánh không dùng profile xe máy được gắn kiểm tra thất bại để chứng minh không rơi về khoảng cách thay thế.
- Timeout, 401, 423, 429, quota JSON `OVER_DAILY_LIMIT`, `ZERO_RESULTS` và schema lỗi kiểm bằng regression. Phân biệt 401 `ROUTING_AUTH_FAILED` với quota ngày `ROUTING_DAILY_QUOTA_EXCEEDED` và 423 `ROUTING_QUOTA_OR_ACCESS_LIMIT`. Rate limit/quota không tự retry ngay. Timeout và 5xx retry giới hạn. Chưa đo quota tài khoản thực hoặc chủ động làm cạn quota. [Lỗi VIETMAP](https://maps.vietmap.vn/docs/map-api/errors/)
- **Phạm vi nghiệm thu** · Đạt smoke live một tuyến và tích hợp luồng thu phí COD trên dữ liệu cô lập. Cần đối chiếu nhiều tuyến và thời gian thực địa, chính sách quota, staging TLS, quyền vận hành và phê duyệt trước khi mở production.

### Cấu hình runtime

- Bắt buộc khi bật trên môi trường được duyệt · `ROAD_DISTANCE_PROVIDER=vietmap` và `VIETMAP_API_KEY` có quyền Route v4. Backend Pydantic lấy biến tiến trình trước dotenv. Docker nhận biến từ cơ chế cấp secret/runtime đã chọn.
- Tuỳ chọn · `VIETMAP_API_BASE_URL` mặc định `https://maps.vietmap.vn`, `VIETMAP_CONNECT_TIMEOUT_SECONDS=3`, `VIETMAP_READ_TIMEOUT_SECONDS=5`, `VIETMAP_MAX_RETRIES=2`. CLI kiểm tối đa hai lượt. Handler checkout không giữ khóa/connection trong khi đợi provider và đối chiếu lại đầu vào trước ghi.

```powershell
python backend/verify_motorcycle_routing.py 10.7758 106.7036 10.7798 106.6990 --env-file backend/.env
```

## Bằng chứng trước live smoke

- **VERIFIED offline** · `backend/tests/test_vietmap_road_distance.py` kiểm tra chế độ xe máy, mét, mili giây, tọa độ sai, cùng điểm, tuyến không tồn tại, dữ liệu không hợp lệ, khoảng cách cực lớn, lỗi timeout/429/423 và retry giới hạn. Transport test dùng fixture và cấm kết nối live.
- **VERIFIED offline** · `backend/tests/test_delivery_quote_signature.py` kiểm tra TTL 5 phút, sai khóa và thay khách, địa chỉ, giỏ hoặc phí kiện. `test_full_demo_acceptance.py` kiểm tra địa chỉ chưa duyệt, sửa địa chỉ cùng điểm ghim, đổi revision, lệch phí hoặc tổng tiền, dùng lại quote sau khi tạo lại giỏ giống hệt, Express thiếu tuyến và thu hồi điểm lấy sau phân công. Test adapter kiểm tra thời điểm xuất phát UTC từ múi giờ Việt Nam.
- **VERIFIED demo** · Edge chạy checkout Express và Standard/COD, xác nhận Standard bằng 60% cước Express từng kiện và ghi đúng ledger. Demo dùng `simulated_demo`.
- **Lượt trước** · Từng trả `API_KEY_MISSING` khi chưa có key trong tiến trình. CLI báo số lượt thử, thời gian và hai cờ xác nhận có đối chiếu distance/duration. Cổng thực địa cần cả hai khoảng đối chiếu và lộ trình phù hợp chiều, phương tiện và giờ áp dụng.

```powershell
python backend/verify_motorcycle_routing.py 21.0285 105.8542 21.0300 105.8600 --departure-at 2026-11-24T10:00:00+07:00
```

Hai điểm công khai trong ví dụ minh họa cú pháp. Dùng `--distance-meters MIN MAX` và `--duration-seconds MIN MAX` với khoảng sai số xác lập độc lập cho từng tuyến. Route v4 dùng các điểm theo thứ tự `lat,lng`, `vehicle=motorcycle`, khoảng cách theo mét, thời lượng phản hồi theo mili giây và `time` UTC để xét hạn chế theo giờ. [VIETMAP Route v4](https://maps.vietmap.vn/docs/map-api/route-version/route-v4/)

## Tuyến đối chiếu

| ID | Điểm đối chiếu | Bằng chứng độc lập và việc cần đo |
|---|---|---|
| VM-HCM-01 | Lối Võ Văn Kiệt đến lối Mai Chí Thọ qua hầm sông Sài Gòn, trong thời gian xe máy được phép qua | Đơn vị quản lý công bố hầm dài **1.490 m** và có làn hai bánh. Đây là độ dài công trình. QA cần ghim hai đầu chính xác và đo toàn tuyến gồm đoạn tiếp cận. [Trung tâm Quản lý điều hành giao thông đô thị](https://dieuhanhgiaothong-sxd.hochiminhcity.gov.vn/luu-thong.html) |
| VM-HCM-02 | Cùng cặp điểm, vào thời điểm tuyến qua hầm hạn chế xe máy | Dùng thông báo chính thức và biển báo đang hiệu lực tại giờ test. Kiểm đường vòng được phép. Chỉ quan sát biển và so lộ trình hợp lệ, mọi phép đo chạy xe thực hiện ngoài đoạn đang cấm. [Trang thông tin Phòng CSGT TP.HCM](https://csgt-congan.hochiminhcity.gov.vn/wps/portal/Home/trang-chu/noi-dung-chi-tiet/tin-giao-thong/benthanh_10) |
| VM-DN-01 | Hai phía Cầu Rồng, Đà Nẵng, ở hai hướng | Cổng thành phố xác định đầu phía tây tại Lê Đình Dương – Bạch Đằng. Chọn hai điểm dừng hợp pháp và đo cả hai chiều trong cùng nhóm giờ, đối chiếu đường qua cầu lẫn đoạn tiếp cận. [Hệ thống đường bộ Đà Nẵng](https://danang.gov.vn/vi/web/dng/w/he-thong-duong-bo-thanh-pho-da-nang-i) |
| VM-ADDR-01 | Điểm lấy và giao có một đầu trong hẻm đã xác minh, hai hướng nếu có đường một chiều | Điều phối cung cấp ID hồ sơ và xác nhận lối vào với người tại địa chỉ. QA ghi hành trình hợp lệ, vị trí dừng và thời lượng. Giữ tọa độ tư, địa chỉ và bản ghi GPS trong nơi có phân quyền. |

Điều phối và QA ghi từng ca với giờ UTC+7, tọa độ hai đầu đã đối chiếu, bằng chứng biển báo hoặc bản đồ và khoảng mét/giây từ chuyến xe hợp lệ, sau đó lập biên bản so sánh với kết quả API. Nguồn công trình và biển báo xác nhận địa điểm và bối cảnh, còn ETA và khoảng cách toàn tuyến cần đo riêng. Mã hạn chế tài khoản, giới hạn quota, chi phí và retry phải đối chiếu log staging và chính sách gói do VIETMAP cấp. CLI có tối đa hai lượt thử mỗi lần chạy. Dừng khi gặp 423 hoặc 429 theo cách adapter xử lý, dùng quota thử được cấp hoặc bằng chứng dashboard để nghiệm thu giới hạn. Chỉ thử lỗi timeout có kiểm soát ở hạ tầng staging. Giữ `ROAD_DISTANCE_PROVIDER=disabled` ở production cho tới khi gate được duyệt.
