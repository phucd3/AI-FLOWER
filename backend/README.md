# AI FLOWER Marketplace Backend v1.9

FastAPI + PostgreSQL backend for a multi-vendor flower marketplace.

## Business flow
Customer → cart → choose delivery date/time → availability/capacity check → one payment → one customer order → split into Seller Orders → one Delivery record per Seller Order.

## Payment
COD is recorded as collected only after evidence has been submitted and an admin approves it. Wallet checkout debits the existing balance in the checkout transaction. Checkout offers Wallet and COD. Historical pending external payments are retained for reconciliation.

## Delivery
Each Seller Order receives its own delivery/tracking record. This supports a multi-seller cart without pretending products from different shops are one physical parcel.

### Internal delivery
The Seller marks the parcel ready, then the existing driver workflow handles assignment, pickup and photo-based completion or return. Use `ROAD_DISTANCE_PROVIDER=simulated_demo` only in the isolated demo for route estimates. VIETMAP is configured separately for verified motorcycle routing when approved.

For pre-cutover GrabExpress bookings, keep the callback signing secret in the backend secret store while a callback obligation exists. The [deployment runbook](../docs/DEPLOYMENT_RUNBOOK.md#kiểm-kê-grab-trước-cutover) covers the read-only inventory and reconciliation.

### AI demo features
- Buyer AI chat and image search are available from the AI page and product discovery flow.
- Seller product editor includes `AI viết mô tả`, which generates a draft description and selling highlights from the seller's catalog fields.
- Product detail includes an AI review summary at `GET /api/v1/products/{product_id}/reviews/summary`.
- Seller dashboard includes the AI Seller Copilot at `GET /api/v1/seller/ai/insights`, which uses the seller's own inventory, sales, and unread-message data.
- These AI features are explainable deterministic assistants for the course demo; they do not claim to be a hosted LLM and should be reviewed by the seller before publishing.

## Run

### Local DEV (explicit schema step)

Do not use `docker compose up --build` as the migration command. First provision a disposable PostgreSQL database reachable only on loopback, with a name beginning `ai_flower_dev_`. Keep its credentials and the required JWT/OTP secrets in local process environment or an approved local secret store; do not commit them.

From PowerShell, set `APP_ENV=development`, `AI_FLOWER_DEV_DATABASE_NAME` to the exact DEV database name, and `DATABASE_URL` plus the required secret settings through that local mechanism. Then run:

```powershell
Set-Location C:\AI-FLOWER\backend
python -m app.schema_upgrade --dev-database-name $env:AI_FLOWER_DEV_DATABASE_NAME
python -m uvicorn app.main:app --host 127.0.0.1 --port 8000
```

The schema command refuses non-development mode, a non-loopback database host, or a database name that does not exactly match the explicit DEV target. API import/startup does not run schema DDL; startup checks that the required ORM tables and columns already exist and exits with a schema-readiness error if they do not.

In a second terminal, set the frontend API base to the local API and run:

```powershell
Set-Location C:\AI-FLOWER\frontend
$env:VITE_API_BASE = 'http://127.0.0.1:8000/api/v1'
npm run dev -- --host 127.0.0.1
```

Only run seed operations against a separately verified disposable DEV database. The seed command applies the same exact-target and readiness guards. This procedure does not verify Docker Compose volumes, production configuration, or external services.

Swagger: http://127.0.0.1:8000/docs

### Legacy Compose

Both container entry points start the API directly. Schema preparation and any seed are separate, explicit operations. Retain the database volume and verify its target before use. The container build context includes only application Python sources, the Dockerfile and the runtime requirements. See [deployment runbook](../docs/DEPLOYMENT_RUNBOOK.md) before operating an existing installation.


## Important
Provide DATABASE_URL and three distinct runtime signing secrets through the approved configuration mechanism. Configuration validation stops startup if these required inputs are missing.


### v0.6 fixes
- Seed is idempotent: restarting Docker no longer crashes on duplicate categories/products/variants.
- Existing partial seed data is reused instead of inserted again.
- Cart lines are separated by selected options, so the same variant can be added with different add-ons.
- Checkout rejects invalid/stale option IDs instead of silently ignoring them.
- Python compile and seed idempotence tests pass in a SQLite test harness.



### v0.7 fix
- Seed handles old demo databases where a globally unique SKU already belongs to another product.
- Instead of crashing/restarting, it creates a deterministic safe SKU such as `FLOWER-1-STD-P12`.
- This avoids requiring the user to delete the PostgreSQL volume.


### v0.8 fixes
- Migrates legacy demo emails such as `customer@flowerai.local` and `seller@flowerai.local` to valid email addresses without deleting user data.
- Fixes `/api/v1/auth/me` response validation for old demo accounts.
- Updates `/`, `/health`, and FastAPI metadata to version 0.8.0.


### v1.2 – AI Chat foundation
- Adds `POST /api/v1/ai/chat` as the central AI-chat API for Vietnamese product discovery.
- Returns intent, natural-language reply, product cards, and quick suggestions.
- Works without an external AI key using deterministic search; this is the safe baseline before connecting an LLM/vision provider.
- The frontend can keep conversation history and send it in the `conversation` field.
- Future LLM/vision integration can replace the internal matching logic while keeping the same response contract.

## v1.2 AI Chat upgrade
- Context-aware follow-up questions such as “thế ngày mai thì sao?”
- Parses flower type, color, occasion, budget and requested delivery date.
- Product cards include price range, rating, review count, stock/capacity and delivery availability.
- Comparison intent returns structured comparison criteria.
- Persistent databases are upgraded non-destructively with product rating/review_count columns.
- No external LLM key is required for this deterministic reasoning layer; it can later be replaced by an LLM without changing the frontend contract.


## v1.2 additions
- POST /api/v1/ai/image-search: Visual Search beta from uploaded images.
- Context-aware AI follow-ups: previous product IDs are carried through conversation.
- Follow-up ranking for cheaper / more reviews / higher rating / product N.
- AI text and image context is limited to 40 messages and recommendations exclude inactive products, shops and variants.
- Visual Search validates image media type, decodability and an 8MB upload limit before analysis.


## v1.5 fixes
- Fixed `/api/v1/ai/chat` 500 error caused by `asks_delivery`/`asks_reviews` being referenced before assignment.
- Improved Vietnamese normalization, including `đ/Đ`, so phrases such as `đỏ`, `đánh giá`, and `nhiều đánh giá hơn` are parsed correctly.
- Follow-up questions now prioritize attributes explicitly mentioned in the current message while retaining previous context when appropriate.
- Improved price/review/rating follow-up sorting.
- Frontend v1.5 isolates AI Chat typography from remote Google Fonts with a stable Vietnamese-capable system font stack.


## v1.5 — Location-aware marketplace
- Shops have city and district fields.
- `GET /api/v1/shops?city=...&q=...` supports city/province and shop-name search.
- `GET /api/v1/products?city=...` filters products by shop city.
- AI Chat understands requests such as “hoa ở Hà Nội”, “shop ở Hồ Chí Minh”, “hoa ở Đà Nẵng”.
- Demo seed includes marketplace shops in Hà Nội, Hồ Chí Minh, Đà Nẵng and Cần Thơ.
- Existing PostgreSQL volumes are upgraded non-destructively with `ALTER TABLE ... IF NOT EXISTS`.


## v1.6 — Direct messaging
- Customer can start a conversation with a shop from product detail.
- Customer and seller can exchange messages in a persistent inbox.
- Conversations are tied to customer + shop.
- Seller sees customer conversations for their own shops only.
- Messages use simple 3-second polling for now; a future version can upgrade to WebSocket/realtime push.


## v1.7 — Product-only direct messaging
- Customer ↔ shop direct chat is restricted to product/service topics only.
- Backend blocks phone numbers, email, URLs, social accounts, shop addresses, and off-platform payment/contact details.
- Frontend mirrors the common checks for immediate feedback.
- Chat UI no longer shows shop city/district/address.
- No database reset is required.

## v1.9 — Product commerce chat
- Customer can send a selected product + variant + quantity + add-ons directly into the customer ↔ shop chat.
- Seller can turn a shared product into a quote with a final per-item price.
- Customer can accept a pending quote; the agreed price is stored as a custom cart price and the item is added to the cart.
- Customer is then sent to the normal AI FLOWER checkout flow, so address/payment/order data stays inside the marketplace.
- Product/quote messages are restricted to products belonging to the conversation's shop.
- The existing product-only chat policy remains enforced on normal text messages.
- No database reset is required; run `migrate_v1_8.sql` on an existing PostgreSQL volume, or let `Base.metadata.create_all` create missing columns only on a fresh database. For an existing database, use the migration file.


## v1.9 Seller Management
- `GET /api/v1/seller/shop`
- `PUT /api/v1/seller/shop`
- `GET /api/v1/seller/products`
- `POST /api/v1/seller/products`
- `PUT /api/v1/seller/products/{id}`
- `DELETE /api/v1/seller/products/{id}` (soft-hide)

Seller can maintain shop location/service area/delivery settings and product variants, stock, pre-order rules and add-ons.


### Delivery windows v2.1
Checkout now uses one-hour delivery windows (for example 17:00-18:00) instead of the previous two-hour windows. Existing order history is preserved.

### v2.3 Wishlist persistence
- Favorites are persisted per authenticated customer in the `wishlists` table.
- `GET /api/v1/wishlist` returns saved active product IDs.
- `POST /api/v1/wishlist/{product_id}` saves an active product.
- `DELETE /api/v1/wishlist/{product_id}` removes a saved product.
- Run `migrate_v2_3.sql` for an existing PostgreSQL database; fresh databases create the table automatically.

### Semantic search status — Phase 6A
- PostgreSQL now has pgvector and `POST /api/v1/ai/search` performs versioned vector retrieval when an embedding provider is configured and indexed.
- The current local `.env` has no provider configured, so local AI requests report and use deterministic fallback.
- Keep `/api/v1/ai/chat`, the catalog Search page, and image color matching accurately described as deterministic when that is the active retrieval mode.

### v2.4 Inventory batches and FEFO
- Sellers can manage batches through `GET/POST /api/v1/seller/variants/{variant_id}/batches`.
- `POST /api/v1/seller/batches/{batch_id}/waste` records remaining inventory as waste/shrinkage.
- Checkout uses earliest-expiry-first (FEFO) allocation for variants that have at least one batch. Expired, depleted and wasted batches are excluded.
- Variants without batches retain the legacy `stock_quantity` behavior; aggregate stock is not combined with batch stock.
- Run `migrate_v2_4.sql` on an existing PostgreSQL database. Fresh databases create the table automatically.

### v2.5 Email OTP authentication
- New accounts start in `PENDING_EMAIL` and must verify a six-digit OTP sent by SMTP email before login.
- `POST /api/v1/auth/verify-email` verifies registration; `POST /api/v1/auth/resend-verification` resends it.
- `POST /api/v1/auth/forgot-password` and `POST /api/v1/auth/reset-password` provide email OTP password recovery.
- Configure Gmail/Google Workspace SMTP with an App Password using `SMTP_USERNAME`, `SMTP_PASSWORD`, and `MAIL_FROM`; never use the normal Gmail password or commit these values.
- Run `migrate_v2_5.sql` on an existing PostgreSQL database. Fresh databases create the new column and table automatically.

### v3.1 — Shop-based order fulfilment
- Checkout now creates one Seller Order and one Delivery per shop, including when a seller owns multiple shops.
- `seller_orders.shop_id`, `order_items.shop_id`, and `deliveries.shop_id` preserve the shop assignment. Capacity reservations are counted per shop.
- The startup schema upgrade and `migrate_v3_1_shop_based_orders.sql` backfill legacy records from OrderItem → Product → Shop only when a Seller Order maps to one shop owned by that seller. Migration stops without guessing if historical items span multiple shops or cannot be mapped; resolve/split those records manually, then restart.
- Order and seller-order responses add `shop_id` (and seller-facing responses add `shop_name`) while retaining existing fields.
- Verify with `python -m pytest tests -q`; the PostgreSQL integration suite includes a same-seller, two-shop checkout through the API.

### v3.2 — Shop delivery engine
- `delivery_slots` stores active one-hour time windows per shop, with nullable per-slot capacity (null inherits `shops.hourly_delivery_capacity`). Default slots are inserted as bootstrap data for shops without an existing schedule; runtime availability reads the database configuration.
- `GET/PUT /api/v1/seller/shop/delivery-slots` lets a seller inspect and update slot activation/capacity. Omitted slots are disabled (not deleted) to preserve the schedule history represented by deliveries.
- `shops` now configures `express_enabled`, `express_radius_km`, `express_fee`, `express_capacity`, `fast_enabled`, and `scheduled_enabled`. `express_fee` is an added fee on top of the default delivery fee, preserving the former Express charge behavior.
- `STANDARD` remains accepted and follows scheduled delivery. `SCHEDULED`, `FAST`, and `EXPRESS` are also accepted. Quote/slot APIs return configured per-shop availability; full schedules return alternatives. Slot capacity and Express capacity are serialized by locking the shop row during reservation.
- Run `migrate_v3_2_shop_delivery_config.sql` on an existing PostgreSQL database. Startup schema upgrade is idempotent and preserves existing rows/configuration.

## Phase 3 — Driver Platform v3.3
- Driver accounts have `role=DRIVER` and a separate `driver_profiles` row. Admin provisions a driver with `POST /api/v1/admin/drivers`; driver sign-in uses the existing login flow.
- `delivery_jobs.delivery_id` is a unique FK to Delivery. Seller Order, Shop and Customer are read through the normalized Delivery → SellerOrder / Shop and SellerOrder → Order relations; driver assignment references `driver_profiles`. `delivery_events` records every DeliveryJob transition.
- A Seller Order becoming READY starts rule-based dispatch. Candidate ranking uses real driver/shop coordinates when both are available, then workload, rating and stable profile ID; since Shop has no coordinates in the current data, dispatch uses deterministic fallback. A two-minute assignment timeout is reapplied opportunistically when drivers poll job lists; there is no background scheduler yet.
- Drivers use `GET /api/v1/drivers/me`, `GET /api/v1/drivers/jobs`, `GET /api/v1/drivers/jobs/{job_id}`, job accept/reject and progress routes, `POST /api/v1/drivers/status`, and `GET /api/v1/drivers/earnings`. Customer and seller roles receive 403 on driver routes; job ownership is checked on every mutation.
- Delivery OTP is DEV-only. `GET /api/v1/orders/{order_id}/delivery-otp` is owner-only and returns a derived 6-digit code after assignment. Only a hash is stored; OTP expires after 24 hours and allows five attempts. No SMS is sent.
- Completion writes a unique earning ledger entry. `shops.driver_earning_rate` defaults to 80%; the ledger splits customer delivery fee into driver and platform amounts. No payment or payout is made.
- Customer order detail polls job status/events and shows the development OTP. Seller order data includes driver identity and assignment/pickup/delivery timestamps; admin can inspect drivers and jobs.
- Apply `migrate_v3_3_driver_platform.sql` to an existing DB. Startup upgrade is idempotent, imports existing Delivery rows as CREATED jobs, and does not delete old rows or reset the volume.

## Phase 4 — Location, realtime delivery, and smart dispatch v3.4
- Shop, saved customer address, order snapshot, and Delivery support nullable real coordinates. Drivers post their own GPS to `POST /api/v1/drivers/location`; sampled history is stored in `driver_locations` (15-second write throttle; dashboard polls every 20 seconds while online).
- Offline Haversine distance uses the `MapProvider` interface. Dispatch ranks located drivers by distance, then workload/rating; drivers without location remain fallback candidates. A lightweight FastAPI lifespan worker checks two-minute offers every 15 seconds.
- Delivery quotes and checkout calculate distance server-side. Express requires coordinates and enforces the shop radius; missing coordinates report `LOCATION_UNAVAILABLE`. Existing status tracking and non-Express fallback work without coordinates.
- ETA uses configurable `DELIVERY_AVERAGE_SPEED_KMH` (default 20) and `DELIVERY_PREPARATION_MINUTES` (default 0); it is an estimate without route/traffic data.
- Apply `migrate_v3_4_location_realtime.sql` to an existing database. Startup migration is idempotent; it adds nullable fields and history tables without deleting or guessing historical coordinates. See project `LOCATION.md` for the full contract.

## Phase 6A — AI semantic search v4.0
- `POST /api/v1/ai/search` adds configurable text embeddings and PostgreSQL pgvector candidate ranking while retaining `/api/v1/ai/chat` as the deterministic fallback.
- PostgreSQL stays on the existing 16.15/trixie runtime using `pgvector/pgvector:0.8.7-pg16-trixie`; additive schema upgrade creates the vector extension/table/index without deleting the current named data volume.
- Set optional `AI_EMBEDDING_*` values in `.env`, then call the admin-only `/api/v1/admin/ai/product-embeddings/reindex` in batches. Blank provider settings or an empty index intentionally keep deterministic fallback active.
- Product search enforces backend budget, city/shop, flower/color/occasion, variant stock/preorder, delivery slot/capacity, and Express radius constraints. Customer PII is not sent to the embedding provider.
- Image search remains local color matching. See [AI_SEMANTIC_SEARCH.md](../AI_SEMANTIC_SEARCH.md) for provider, migration, API, privacy, fallback, and verification details.
