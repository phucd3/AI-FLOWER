# Location and Smart Dispatch (v3.5)

Phase 4 established optional real coordinates, driver location updates/history, offline distance calculations, estimated delivery time, and deterministic dispatch. Phase 5 adds realtime delivery UX and configurable history retention. Coordinates are never inferred from a city/district fallback. Existing address text and city/district fields remain intact; old rows retain `NULL` coordinates and can still be tracked by status.

## Coordinate storage

- `shops.latitude`, `shops.longitude`, `shops.location_updated_at`: seller-managed shop location. Sellers enter the coordinate pair in the Shop form. Leaving either coordinate blank does not invent or derive it from the address.
- `customer_addresses.latitude`, `customer_addresses.longitude`: optional coordinates on a saved customer address. The existing address, city, and district fields remain unchanged and old addresses migrate with `NULL` coordinates.
- `orders.shipping_latitude` / `shipping_longitude` and `deliveries.recipient_latitude` / `recipient_longitude`: checkout snapshots, so an order retains the coordinates used at the time it was placed.
- `driver_profiles.current_lat` / `current_lng` / `location_updated_at`: latest location from the authenticated driver's device.
- `driver_locations`: sampled history keyed by driver, with coordinates and `recorded_at`. The API refreshes the current position on each call and writes history at most once per 15 seconds; location timeline events are coalesced to at most once per five minutes per job. The dashboard sends updates every 20 seconds while the driver is online (`AVAILABLE` or `BUSY`). Cleanup removes only samples older than `LOCATION_RETENTION_DAYS` (default 30) for drivers without an active/assigned job. Delivery state events remain untouched. Cleanup is idempotent and runs from the existing worker at `LOCATION_RETENTION_CLEANUP_INTERVAL_SECONDS` (default daily).

All coordinate inputs enforce latitude −90..90 and longitude −180..180 at the API boundary; database checks enforce the same ranges. Partial coordinate pairs are treated as unavailable for distance calculations.

## Driver location and tracking permissions

`POST /api/v1/drivers/location` accepts `{ "latitude": 21.03, "longitude": 105.83 }`. The bearer token identifies the driver profile; clients cannot select another driver ID. A location event (`DRIVER_LOCATION_UPDATED`) is written for that driver's active assigned job(s), without placing coordinates in event metadata.

Driver coordinates are included in customer/seller delivery data only when a DeliveryJob has an assigned driver. Customer order routes filter by the authenticated customer; seller order routes filter by the seller's own SellerOrders/shops; admin driver/job read routes remain admin-only. An unassigned job never exposes any driver's coordinates.

If the order's customer destination has no saved coordinates, the Delivery and Job report `LOCATION_UNAVAILABLE`; the existing order status/events still support tracking. Location is not required to load customer tracking.

## Distance provider abstraction

`app.services.location_service.MapProvider` defines `geocode`, `reverse_geocode`, `route`, `distance`, and `estimate_eta`. `HaversineMapProvider` is the current offline fallback. It calculates straight-line great-circle distance locally using Earth's mean radius; geocoding and road routing return unavailable. No external map/routing provider is configured. A configured provider can be injected behind this contract without changing dispatch or quote callers.

Dispatch distance is driver current coordinates → Shop coordinates, matching the pickup-first assignment model. If either endpoint is missing, that driver is put in the no-location fallback group. Existing frontend map/geocoder previews do not participate in backend distance, dispatch, or radius decisions.

## Smart dispatch MVP

Dispatch filters to `AVAILABLE` profiles and locks eligible profile rows while selecting one. Located candidates rank before candidates without GPS; candidates then rank by weighted distance, workload, rating, and stable profile ID. `DispatchWeights` keeps the distance, workload, and rating factors configurable in `app.services.dispatch_service`; the default ordering gives nearest distance priority, workload as the next tie-break, then higher rating.

A rejected profile is stored on that job and skipped on the next offer. An offer expires after two minutes. The FastAPI lifespan worker checks every 15 seconds and reassigns the locked job; driver job polling also runs the same idempotent check. A unique job/delivery relation and row locks continue to ensure one active assignment per job.

## Estimated ETA

`estimate_eta` calculates:

`travel_minutes = ceil(distance_km / average_speed_kmh × 60)`

`estimated_minutes = travel_minutes + preparation_minutes`

The default configuration is 20 km/h and 0 extra preparation minutes; set `DELIVERY_AVERAGE_SPEED_KMH` and `DELIVERY_PREPARATION_MINUTES` to adjust it. These are operational estimates without routing, road network, or traffic data. API and frontend label them as estimated ETA, not real-time traffic ETA. A configured route provider can supply road distance/time behind the provider contract. Where coordinates are missing, quote retains the previous mode-specific ETA range and reports `LOCATION_UNAVAILABLE`.

## Express radius and quote

`GET /api/v1/delivery-quote` accepts customer address ID (preferred for a saved address) or a latitude/longitude pair. For a saved address, the backend loads coordinates only when that address belongs to the authenticated customer. It calculates Shop → customer Haversine distance itself and ignores legacy client-supplied `distance_km` for eligibility.

Express is eligible only if the shop enables it and both real endpoints are present. The backend compares the calculated distance with `express_radius_km`, falling back to `delivery_radius_km` if no Express-specific radius is set. Missing coordinates produce `LOCATION_UNAVAILABLE`; out-of-radius locations produce `OUTSIDE_RADIUS`. Checkout repeats these checks server-side, so quote parameters cannot bypass the radius. Standard/Fast/Scheduled delivery retain the existing city/slot fallback when precise coordinates are not available.

Quote includes delivery type, calculated distance when available, estimated minutes, fee, availability, and reason. `orders` and `deliveries` persist calculated distances rather than the legacy client value.

## Migration and verification

`backend/migrate_v3_4_location_realtime.sql` adds nullable coordinate/timestamp columns and the history table/indexes/checks. It is idempotent and backward-compatible. Startup upgrade applies the same schema changes. Existing records are not deleted, assigned guessed coordinates, or reset. No database volume reset is required.

The Phase 4 test suite covers coordinate validation, Haversine distance, dispatch ordering and missing-location fallback, Express radius policy, ETA math, nearest-driver selection, rejection and timeout reassignment, location event/history, API authorization, single-winner assignment concurrency, and Phase 1–3 regression tests.
