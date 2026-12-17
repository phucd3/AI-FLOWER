# Thu thập ảnh thật cho benchmark Visual Search

Công cụ chạy cục bộ bằng Python 3 và Pillow trong dependencies Backend. Chuẩn bị tập ảnh bên ngoài repository hoặc trong thư mục làm việc có `.gitignore` do công cụ tạo. Chỉ dùng ảnh do chủ ảnh đồng ý cho kiểm định, hoặc ảnh có giấy phép phù hợp với mục đích. Tránh ảnh có khuôn mặt, địa chỉ, mã đơn hàng hoặc dữ liệu khách hàng. Ghi mã tham chiếu giấy phép hoặc xác nhận nội bộ trong manifest. Giữ chứng từ gốc ở nơi được cấp quyền.

## Tạo thư mục, nhập ảnh và gán nhãn

Chạy từ root worktree. Thay đường dẫn ví dụ bằng thư mục mới của bạn.

```powershell
$Dataset = 'C:/AI-FLOWER.tmp/real-world-image-benchmark-v1'
python backend/tests/real_world_image_benchmark.py init $Dataset
```

Thư mục có `images/` và `manifest.csv` UTF-8 với toàn bộ tiêu đề. Sao chép ảnh vào `images/` rồi điền một dòng cho mỗi ảnh. Giữ nguyên tiêu đề và lưu lại ở định dạng CSV UTF-8.

| Cột | Giá trị cần nhập |
| --- | --- |
| `image_id`, `image_path` | ID duy nhất và đường dẫn tương đối như `images/ref-01.jpg`. Dùng ID viết thường, không dấu, không có khoảng trắng. |
| `image_kind` | `catalog` cho ảnh listing kiểm chứng, `independent` cho ảnh chụp riêng, `derived` cho ảnh crop, xoay, đổi kích thước hoặc làm mờ từ ảnh gốc đã nhập. |
| `parent_image_id` | ID ảnh gốc cho dòng `derived`. Ghi cùng split, source ID, source group và pattern group với ảnh gốc. Các loại khác để trống. |
| `source_id`, `source_group` | ID ổn định của nguồn ảnh gốc và nhóm nguồn có liên quan, ví dụ định danh ảnh của chủ shop và mã phiên chụp. Giữ nhất quán khi đổi tên file, tải lại hoặc xử lý ảnh. Ảnh chụp độc lập phải có nguồn và phiên chụp khác ảnh catalog. |
| `source_reference`, `rights_reference` | Mã bản ghi gốc, URL nguồn đã làm sạch hoặc mã phiên chụp đã xác minh, kèm mã giấy phép hoặc xác nhận quyền sử dụng. |
| `pattern_group` | Mã mẫu đối chiếu dùng chung cho các ảnh/chào bán khác nhau của cùng mẫu hoa, kể cả các Shop khác nhau. Một mẫu ở đúng một split. `REFERENCE` và `MATCH` cần mã này. |
| `expected_product_ids` | ID listing đã xác minh, cách nhau bằng dấu `;` nếu nhiều. `REFERENCE` cần ít nhất một ID. `MATCH` có thể để trống nếu đã xác minh cả nhóm mẫu và chưa muốn giới hạn danh sách offer. Các kết quả còn lại để trống. |
| `flower_type`, `color`, `material` | Loại hoa, màu và vật liệu quan sát hoặc xác minh được. Dùng `not_applicable` nếu không có nhãn phù hợp, như ảnh vật thể không phải hoa. `MATCH` và `REFERENCE` cần cả ba nhãn. |
| `capture_conditions` | Thiết bị, góc chụp, ánh sáng, khoảng cách và các yếu tố như nhiều vật thể, che khuất, ảnh crop hoặc bị mờ. |
| `expected_domain` | `IN_DOMAIN`, `OUT_OF_DOMAIN` hoặc `AMBIGUOUS`. Gán nhãn phạm vi theo nội dung ảnh trước khi chạy model. |
| `expected_result` | `REFERENCE` cho ảnh catalog. Dùng `MATCH` cho mẫu được xác minh, `NO_MATCH` cho ảnh trong phạm vi nhưng vắng mẫu ở catalog TEST, `OUT_OF_DOMAIN` hoặc `AMBIGUOUS` cho ảnh tương ứng. `LOW_QUALITY_IMAGE` ưu tiên khi chất lượng ảnh không đủ. |
| `split` | `calibration` hoặc `holdout`. Ảnh tham chiếu và truy vấn của cùng mẫu hoa nằm cùng split để mỗi tập dùng danh mục tham chiếu riêng. |

## Đối chiếu và khóa dữ liệu

Gán nhãn và chia nhóm trước khi xem điểm model. Dùng một người thứ hai kiểm tra quyền sử dụng, ảnh có phải ảnh chụp độc lập và quan hệ mẫu/Shop/SKU. Với ca ảnh mơ hồ, ghi lý do để người nghiệm thu phân biệt ảnh khó hiểu, mẫu không có trong catalog và kết quả thực sự trả sản phẩm sai.

```powershell
python backend/tests/real_world_image_benchmark.py validate $Dataset
python backend/tests/real_world_image_benchmark.py freeze $Dataset
python backend/tests/real_world_image_benchmark.py verify $Dataset --expected-sha256 <SHA256-da-luu>
```

Lưu SHA-256 dòng đầu của `freeze` riêng với biên nhận tập dữ liệu. Lệnh khóa tạo `frozen-manifest.json` gồm mã băm CSV, mã băm từng tệp và nhãn, không sao chép pixel ảnh. Lệnh từ chối ghi đè. Nếu cần bổ sung hoặc thay nhãn, tạo phiên bản dữ liệu mới với biên nhận mới. Giữ ảnh và manifest cùng nhau trong phạm vi được cấp quyền. Chỉ chia sẻ chỉ số tổng hợp hoặc mã băm đã được duyệt.

Công cụ phát hiện ID hoặc nội dung ảnh trùng, nguồn, mẫu hoặc Product ID trùng giữa hai tập và ảnh nghi gần trùng giữa hai tập. Lỗi nghi gần trùng cần đối chiếu trực quan và chọn lại tập tách biệt. Mã băm tri giác giúp sàng lọc, vẫn cần xác minh nguồn và phiên chụp thủ công vì biến đổi mạnh có thể vượt bộ phát hiện. Nếu thiếu ảnh chụp độc lập có mẫu đúng hoặc ảnh ngoài phạm vi rõ ràng ở một trong hai tập, trạng thái `BLOCKED_DATA` giữ nguyên và chưa thể khóa. Trạng thái `READY_FOR_HUMAN_DATA_REVIEW` chỉ xác nhận dữ liệu qua kiểm tra cấu trúc. Số lượng tối thiểu để kiểm tra cấu trúc chưa đủ đại diện cho nghiệm thu thương mại.

Chỉ dùng calibration để đánh giá ngưỡng. Giữ holdout chưa từng dùng cho hiệu chỉnh và khóa đủ mẫu ảnh chụp độc lập, ca ngoài phạm vi, ca mơ hồ và ca trong phạm vi không có mẫu trước khi đo. AI P1 và v2 giữ trạng thái hiện hành cho đến khi có đánh giá độc lập trên tập đủ đại diện.
