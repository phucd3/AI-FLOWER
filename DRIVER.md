# Driver Platform v3.5

Phase 3 adds a rule-based driver workflow to the existing shop-based delivery model. It keeps the existing `Delivery` and `SellerOrder` records and attaches one normalized `DeliveryJob` to each delivery. Seller Order, Shop, and Customer data are resolved through the existing relations rather than duplicated into job columns.

## Data model and migration

- `driver_profiles` extends existing users with role `DRIVER`, availability, workload/rating data, and optional coordinates.
- `delivery_jobs` has a unique FK to `deliveries`, a state, assignment/transition timestamps, an OTP hash and expiry, and rejected-driver IDs. A driver assignment references a profile.
- `delivery_events` is an append-only record of job state transitions.
- `driver_earnings` is a unique per-job ledger entry created on successful completion.
- `shops.driver_earning_rate` configures the driver share (default 80%). The remainder is recorded as the platform share; this does not initiate a payment or payout.

Existing Delivery rows are imported idempotently as `CREATED` jobs with a `LEGACY_IMPORTED` event. The startup upgrade and [`backend/migrate_v3_3_driver_platform.sql`](backend/migrate_v3_3_driver_platform.sql) preserve existing rows and do not reset the database volume. Review the SQL migration before applying it in a separately managed environment.

## Job lifecycle

`CREATED → SEARCHING_DRIVER → DRIVER_ASSIGNED → DRIVER_ACCEPTED → DRIVER_TO_SHOP → ARRIVED_AT_SHOP → PICKED_UP → ARRIVED_AT_CUSTOMER → COMPLETED`

Drivers can reject an offered job, returning it to dispatch with that profile excluded. Stale offers are eligible for reassignment after two minutes. Reassignment timeout checks currently run when drivers poll their job list; there is no background scheduler. Every accepted transition is checked against an explicit transition map and writes a `DeliveryEvent`.

When a seller marks an order READY, the job enters `SEARCHING_DRIVER` and dispatch attempts an assignment. Assignment uses database row locks so concurrent workers cannot assign the same job twice. Candidate ordering uses available driver/shop coordinates when both exist, then workload, rating, and stable profile ID. Shop coordinates are not currently part of this project data, so the active behavior uses the deterministic workload/rating/ID fallback.

The driver progresses through the states using the driver API. Completing a delivery requires a valid customer OTP; completion updates the related delivery/order state and writes the earning ledger once. A driver cannot progress another driver's job.

## HTTP API

All paths below are under `/api/v1` and use the existing bearer-token authentication.

| Purpose | Routes |
| --- | --- |
| Admin provisioning and read-only inspection | `POST /admin/drivers`, `GET /admin/drivers`, `GET /admin/delivery-jobs` |
| Driver profile, jobs, and availability | `GET /drivers/me`, `GET /drivers/jobs`, `GET /drivers/jobs/{job_id}`, `POST /drivers/status` |
| Driver job actions | `POST /drivers/jobs/{job_id}/accept`, `/reject`, `/arrived-shop`, `/picked-up`, `/arrived-customer`, `/complete` |
| Driver earning history | `GET /drivers/earnings` |
| Customer development OTP | `GET /orders/{order_id}/delivery-otp` |

Driver routes require role `DRIVER`; admin routes require admin authorization. The OTP route is restricted to the owning customer and only enabled in development. Customer order detail includes delivery job status/events for tracking; the frontend refreshes this data by polling. Seller order views show driver identity and assignment/pickup/delivery timing when available.

## OTP and security

The delivery OTP is a six-digit development code derived from server-side secret material, job ID, and expiry. Only a hash is stored with the job. It expires after 24 hours and permits five failed attempts. The development endpoint returns the code to the order-owning customer; no SMS or email delivery is implemented. Do not enable this endpoint in production.

All job mutations verify both the job state and driver ownership under a database lock. Dispatch and ledger uniqueness constraints provide additional protection against duplicate assignment and duplicate earnings.

## Frontend and verification

The `/driver` page provides availability, job list/detail, current delivery actions, history, earnings, and profile views. Customer order detail shows tracking events and the development OTP; seller views show assignment and fulfillment timing. Driver UI access is gated by the existing authenticated `DRIVER` role.

The Phase 3 verification run completed with:

- Backend pytest in the Docker environment: **29 passed**, including the existing multi-shop and PostgreSQL concurrency regressions and driver workflow/auth/OTP/earning tests.
- `python -m compileall -q app tests`: **passed**.
- Frontend `npm run build`: **passed** (non-fatal bundle-size advisory).
- Frontend `npm run smoke`: **passed**, including the Driver Dashboard route.
- Docker Compose image rebuild and service startup: **passed**; PostgreSQL healthy and API started.
- HTTP checks: `/health`, `/docs`, `/openapi.json`, frontend page, and frontend-origin API/CORS returned HTTP 200.

Run backend tests from the backend directory in the configured container with `python -m pytest tests -q`. No database reset is needed.

## Phase 3 MVP limitations (before v3.4)

- Shop coordinates are unavailable, so nearest-driver distance ranking is not active.
- Assignment timeout is checked on driver polling; there is no background job scheduler.
- OTP delivery is development-only; no SMS/email provider is connected.
- Earnings are a ledger split only; no payment or payout integration exists.
- No live GPS, WebSocket tracking, maps integration, or admin provisioning UI is included.

## Phase 4 location and realtime updates (v3.4), Phase 5 UX (v3.5)

The follow-on v3.4 phase adds optional Shop, customer address, order snapshot, and Delivery coordinates plus `DriverLocation` history. See [`LOCATION.md`](LOCATION.md) for the full data contract, Haversine provider abstraction, security boundaries, dispatch and quote policy, ETA formula, and migration details.

- Drivers send their own coordinates through `POST /api/v1/drivers/location`; the Driver Dashboard samples browser GPS every 20 seconds while `AVAILABLE` or `BUSY`. History writes are throttled to once per 15 seconds.
- Dispatch prioritizes located drivers, then distance, workload, rating, and stable ID. Drivers without location remain fallback candidates; unlocated shops cannot produce a distance ranking.
- A FastAPI lifespan worker checks expired two-minute offers every 15 seconds, in addition to the existing polling-triggered check.
- Customer tracking exposes assigned-driver coordinates only after assignment. Missing customer coordinates are marked `LOCATION_UNAVAILABLE` while event/status tracking remains usable.
- Express radius and quote distance are calculated server-side from saved/received coordinates; the legacy client `distance_km` is ignored for eligibility.
- ETA is an estimate from Haversine distance, configurable average speed and preparation minutes. There is no traffic or road routing data.
- Order Detail keeps REST polling as fallback and receives authenticated WebSocket delivery updates; customer, seller, driver, and admin visibility is scoped to their owned order/delivery IDs.
- Driver GPS reports permission, timeout, unsupported-browser, and device-error states. Customer delivery shows actual stored shop/driver/recipient coordinates when endpoint coordinates exist and otherwise marks `LOCATION_UNAVAILABLE`.
- `driver_locations` history is cleaned after the configurable retention period only for drivers without active/assigned jobs. Status events are retained; location timeline events are coalesced separately from sampled GPS history. See [`REALTIME_DELIVERY.md`](REALTIME_DELIVERY.md).
