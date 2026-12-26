# Academic AI Demo RC · 27/11/2026

Phạm vi dùng cho bảo vệ 01/12/2026 là trợ lý khách hàng có bộ lọc từ dữ liệu catalog, so sánh nhiều lượt theo parser, ảnh gợi ý theo tông màu cục bộ, Google Login/Registration allowlist, checkout DEMO và bốn vai trò. Các thử nghiệm Gemini chạy riêng với dữ liệu tổng hợp hoặc ảnh được duyệt. Hình ảnh của hai SKU hiện có là minh họa ImageGen được tạo riêng cho dự án. `DEMO-ROSE` có bó hồng đỏ và `DEMO-TULIP` có bó tulip hồng. Gói không có bộ 60 SKU chưa ghép ảnh và chưa duyệt nhập.

## Academic Demo

- Backend dùng `APP_ENV=academic_demo`, `AI_EMBEDDING_PROVIDER=openai_compatible` và `AI_HYBRID_RETRIEVAL=false`. Bỏ trống URL, model, version và key của embedding. `PAYOS_ENABLED=false` và `SOCIAL_FACEBOOK_ENABLED=false`.
- Frontend build dùng `VITE_ACADEMIC_DEMO=true` và `VITE_API_BASE=/api/v1`. Giữ nguyên backend upstream, proxy secret, private PostgreSQL, custom domain, Railway Preview, hai origin HTTPS, Google callback và cấu hình allowlist JSON đã duyệt. Giữ nguyên trạng thái Google Signup hiện có.
- RC không cần migration mới. Tạo backup logical và checksum từ mạng private, kiểm tra restore trên PostgreSQL riêng, đối chiếu SKU, tài khoản và vai trò, đơn DEMO, OAuth identity, schema và quyền runtime. Seed gán loại/màu cho hai SKU khi khởi tạo mới. Tác vụ này không cập nhật bản ghi của DB đã seed.
- Sau phê duyệt, xác minh mã deployment ID trước/sau cho backend và frontend, `/ready` qua hai origin, đăng nhập và allowlist, tư vấn theo SKU, ảnh khớp SKU, gợi ý màu và checkout DEMO. Quay lui bằng cặp deployment và cấu hình trước đó. Giữ PostgreSQL và media để kiểm chứng.

## Gate riêng cho Gemini và Commercial Production

- Gemini Embedding 2 đã được nghiệm thu trên catalog tổng hợp cô lập. Academic không bật provider Gemini với cấu hình release này. Hybrid đã được thử trên pgvector với cache. Gemini Vision, LLM dựa trên catalog, hội thoại kết hợp live và Seller Copilot còn gate riêng.
- Trước khi bất kỳ luồng production nào gửi dữ liệu ra ngoài, cần phê duyệt điều khoản và dữ liệu, nghiệm thu holdout độc lập, quota/cost, timeout phục vụ, SLO, theo dõi lỗi, rollout và fallback. Commercial còn cần gate routing và payment theo từng provider, bảo mật, backup/restore và diễn tập rollback trên môi trường cách ly.
- Với một profile Gemini đã duyệt, kiểm schema `product_embeddings`, `vector(1536)` và HNSW. Dùng namespace model/version riêng. Reindex bằng Admin theo lô nhỏ và lưu `next_offset`. Xác minh coverage, dimension, idempotency và giữ namespace trước đó để quay lui.
