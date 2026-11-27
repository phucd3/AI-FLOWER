# Realtime Delivery UX v3.5

## Delivery updates

`GET /api/v1/orders/{order_id}` remains the authoritative customer tracking read. The Order Detail page keeps its 10-second polling refresh and also opens `WS /api/v1/orders/{order_id}/delivery/stream`, passing the signed access token in the `Sec-WebSocket-Protocol` handshake with a `flowerai` marker. This keeps credentials out of request URLs and ordinary access logs. The socket sends small delivery status and location notifications; the page refreshes through the existing authenticated REST endpoint when one arrives. A dropped or unavailable socket falls back to polling without interrupting tracking.

The stream validates a signed access token and active user. Customers must own the order; sellers receive only delivery IDs belonging to their SellerOrders; drivers receive only their assigned delivery IDs; admins can view all deliveries on an existing order. Other users are rejected before the WebSocket is accepted. Location payloads omit customer phone/address and driver phone. Deployments must avoid logging handshake subprotocol headers and use TLS (`wss`) outside localhost. The stream manager is in-process; run a single API worker unless a shared pub/sub adapter is introduced. REST polling is the recovery and multi-worker-safe fallback.

## GPS and customer map

The driver dashboard requests device GPS only while `AVAILABLE` or `BUSY`, shows unsupported-browser, permission-denied, unavailable, and timeout states, and continues its existing periodic job refresh. It sends coordinates only from browser geolocation and validates coordinate ranges before upload.

Order Detail displays the real shop, driver, and recipient coordinates when present. If shop or recipient coordinates are incomplete, it displays `LOCATION_UNAVAILABLE` and preserves status/event tracking. The current visual is a coordinate-position schematic, not a road map or navigation route. It does not create coordinates from address text.

## Map and ETA providers

`MapProvider` defines `geocode`, `reverse_geocode`, `route`, `distance`, and `estimate_eta`. `HaversineMapProvider` is the configured offline fallback: it supports straight-line distance and speed-based ETA; geocoding and road routing are unavailable. No API keys or external route provider are configured. ETA is labeled as estimated and does not include traffic. Provider integrations may be supplied by replacing `MAP_PROVIDER`; route-aware distance or ETA should be used only when the provider returns them successfully.

## Event history and retention

Delivery state changes remain append-only `DeliveryEvent` records. GPS history is sampled no more than once per 15 seconds per driver. `DRIVER_LOCATION_UPDATED` timeline events are coalesced to at most one every five minutes per job (configurable with `LOCATION_EVENT_MIN_INTERVAL_SECONDS`), without coordinate values in event metadata. WebSocket notifications still send current updates and do not create a database event on every ping.

`LOCATION_RETENTION_DAYS` defaults to 30 and must be at least 1. `LOCATION_RETENTION_CLEANUP_INTERVAL_SECONDS` defaults to 86400 (daily; runtime minimum 60 seconds). The existing worker deletes only old rows in `driver_locations` for drivers without an active or assigned job. The cleanup is safe to retry, retains all delivery status events, and never deletes a database or volume. No schema migration is needed for Phase 5.

## Verification

Phase 5 keeps the REST polling endpoints and Phase 1–4 schemas. Verify with `python -m compileall -q app tests`, the backend pytest suite, frontend `npm run build` and `npm run smoke`, then check Compose health and `/health`. WebSocket ownership checks are covered in the driver integration test; the integration test uses the API host from `TEST_API_URL`.
