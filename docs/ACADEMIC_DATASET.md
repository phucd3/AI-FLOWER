# Dataset cho buổi báo cáo

Dùng database Academic mới và media riêng. Source có seed PostgreSQL Academic tại `backend/app/railway_academic.py`, hai ảnh catalog hoa hồng và tulip trong `frontend/public/academic/catalog/`, hai ảnh truy vấn có ghi nguồn trong `frontend/public/academic/vision/`, cùng seed SQLite phụ trợ `backend/seed_demo_disposable.py`.

## Nguồn dữ liệu cho từng màn hình

- Catalog và bốn vai trò dùng seed tổng hợp của harness `backend/tests/integration/run_academic_public.py`. Harness dựng PostgreSQL riêng, cấp secret phiên làm việc và chạy bootstrap/seed. Chỉ chạy ở môi trường độc lập sau khi đọc rào kiểm tra đích. Tra biến Academic trong `backend/.env.academic-demo.example`.
- MIS học thuật có dữ liệu minh họa trong mã frontend và trang `mis-demo.html`. Ghi nhãn dữ liệu mô phỏng khi báo cáo. Không dùng chỉ số mô phỏng để đối soát checkout hoặc lịch sử tài chính.
- Luồng thanh toán học thuật dùng giao dịch DEMO. COD, payOS và tài chính thương mại cần nghiệm thu ở TEST riêng với fixture tổng hợp và provider sandbox. Không dùng tiền thật hoặc dữ liệu khách hàng để chuẩn bị báo cáo.

Cấu hình PostgreSQL 16 + pgvector, bộ chỉ mục AI, coverage catalog và browser E2E của chính ZIP vẫn chờ kiểm trên môi trường tin cậy. Giữ database tổng hợp và media của báo cáo tách khỏi hệ thống đang phục vụ.
