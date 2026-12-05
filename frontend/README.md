# AI FLOWER Marketplace Frontend v1.3

React + Vite frontend connected to Backend v1.3.

## Run from a clean checkout

Use Node.js 22.12 or newer on the Node 22 line to match CI and the Docker build stage. Install dependencies on the same OS and architecture that will run Vite. Linux x64 with glibc uses Rolldown's GNU binding. Windows x64 uses its MSVC binding. Keep separate dependency directories for Windows, Linux and Docker.

```bash
npm ci --include=optional
npm run dev
```

Run `npm run build` with `VITE_COMMERCIAL_LIVE=true` and `VITE_ACADEMIC_DEMO=false` for Commercial. Swap those values for Academic. On PowerShell, set each variable with `$env:VITE_COMMERCIAL_LIVE = 'true'` syntax before running the command. Keep credentials out of `VITE_*` variables, which are embedded in the browser bundle.

Create `.env` from `.env.example` if the backend is not at `http://localhost:8000`.

Demo customer: `customer@example.com` / `password123`
Demo seller: `seller@example.com` / `password123`

## Implemented flow
- Backend product catalog
- Login/JWT and profile
- Server-side cart
- Product variants + add-ons
- Delivery date + time slot
- Pre-order / preparation validation
- One payment for the customer order
- Multi-seller Seller Orders
- Delivery/tracking per Seller Order
- Order detail page
- AI chat product lookup boundary

Payment providers are demo/simulated in this version.


## v1.3 – AI Chat connected to backend
- AI Chat now calls `POST /api/v1/ai/chat` instead of the old local product search mock.
- Conversation context is kept in the chat session and sent to the backend.
- AI product cards link to real product detail pages.
- Customers can add an AI-recommended product to the real backend cart directly from the chat.
- Image upload remains a UI placeholder; real AI Vision is the next step.

Backend must be running at `http://localhost:8000`.

## MIS demo foundation

Run the standalone, offline MIS shell at `http://localhost:5173/mis-demo.html` after `npm run dev`. `VITE_MIS_DATA_SOURCE` defaults to `DEMO` (see `.env.example`); that is the only connected mode. The page is explicitly labeled **DỮ LIỆU DEMO**, does not call the marketplace API, and currently shows empty states because no approved MIS demo dataset is configured. Other mode names show a not-connected state and never fall through to the API. The MIS page does not create orders or payments. The `/admin` page remains the separate backend-backed administration view.


## v1.2 additions
- Visual Search beta from image upload.
- Better context-aware follow-up conversation payload.
- Stable Vietnamese font fallback inside AI chat.


## v1.3 fixes
- Stable Vietnamese/system font stack inside AI Chat.
- AI follow-up UI remains compatible with backend v1.3 context handling.


## v1.5 — Tìm shop theo thành phố
- Trang Cửa hàng có tìm kiếm tên shop/khu vực.
- Bộ lọc nhanh Hà Nội, Hồ Chí Minh, Đà Nẵng, Cần Thơ, Hải Phòng, Nha Trang, Huế.
- Ô tìm kiếm vẫn hỗ trợ thành phố khác có trong marketplace.
- AI product cards ở chế độ rộng hiển thị thêm khu vực shop.


## v1.6 — Nhắn tin khách ↔ shop
- Nút "Nhắn shop" trên trang sản phẩm.
- Trang `/messages` cho cả CUSTOMER và SELLER.
- Polling 3 giây để cập nhật tin nhắn gần realtime.
- Seller chỉ thấy các cuộc trò chuyện thuộc shop của mình.


## v1.7 — Product-only customer ↔ shop chat
- Direct chat is restricted to flower/product topics.
- Frontend blocks common contact/address/off-platform payment content before sending.
- Backend enforces the same policy so direct API calls cannot bypass the rule.
- The chat header no longer displays shop city/district/address.
- The UI clearly tells both customer and seller that the inbox is for product-related discussion only.

## v1.8 — Product commerce chat
- Send the selected product/variant/add-ons from Product Detail directly into the shop conversation.
- Seller can click **Báo giá mẫu này** and enter a per-item quote.
- Customer can click **Xác nhận báo giá & thêm vào giỏ** and continue to the normal checkout page.
- Quote prices are preserved as custom cart prices.
- Chat remains product-only; no shop address, phone, email, social contact or off-platform payment details are shown in the chat.


## v1.10 – Budget-aware AI product cards
- When the customer asks for a target/budget such as "tầm 500k" or "dưới 500k", AI product cards show only the matching product variant price instead of the full variant price range.
- Follow-up messages keep the latest budget context.
- Add-to-cart uses the displayed matching variant when available.


## v1.13 Seller Center
The seller center now includes shop information management and product management with variants, stock, pre-order settings and add-ons.


### Delivery windows v1.15
Checkout displays one-hour delivery windows instead of the previous two-hour windows.


## v1.17 — Animated auth experience (đăng nhập / đăng ký / quên mật khẩu)
- `/login`, `/register`, `/forgot-password` dùng layout hai cột mới: panel cánh hoa rơi + aura gradient động bên trái, form card bên phải, bám đúng tone màu hiện có (`#9d5c65`, nền kem `#fffdfb`, chữ serif).
- Tab trượt Đăng nhập / Đăng ký, input floating label, nút hiện/ẩn mật khẩu và thanh đo độ mạnh mật khẩu.
- Đăng ký 2 bước có progress bar: chọn vai trò dạng card động (field shop chỉ hiện khi chọn Người bán), xác thực OTP 6 ô tự nhảy ô — hỗ trợ dán mã, tự xác thực khi đủ 6 số, gửi lại mã kèm vòng đếm ngược.
- Quên mật khẩu: nhập email → OTP + mật khẩu mới → màn hình thành công có tick vẽ động.
- Mọi hoạt ảnh tôn trọng `prefers-reduced-motion`; logic API `/auth/*` và điều hướng theo vai trò giữ nguyên.
- Component dùng chung mới: `components/AuthShell.jsx`, `components/AuthField.jsx`, `components/PasswordField.jsx`, `components/OtpInput.jsx`, helper `utils/authMessages.js`.


## v1.18 — Sửa lỗi chuông thông báo, điều hướng mobile & polish UI/UX toàn site

### Sửa lỗi chuông thông báo
- **Thiếu toàn bộ CSS**: `styles.css` trước đây không có rule nào cho `.notificationMenu/.notificationDropdown/.notificationItem/...` nên panel render trần, chen vào header. Nay có panel định vị góc phải, cầu hover, thanh cuộn riêng, trạng thái rỗng/lỗi/đang tải.
- **Click bị hover vô hiệu**: hover đã mở panel nên click lại chính là đóng → không thể mở bằng chuột. Nay hover mở (desktop), click ghim, click lần nữa mới đóng.
- **Không đóng khi click ra ngoài hoặc nhấn Escape** → đã thêm, có trả focus về nút chuông.
- **Thiếu hover bridge** khiến panel tự đóng lúc rê chuột từ chuông xuống panel → đã thêm.
- **Sai dữ liệu theo vai trò**: chỉ đọc `/orders` (chỉ trả đơn của customer) nên SELLER luôn thấy "Chưa có thông báo mới". Nay seller đọc `/seller/orders`, admin đọc `/shops` (shop chưa ACTIVE).
- **Một API lỗi làm mất hết thông báo** (`Promise.all` + `catch{}` rỗng) → nay dùng `Promise.allSettled` và hiện nút "Thử lại".
- **Badge không bao giờ giảm**: nay lưu mục đã xem theo user trong localStorage, badge chỉ đếm mục chưa xem, có "Đọc tất cả" và chấm đánh dấu mục mới.
- **Không dùng được bàn phím**: nay có `aria-haspopup`, `aria-expanded`, ArrowDown vào danh sách, Escape để đóng.
- Tin nhắn chưa đọc không còn bị cộng vào badge chuông (đã có badge riêng ở icon tin nhắn) — panel chỉ hiện một dòng tổng.
- Polling 15s, tạm dừng khi tab bị ẩn, tự làm mới khi quay lại tab hoặc mở panel.

### Nâng cấp UI/UX toàn site
- **Điều hướng mobile**: trước đây `nav` bị `display:none` ở ≤1000px mà không có gì thay thế. Nay có nút hamburger + drawer trượt (ô tìm kiếm nhanh, liên kết theo vai trò, giỏ hàng/tin nhắn/đơn hàng, khối tài khoản, CTA AI), khoá scroll nền, đóng bằng backdrop/Escape/đổi trang.
- Nút giỏ hàng không còn bị ẩn trên điện thoại (`first-child{display:none}` trước đây ẩn mất ở ≤600px).
- Header đổ bóng khi cuộn, nút "Về đầu trang", footer 4 cột thay cho footer một dòng.
- Thêm hệ thống **toast** phản hồi khi thêm/xoá giỏ hàng (`utils/toast.js` + `components/ToastHost.jsx`).
- Design token (`--rose`, `--line`, `--radius`, `--shadow`, `--ease`), focus ring `:focus-visible`, màu bôi đen, scrollbar mảnh, hover/press nhất quán cho card & button, hiệu ứng chuyển trang, skeleton loading và `prefers-reduced-motion`.
- Menu tài khoản dùng chung hook `useDropdown` (khắc phục lỗi hover/click giống chuông).

### Kiểm thử
- `npm run smoke` chạy 42 kiểm tra: render Layout/panel/toast, logic gom thông báo theo vai trò, lọc đơn đã đóng, sắp xếp, và render lại toàn bộ 13 trang trong Layout mới.


## v1.19 — Kiểm chứng AI, sửa 404 và nâng cấp "đọc ảnh"

### Hiện trạng AI (đã test live với `backend/python ai_live_check.py`)
- `POST /api/v1/ai/chat` → **200**, nhận đúng intent (PRODUCT_SEARCH / COMPARISON / SHOP_SEARCH / RECOMMENDATION) và trả đúng số sản phẩm. Đây là **engine rule-based** (parse từ khóa → scoring SQL → câu trả lời có sẵn), **không gọi LLM** → không cần API key, chạy ổn định offline.
- `POST /api/v1/seller/ai/insights` → trước đây **404**, nay **200** với dữ liệu thật (3 sản phẩm, 1 đơn, doanh thu, gợi ý, tồn kho thấp, top sản phẩm).
- `POST /api/v1/seller/ai/product-copy` → trước đây **404**, nay **200**.
- `POST /api/v1/ai/image-search` → **200**, file không phải ảnh trả 400 đúng thông báo tiếng Việt.

### Đọc ảnh: trước / sau
- **Trước** (`ImageStat` RGB trung bình toàn ảnh + ngưỡng cứng): hoa đỏ trên nền trắng → trả "Trắng"; bó hoa nền lá xanh → trả "Xanh"; luôn khẳng định "đã phân tích ảnh" dù đoán sai.
- **Sau** (HSV, chỉ pixel bão hòa): bỏ nền trắng/đen, phạt màu xanh (lá), trả **nhiều ứng viên màu + độ tin cậy + tỷ lệ màu**, so khớp màu **theo từ** (hết lỗi "do" khớp trúng "dong"), và **nói thật** khi ảnh quá tối/trắng.
- Bảng kết quả 8 ca (8/8 đúng): Đỏ/Vàng/Hồng/Tím đặc → chính xác conf 0.99; đỏ trên nền trắng → **Đỏ** (conf 0.82); bó hoa nền lá → **Hồng / Đỏ** (độ chắc chắn vừa phải); ảnh tối → trung thực báo không xác định.

### Nguyên nhân 2 endpoint AI biến mất (404) + cách sửa
- `Dockerfile` COPY code lúc **build**, compose **không bind mount**, lệnh khởi động **không có `--reload`** → container chạy code cũ 3 ngày, không có 2 endpoint mới → FE báo "Not Found".
- Đã thêm **`volumes: ./app:/app/app`** + **`uvicorn --reload`** vào `docker-compose.yml` → sửa code là API tự nạp lại, không cần `docker compose build` mỗi lần.
- Sửa luôn lỗi **crash-loop** lộ ra khi build lại: DB volume cũ thiếu cột `shops.image_url` / `shops.image_urls` (model Shop mới có, `schema_upgrade.py` chưa có câu ALTER) → thêm 2 câu `ALTER TABLE ... IF NOT EXISTS`.

### Kiểm thử
- `cd backend && python -m pytest tests -q` → **21 passed** (gồm 6 test mới `tests/test_image_search_colors.py` cho bộ đọc màu ảnh).
- `cd backend && python ai_live_check.py` → test live toàn bộ endpoint AI (cần backend đang chạy).
- `cd frontend && npm run smoke` → 42/42.

### Nếu muốn AI "thật" hơn
- Hiện `.env` **không có key AI nào** (chỉ DATABASE/JWT/SMTP/OTP/DELIVERY) → chat là rule-based, ảnh là phân tích màu cục bộ.
- Muốn chat sinh text hay nhận diện loại hoa/khối bó: thêm `OPENAI_API_KEY` (hoặc Gemini) và chỉ thay phần xử lý trong `/ai/chat`, `/ai/image-search` — hợp đồng HTTP đã ổn định nên frontend không đổi.
