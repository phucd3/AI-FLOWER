# API contract v0.5

- `POST /api/v1/auth/login`
- `GET /api/v1/auth/me`
- `GET /api/v1/products`
- `GET /api/v1/products/{id}`
- `GET /api/v1/products/{id}/availability?delivery_date=YYYY-MM-DD`
- `GET /api/v1/cart`
- `POST /api/v1/cart/items`
- `DELETE /api/v1/cart/items/{id}`
- `POST /api/v1/orders/checkout`
- `GET /api/v1/orders`
- `GET /api/v1/orders/{id}`
- `POST /api/v1/orders/{id}/pay`
- `PATCH /api/v1/seller/orders/{seller_order_id}/status?status=...`

Checkout creates one customer Order, splits it into one Seller Order per distinct Shop, creates one Delivery per Seller Order, and creates one Payment record. A seller owning multiple shops receives a separate Seller Order per shop.

Shop assignment is explicit in checkout/order response data: `OrderItem.shop_id`, `SellerOrder.shop_id`, and `SellerOrder.delivery.shop_id`. Seller order list rows also include `shop_id` and `shop_name`. Shop-level capacity counts deliveries for that shop only. Existing API fields are retained.

Payment behavior:
- `COD` starts unpaid. Approved collection reports move it to partially paid or paid according to the verified amount.
- `QR_BANKING`, `VNPAY`, and `MOMO` create `PENDING` payments and `PENDING_PAYMENT` orders.
- Until a verified provider/webhook integration is configured, `POST /api/v1/orders/{id}/pay` returns `503` and does not create a transaction code or mark the order paid.

## Wishlist
- `GET /api/v1/wishlist` — authenticated customer, returns `{ "product_ids": [1, 2] }`.
- `POST /api/v1/wishlist/{product_id}` — saves an active product; repeated calls are idempotent.
- `DELETE /api/v1/wishlist/{product_id}` — removes the product; repeated calls are idempotent.

### AI Chat v1.1 additions
`POST /api/v1/ai/chat` now returns richer product cards with `rating`, `review_count`, `min_price`, `max_price`, `stock_quantity`, `delivery_available`, `requested_delivery_date`, `earliest_delivery_date`, `delivery_label`, `variants`, and `recommendation_reason`. Comparison requests also return `comparison.product_ids` and `comparison.criteria`.

`POST /api/v1/ai/image-search` accepts multipart `file` and an optional `conversation` JSON array. Text and image context are limited to 40 messages; recommendation cards include only active products from active shops and active variants.

Image uploads must be a readable image under 8MB. Invalid media type, empty payload and unreadable image return HTTP 400; an image over 8MB returns HTTP 413.

AI search supports combined flower type, color, occasion, budget upper/lower bound, city and requested delivery date constraints. Budget phrases such as `dưới 500k` and `trên 1 triệu` are treated as upper and lower bounds respectively.

Phase 6A adds `POST /api/v1/ai/search` for versioned pgvector retrieval when a provider is configured and products are indexed. `/api/v1/ai/chat` remains deterministic and is the explicit fallback; clients should check `retrieval_mode` and `semantic_enabled` before describing results as semantic.

## Inventory batches
- `GET /api/v1/seller/variants/{variant_id}/batches` lists batches owned by the authenticated seller.
- `POST /api/v1/seller/variants/{variant_id}/batches` creates a batch with `batch_code`, `expires_at`, `quantity`, and optional `received_at`.
- `POST /api/v1/seller/batches/{batch_id}/waste` marks all remaining quantity in a seller-owned batch as waste.
- Checkout reserves batch-managed variants using FEFO: earliest non-expired active batch first, across multiple batches when necessary.
- Legacy variants with no batches continue to use `product_variants.stock_quantity`; the two inventory sources are never double-counted.

## Direct messaging v1.6
- `GET /api/v1/conversations` — authenticated customer sees their conversations; seller sees conversations for their own shops.
- `POST /api/v1/conversations` body `{ "shop_id": 1 }` — customer starts/opens a conversation with a shop.
- `GET /api/v1/conversations/{conversation_id}/messages` — load messages and mark incoming unread messages as read.
- `POST /api/v1/conversations/{conversation_id}/messages` body `{ "content": "..." }` — send a message.
- `POST /api/v1/conversations/{conversation_id}/read` — explicitly mark incoming messages as read.

Conversation identity is `(customer_id, shop_id)`, so one customer has one persistent thread per shop. The frontend currently polls every 3 seconds; WebSocket can be added later without changing the conversation/message data model.


## Direct messaging v1.7 — product-only policy
`POST /api/v1/conversations/{conversation_id}/messages` accepts product-related chat only. The backend rejects messages containing phone numbers, email, URLs, social/contact channels, shop/customer addresses, off-platform payment/contact instructions, and explicitly unrelated personal/social topics.

The restriction is enforced server-side; the frontend also performs the same common checks for immediate feedback. Existing conversation history is preserved.

## v1.8 Product commerce chat
- `POST /conversations/{conversation_id}/product` — share a product/variant/quantity/options inside the shop conversation.
- `POST /conversations/{conversation_id}/quote` — seller sends a quote for the shared product. `unit_price` is the final per-item price including selected add-ons.
- `POST /conversations/{conversation_id}/messages/{message_id}/accept-quote` — customer accepts a pending quote; the agreed price is stored as a custom cart price and the customer can continue through normal checkout.
- `GET /conversations/{conversation_id}/messages` — message records now include `message_type`, product/variant references, quantity, options, quote price and quote status when applicable.


## Delivery time slots v2.1
Allowed checkout slots are one hour each: 08:00-09:00, 09:00-10:00, 10:00-11:00, 11:00-12:00, 13:00-14:00, 14:00-15:00, 15:00-16:00, 16:00-17:00, 17:00-18:00, 18:00-19:00, 19:00-20:00, 20:00-21:00.

### Shop-based orders v3.1
Legacy shop IDs are backfilled from order items and products only if all items in each existing Seller Order point to one shop owned by that seller. The upgrade aborts safely and requires manual mapping/splitting if a historical Seller Order spans multiple shops or cannot be matched.

## Driver Platform v3.3

### APIs
- Admin provisioning/read: `POST /api/v1/admin/drivers`, `GET /api/v1/admin/drivers`, `GET /api/v1/admin/delivery-jobs`.
- Driver: `GET /api/v1/drivers/me`, `GET /api/v1/drivers/jobs?history=false`, `GET /api/v1/drivers/jobs/{job_id}`, `POST /api/v1/drivers/jobs/{job_id}/accept|reject|arrived-shop|picked-up|arrived-customer|complete`, `POST /api/v1/drivers/status`, `GET /api/v1/drivers/earnings`.
- Customer owner-only DEV code: `GET /api/v1/orders/{order_id}/delivery-otp`.
- Driver APIs require an active authenticated `DRIVER` user/profile. Other roles get 403; a driver cannot read or mutate a job assigned to another profile.

### Lifecycle
`CREATED → SEARCHING_DRIVER → DRIVER_ASSIGNED → DRIVER_ACCEPTED → DRIVER_TO_SHOP → ARRIVED_AT_SHOP → PICKED_UP → DRIVER_TO_CUSTOMER → ARRIVED_AT_CUSTOMER → DELIVERED`. Terminal states are `CANCELLED`, `FAILED`, and `EXPIRED`; transitions are validated and recorded in `delivery_events` in the same transaction. Job and driver row locks serialize assignment and acceptance.

### OTP and earnings
The authenticated owning customer can view the DEV-only OTP after assignment. It is derived from a server secret and job/expiry, while only its hash is stored. It expires after 24 hours; five incorrect tries fail the job. Delivery completion creates one unique earning ledger row using the system's configured driver share (80% default); the platform receives the remainder. This is accounting only, not a payout integration.

### Tracking responses
Order and Seller Order delivery data include the current job status, driver summary and event history. Order Detail polls every 10 seconds; no WebSocket or SMS is used.

## Location, quote, and realtime delivery v3.4
- `POST /api/v1/drivers/location` accepts `{ "latitude": number, "longitude": number }`; role/profile are resolved from the bearer token. Coordinates are range-validated and cannot target a different driver. `driver_locations` history is written no more frequently than every 15 seconds.
- Seller Shop updates accept nullable `latitude`, `longitude` and return `location_updated_at`. CustomerAddress, checkout, Order and Delivery coordinates are optional snapshots; legacy data stays NULL.
- `GET /api/v1/delivery-quote` accepts customer `address_id` (owner-checked) or coordinate query parameters. It returns availability/reason, per-shop and aggregate distance, delivery type, fee, and estimated time. Client `distance_km` is retained for compatibility but ignored for decision-making.
- Express is rejected when disabled, outside server-computed radius, or location endpoints are missing (`LOCATION_UNAVAILABLE`). Standard and Scheduled require an approved tariff before checkout.
- Assigned driver coordinates appear in customer-owned order and seller-owned shop delivery response only while a job is assigned. Unassigned jobs expose no driver location.
- Only explicit demo mode uses simulated distance for checkout. Real Express pricing requires an authorized road-distance adapter. A FastAPI worker scans stale driver offers every 15 seconds and reassigns after the 2-minute timeout.
- ETA is an estimate using `DELIVERY_AVERAGE_SPEED_KMH` (default 20) and `DELIVERY_PREPARATION_MINUTES` (default 0); it is not traffic-aware.

## AI Semantic Search v4.0
- `POST /api/v1/ai/search` requires an authenticated customer and accepts `message`, `conversation`, `max_products`, and optional owner-checked `address_id`.
- The response preserves AI chat fields and adds `retrieval_mode`, `semantic_enabled`, and product `relevance_score`, `eligible_to_order`, `eligibility_reason`, and `matched_constraints` where applicable.
- `POST /api/v1/ai/chat` remains backward-compatible and deterministic; the semantic endpoint returns this result as `deterministic_fallback` when provider/vector retrieval is unavailable.
- `POST /api/v1/admin/ai/product-embeddings/reindex?limit=100&offset=0` requires ADMIN, indexes only active products at active shops, returns `next_offset`/`remaining_after_batch`, and never returns vectors.
- `/ai/image-search` remains local palette/color matching, not image semantic search. The frontend catalog Search page remains deterministic keyword/filter search.
- See [`../AI_SEMANTIC_SEARCH.md`](../AI_SEMANTIC_SEARCH.md) for configuration, pgvector storage, filtering, and privacy behavior.
## Account requests and COD settlement (19 November 2026)

Account verification now takes a JSON body with `email` and `code`. Resend, password recovery and the local demo OTP lookup take a JSON body with `email`. All four routes use POST. Update external clients together with the API; the SPA already uses the body-based contract.

The wallet response includes `demo_topup_enabled` for the current environment.

## Cash settlement and returned parcels (20 November 2026)

These paths are relative to `/api/v1`. Cash handoffs use multipart requests carrying `amount` and `evidence_file`. For a COD parcel with 90 in net goods and 10 in freight, the driver gives 90 to the shop at pickup and collects 100 once from the customer at delivery.

- The assigned driver posts the advance to `/drivers/jobs/{id}/cod-advance`. The seller separately posts the amount received to `/seller/orders/{id}/cod-collection/report` with `outcome` and `reason_code`. The seller's receipt covers net goods. Reviewing either pickup document records the decision while the customer's payment remains outstanding.
- After delivery the driver posts buyer cash to `/drivers/jobs/{id}/cod-collection`. Admin fetches `/admin/cod-collection/reports`, reads evidence at the supplied authenticated URL, then posts `approved` and `reason` as JSON to `/admin/cod-collection/reports/{id}/review`. The queue's `kind` identifies the handoff. Approved buyer collections count toward the order's payable amount.
- To unwind a pickup advance or settle it when the parcel comes back, the seller posts to `/seller/orders/{id}/cod-advance-return`. The assigned driver posts receipt to `/drivers/jobs/{id}/cod-advance-return-confirm`. The job's `cod` summary carries `return_due`, `return_amount`, `return_reported` and `return_confirmed`. These two steps settle the advance directly between the parties.
- For failed returns, `GET /admin/delivery-jobs` includes `failed_return_refund` with eligibility, amount and status. After checking the physical return evidence, Admin posts a reason to `/admin/delivery-jobs/{id}/failed-return/refund`. The server rechecks return evidence, payment, prior refunds and remaining cap before crediting the buyer's wallet. An unpaid buyer's parcel has no refundable buyer cash.

## Callback vận chuyển GrabExpress trong môi trường giả lập

`POST /api/v1/webhooks/grabexpress` nhận một đối tượng JSON tối đa 64 KiB. Bộ tiếp nhận kiểm tra chữ ký HMAC-SHA256 trên byte gốc bằng header `Grab-Webhook-Signature` hoặc `X-Grab-Signature`, rồi đọc mã đặt giao (`deliveryID`), mã sự kiện (`eventId`, nếu có) và `status`. Hợp đồng này mô tả bộ chuyển đổi cục bộ đang dùng trong dự án. Chữ ký của dịch vụ thật và phiên bản API của nhà cung cấp cần được xác nhận riêng.

- Mỗi mã sự kiện có một chủ sở hữu trong toàn bộ booking. Lần gửi lại cùng nội dung, kể cả sau nhiều mã mới, trả `duplicate`. Khi thiếu mã sự kiện, hệ thống nhận diện lần gửi lại bằng SHA-256 của JSON chuẩn hóa thứ tự khóa và khoảng trắng. Đổi kiện hoặc đổi nội dung dưới cùng mã trả `409` và ghi nhận xung đột.
- Booking chưa khớp trả `404`. Lần gửi lại cùng nội dung có thể được xử lý khi booking xuất hiện. Trạng thái chưa biết, trạng thái lùi và cập nhật sau trạng thái cuối được ghi nhận, giữ nguyên tiến độ. Khi có tài xế nội bộ đang phụ trách và callback sẽ thay đổi trạng thái hoặc thông tin người giao, phản hồi là `reconciliation_required`. Giá trị có hiệu lực chờ đối soát chứng từ.
- Yêu cầu hủy vướng chứng từ tiền mặt, nguồn tồn kho hoặc tình trạng vận chuyển trả `reconciliation_required`. Sau khi xử lý chứng từ, có thể gửi lại thông báo hủy ban đầu. Hệ thống kiểm tra lại điều kiện, hoàn tồn kho, sức chứa và ví trong cùng giao dịch. Hai yêu cầu đồng thời chỉ có thể tạo một lần hoàn trả.
- `grab_webhook_events` lưu mã nhận diện, booking, liên kết kiện, dấu băm và kết quả hiệu lực. `grab_webhook_observations` lưu dấu băm, booking, trạng thái và kết quả từng lần gửi hợp lệ. Nội dung JSON gốc, chữ ký, tên tài xế, số điện thoại và URL theo dõi không nằm trong hai bảng này. Mã cũ còn truy ra từ booking hoặc chứng từ hủy được giữ lại. Mã lịch sử không còn trong bất kỳ bản ghi nào cần đối soát từ nguồn độc lập.

[Kiểm thử callback cục bộ và chuyển đổi SQLite](../docs/TR23_GRAB_CALLBACK_ACCEPTANCE.md)

## Xác nhận đã nhận hàng và điều chỉnh thời điểm bàn giao

Các đường dẫn bên dưới dùng tiền tố `/api/v1`. Gửi thời điểm bàn giao theo ISO 8601 có múi giờ. Với một sản phẩm trong một đơn, `H` là thời điểm bàn giao thực tế cuối cùng khi đã xác minh đủ tất cả đơn vị của sản phẩm, kể cả khi chia nhiều dòng hoặc nhiều lần giao.

- Tài xế được phân công xem `GET /drivers/jobs/{job_id}/receipt`. Khi đã đến chỗ khách hoặc giao xong, tài xế gửi `POST /drivers/jobs/{job_id}/receipt/handoffs` với `order_item_id`, `quantity`, `photo_id`, `handoff_at`. Tải ảnh giai đoạn giao hàng của chuyến trước khi gửi. Báo cáo chờ xác nhận của người mua.
- Chủ đơn xem `GET /orders/{order_id}/receipt` và gửi `POST /orders/{order_id}/receipt/handoffs/{handoff_id}/confirm` với `quantity` và `handoff_at`. Nếu nhận được 0 đơn vị có thể bỏ thời điểm. Khớp số lượng và thời điểm tạo xác nhận `VERIFIED`. Chênh lệch chuyển sang `CONFLICT`. Từng sản phẩm có `eligible` và `received_confirmed_at`.
- Admin đọc `GET /admin/receipt/conflicts` hoặc `GET /admin/receipt/jobs/{job_id}`. Gửi `POST /admin/receipt/handoffs/{handoff_id}/resolve` với `decision` (`BUYER`, `DRIVER`, `REJECT`) và `reason`. Khi quyết định dùng số lượng cao hơn người mua đã xác nhận, kết quả tiếp tục chờ xác nhận của người mua.
- Tài xế đã lập chứng từ và vẫn phụ trách chuyến có thể gửi `POST /drivers/jobs/{job_id}/receipt/handoffs/{handoff_id}/corrections`. Admin có thể gửi `POST /admin/receipt/handoffs/{handoff_id}/corrections`. Cả hai dùng `handoff_at`, `photo_id`, `reason_code`, `reason`. Mỗi lần bàn giao đã xác minh được có một đề xuất đang chờ.
- Một Admin khác người đề xuất gửi `POST /admin/receipt/corrections/{proposal_id}/decision` với `approved` và `reason`. Phê duyệt giữ nguyên chứng từ gốc, cập nhật thời điểm hiệu lực và hạn sửa cho các yêu cầu tiếp theo. Người mua xem `GET /reviews/notifications` để đọc thông báo trong tài khoản khi hạn thực sự thay đổi.

## Tạo, chỉnh sửa và kiểm duyệt đánh giá

- Người mua xem `GET /orders/reviewable` và tạo đánh giá bằng `POST /products/{product_id}/reviews` với `order_id`, `rating` từ 1 đến 5 và `comment` tùy chọn. Mỗi người mua có một đánh giá cho mỗi sản phẩm trong mỗi đơn đủ điều kiện. Có thể gửi đánh giá đầu tiên sau khi hết hạn chỉnh sửa.
- `GET /reviews/me` trả đánh giá của người đang đăng nhập. `GET /admin/reviews` trả danh sách cho Admin. Hai đường dẫn nhận `offset` và `limit` (mặc định 50, tối đa 200). Mỗi dòng có `id`, `product_id`, `product_name`, `order_id`, `rating`, `comment`, `image_ids`, `state`, `receipt_verified`, `created_at`, `editable` và `expires_at` theo UTC.
- Tác giả gửi `PATCH /reviews/{id}` với `rating`, `comment` hoặc cả hai. Có thể sửa nhiều lần khi đánh giá đang hiển thị và máy chủ nhận yêu cầu **trước** `H + 30 × 24 giờ`. `comment: null` xóa nội dung. Hết hạn hoặc bị hạn chế trả `409`. Đánh giá của khách khác trả `404`. Thời điểm do thiết bị truyền vào không được dùng để gia hạn.
- Khi có ảnh, gửi `POST /products/{product_id}/reviews/with-images` hoặc `PATCH /reviews/{id}/with-images` dùng `multipart/form-data`. Gửi điểm, nội dung và các tệp trường `images`. Khi tạo gửi `order_id`. Khi sửa gửi `original_ids` (toàn bộ ID ảnh lúc mở bản sửa) và `keep_ids` (các ID muốn giữ), mỗi danh sách ngăn bằng dấu phẩy, chuỗi trống biểu thị tập rỗng. Tổng tối đa 5 ảnh JPEG, PNG hoặc WebP, tối đa 5 MB mỗi ảnh. Ảnh công khai ở `GET /reviews/{id}/images/{image_id}` khi đánh giá được công khai. Tác giả và Admin có thể dùng đường dẫn có hậu tố `/preview` để xem trong trang quản lý.
- Admin gửi `POST /admin/reviews/{id}/moderate` với `action` và `reason`. Dùng `HIDE` hoặc `DISABLE` cho đánh giá đang hiển thị, `RESTORE` cho đánh giá đang ẩn hoặc bị khóa, `DELETE` để ghi nhận xóa. `REJECT_RECOVERY` giữ trạng thái đã xóa. `RECOVER` yêu cầu `mistaken_deletion_approved: true`, lý do quyết định và đủ bằng chứng mua, nhận hàng ban đầu. Khôi phục sử dụng cùng ID và cùng hạn sửa. Tiêu chuẩn nghiệp vụ để xác nhận một lần xóa là nhầm và phạm vi phân quyền phê duyệt chi tiết vẫn chờ chủ dự án chốt.
- `GET /products/{id}/reviews` và `GET /products/{id}/reviews/summary` dùng cùng tập đánh giá công khai và đủ bằng chứng nhận hàng. `review_count` bằng kích thước tập này, `average_rating` là trung bình làm tròn một chữ số thập phân. Tập rỗng trả `0` và `null`. Hoàn tiền hoặc tranh chấp đơn thuần giữ nguyên quyền và điểm đánh giá. Xem [bằng chứng kiểm thử và hướng dẫn chuyển đổi SQLite](../docs/SC06_REVIEW_LIFECYCLE_ACCEPTANCE.md).

## Product receipt and review timing

- The assigned driver reads `/drivers/jobs/{job}/receipt` and posts `order_item_id`, `quantity`, `handoff_at` and `photo_id` as JSON to `/drivers/jobs/{job}/receipt/handoffs`. The photo must be eligible delivery evidence for that job.
- The order owner reads `/orders/{order}/receipt` and posts the actual quantity and timestamp to `/orders/{order}/receipt/handoffs/{leg}/confirm`. A zero quantity permits an omitted timestamp. Differences enter the Admin queue.
- Admin reads `/admin/receipt/conflicts` and `/admin/receipt/jobs/{job}`, then posts a decision and reason to `/admin/receipt/handoffs/{leg}/resolve`. When the driver reported more than the buyer acknowledged, choosing the driver report requests renewed buyer confirmation.
- An Admin may post a verified-time correction to `/admin/receipt/handoffs/{leg}/corrections`. The assigned driver may submit one for their own handoff under `/drivers/jobs/{job}/receipt/handoffs/{leg}/corrections`. Both require `handoff_at`, `photo_id`, `reason_code` and `reason`. A different Admin decides at `/admin/receipt/corrections/{id}/decision`, using `approved` and `reason`. The buyer may read changes to their review rights at `/reviews/notifications`.

### Password changes and delivery subscriptions

A successful authenticated password change returns the existing message plus `access_token` and `token_type`. Store the replacement token for the requesting session. Previous sessions receive HTTP 401 after commit. Password recovery via OTP revokes previous sessions and requires login. Existing sessions issued before v4.4 can continue until expiry or the next password change. Delivery subscriptions check current session and parcel access before sending each update.

### Delivery methods and parcel fees

The customer chooses `STANDARD` or `EXPRESS`. Express is shown as Giao nhanh and uses the approved Express distance table. Standard is shown as Giao tiêu chuẩn and costs 60% of that table for each shop parcel, rounded to the nearest whole đồng with half values rounded upward. `SCHEDULED` and `FAST` remain accepted for historical clients. The quote and checkout calculate the same per-parcel fee from the server's road distance. Standard permits grouping and has an owner-stated two-hour delivery target. Actual grouping, dispatch and target compliance require operational verification.
