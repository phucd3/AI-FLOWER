# Front-end ↔ Backend API Contract (v0.3)

Base URL: `/api/v1`

## AI Chat and semantic search
`POST /ai/search` is used by the signed-in customer AI chat. Its request keeps the existing conversation fields and may include an owner-checked `address_id` for Express eligibility:
```json
{
  "message": "Hoa sinh nhật dưới 500k",
  "conversation": [],
  "max_products": 6,
  "address_id": 12
}
```
The response retains the AI chat fields (`reply`, `intent`, `products`, `shops`, `suggestions`, `comparison`) and adds `retrieval_mode` (`semantic` or `deterministic_fallback`) plus `semantic_enabled`. Product cards may include `relevance_score`, `eligible_to_order`, `eligibility_reason`, and `matched_constraints`. The UI labels fallback responses as fallback.

`POST /ai/chat` remains available with the same `message`, `conversation`, and `max_products` request. The frontend uses it when `/ai/search` is missing or the user cannot use its customer-only route, preserving older and guest chat behavior.

The backend applies catalog, variant stock/preorder, budget, city/shop, parsed flower/color/occasion, date, slot/capacity, and Express-radius checks after vector retrieval. It is the source of truth for orderability. An Express request without an owned address with coordinates is returned as unverified/ineligible.

## AI Image Search
`POST /ai/image-search`
- `multipart/form-data`: `file` and optional JSON `conversation`.
- Image search remains local palette/color matching and keyword filtering; it does not use vision embeddings or claim semantic image search.

## Existing deterministic fallback
`POST /ai/chat` stays in service when the embedding endpoint is absent or fails. Legacy `/products` search and the Search page remain deterministic catalog keyword/filter flows.

## Products
- `GET /products?q=&category=&min_price=&max_price=&seller_id=`
- `GET /products/{id}`

## Cart
- `GET /cart`
- `POST /cart/items`
- `PATCH /cart/items/{id}`
- `DELETE /cart/items/{id}`

## Orders
- `POST /orders`
- `GET /orders`
- `GET /orders/{id}`

## Design rule
Text search, image search and future voice input should all normalize into the same AI conversation contract so the AI can preserve context.


## Fulfillment / Delivery
- `GET /api/v1/products/{product_id}/availability?delivery_date=YYYY-MM-DD` checks each variant's earliest date and daily capacity.
- `POST /api/v1/orders/checkout` accepts `requested_delivery_date`.
- Checkout offers **Giao tiêu chuẩn** (`STANDARD`) and **Giao nhanh** (`EXPRESS`). Older `SCHEDULED` and `FAST` records display the corresponding current names. Unknown values display an unspecified method. A standard parcel may be grouped, targets delivery within two hours, and costs 60% of the fast tariff for that parcel's road distance. Checkout uses the API quote for the payable amount.
- Shop settings expose the two availability switches and their capacity settings. Saving the profile sends neither delivery fees nor the historical `fast_enabled` switch.

### Shop-based order response fields
- Checkout still returns one customer order and one payment. Its `seller_orders` array contains one row per shop, including when multiple shops belong to the same seller.
- `seller_orders[].shop_id`, `seller_orders[].shop_name`, `seller_orders[].delivery.shop_id`, and `seller_orders[].delivery.shop_name` identify the fulfilment shop. Each `items[]` entry also includes `shop_id` so clients can group product rows under the matching Seller Order.
- Existing response fields and routes are retained.
- Variant fields: `availability_type` (`IN_STOCK`, `PRE_ORDER`, `FLEXIBLE`), `minimum_preorder_days`, `preparation_time_days`, `daily_capacity`.

## Driver Dashboard
- `/driver` is restricted to the `DRIVER` role and contains overview/current job, jobs, history, earnings and profile panels.
- Driver requests use `/api/v1/drivers/*`; accepted/progress actions are available only for the assigned job state.
- Customer order detail subscribes to delivery updates and also polls for job events. Drivers attach evidence during pickup, delivery and return.
- Seller order responses include driver identity/status and assignment, pickup and delivered times. Admin read APIs expose drivers and jobs.

The Seller, Driver and Admin screens distinguish pickup advances, buyer payments and returned advances. See the [cash settlement API contract](../backend/docs_API_CONTRACT.md#cash-settlement-and-returned-parcels-20-november-2026) for paths, amounts and confirmation rules.

## Product receipt

Driver job details and history show receipt forms for individual order lines. The driver enters the quantity, actual local handoff time and an uploaded delivery photo. Order detail lets the buyer confirm or correct the proposed quantity and time for each handoff. A buyer who received zero can report this without supplying a time. The receipt view displays verified quantities and outstanding conflicts.

The delivery tab in Admin lists conflicting handoffs and pending corrections. An Admin can reconcile a conflict with a reason. The original driver or an Admin can propose a documented correction to a verified time. A different Admin account approves or rejects the proposal. Dates travel as ISO timestamps with offsets and display in local time.

## Location and delivery tracking v3.4
- `POST /api/v1/drivers/location` accepts the authenticated driver's `latitude` and `longitude`; browser GPS is sampled every 20 seconds while online. Driver history is stored in `driver_locations` with a 15-second write throttle.
- Seller Shop settings include optional coordinates. Customer saved addresses and checkout can include optional coordinates; missing coordinates remain unset and tracking continues by status/events.
- Customer order tracking exposes assigned driver coordinates only after assignment. Delivery events include a compact `DRIVER_LOCATION_UPDATED` marker.
- Delivery quote takes `address_id` or customer `latitude`/`longitude`; backend calculates distance and Express radius. Legacy client `distance_km` is ignored for eligibility. Response values include `distance_km`, `estimated_minutes`, `delivery_type`, `fee`, `availability`, and `reason`.
- ETA is an estimate using configured average speed and preparation minutes; traffic and road routing are not included.
