# AI FLOWER | Cây phát triển sau bản nộp 26/12/2026

Cây phát triển được lấy từ ZIP FINAL và tích hợp có chọn lọc handoff AI/payOS. Kết quả của cây hiện tại nằm trong [sổ kiểm tra](BUSINESS_LOGIC_AUDIT.md). [Báo cáo kiểm thử](TEST_REPORT_FINAL.md) ghi bằng chứng của ZIP FINAL.

## Cài đặt trong môi trường độc lập

1. Dùng Python 3.12 cho backend, Node.js 22 theo Dockerfile frontend và PostgreSQL 16 với pgvector. Tạo môi trường Python mới rồi cài `backend/requirements.txt`. Cài `backend/requirements-dev.txt` khi cần pytest.
2. Tạo database mới, chỉ dành cho phát triển. Theo [Backend README](backend/README.md), đặt `APP_ENV=development`, `AI_FLOWER_DEV_DATABASE_NAME`, `DATABASE_URL` và các secret ngẫu nhiên riêng cho phiên local. Dùng mẫu `backend/.env.example` để tra tên biến. Chạy `python -m app.schema_upgrade --dev-database-name <tên-db-dev>` từ thư mục backend, sau đó chạy `python -m uvicorn app.main:app --host 127.0.0.1 --port 8000`. Kiểm `/ready` trước khi mở frontend.
3. Từ `frontend/`, chạy `npm ci --include=optional`, rồi `npm run dev -- --host 127.0.0.1`. Đặt `VITE_API_BASE=http://127.0.0.1:8000/api/v1` nếu dùng backend cục bộ. `npm run build` tạo storefront và hai trang demo. [Frontend README](frontend/README.md)
4. Để trình diễn học thuật, dùng mẫu và tài nguyên trong [hướng dẫn dataset](docs/ACADEMIC_DATASET.md). Hai Dockerfile chính nằm tại `backend/Dockerfile` và `frontend/Dockerfile`. Các cấu hình Docker/Compose cũ được giữ để tham chiếu. Dùng schema command tương ứng với đích đã xác minh trước khi khởi động API.

## Chức năng có trong source

| Phạm vi | Tính năng |
| --- | --- |
| Customer | Đăng ký, đăng nhập, tìm sản phẩm, giỏ hàng, voucher, checkout, theo dõi đơn |
| AI | Tìm ảnh từ catalog bằng embedding và pgvector theo cấu hình, trợ lý sản phẩm và bộ lọc theo hội thoại |
| Thanh toán | COD, payOS theo điều kiện cấu hình, webhook và reconciliation |
| Seller | Sản phẩm, hình ảnh, kho, khung giao, đơn hàng |
| Driver | Nhận việc, pickup, ảnh bằng chứng, OTP, giao hàng, bảng thu nhập |
| Admin và MIS | Điều phối, phân quyền, tài chính, receipt, settlement, refund, dashboard và trang MIS học thuật |
| Giao diện | Storefront và các màn hình theo vai trò, bố cục desktop/mobile |

Frontend dùng npm lockfile. Backend dùng các ràng buộc trong `requirements.txt` và `requirements-dev.txt`. Các ràng buộc Python còn mở ở một số thư viện nên lần cài mới có thể chọn phiên bản khác.

Tìm ảnh standalone trên Commercial LIVE cần opt-in và phiên PostgreSQL chỉ đọc. Public payOS vẫn chịu toàn bộ kiểm tra tài chính của profile thương mại. Xem [vận hành AI](docs/AI_ZERO_COST_OPERATIONS.md) và [sổ kiểm tra](BUSINESS_LOGIC_AUDIT.md).

## Xác minh bản nền đã nộp

ZIP FINAL đi kèm tệp SHA256. Manifest bên trong ZIP ghi đường dẫn, kích thước và SHA256 từng tệp của bản nền.
