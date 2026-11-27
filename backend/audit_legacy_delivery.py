"""List legacy delivery counts from PostgreSQL in a read-only transaction."""
import argparse
import json
import os

from sqlalchemy import bindparam, create_engine, text
from sqlalchemy.engine import make_url

from app.services.delivery_job_status import LEGACY_ATTESTATION, NOT_PICKED_UP, TERMINAL_JOB_STATUSES


AUDIT = """
WITH legacy AS (
    SELECT j.id,
           CASE WHEN j.status IN :terminal THEN 'closed'
                WHEN j.status IN :pending AND j.picked_up_at IS NULL THEN 'before_pickup'
                ELSE 'in_transit' END AS phase,
           EXISTS (SELECT 1 FROM delivery_events a
                    WHERE a.delivery_job_id = j.id AND a.event_type = :attestation) AS review_recorded
      FROM delivery_jobs j
      LEFT JOIN LATERAL (
          SELECT e.metadata ->> 'pickup_revision' AS revision
            FROM delivery_events e
           WHERE e.delivery_job_id = j.id AND e.event_type = 'CREATED'
           ORDER BY e.id LIMIT 1
      ) created ON true
     WHERE NULLIF(created.revision, '') IS NULL
)
"""


GRAB_BOOKINGS = """
WITH legacy AS (
  SELECT d.id AS delivery_id, d.seller_order_id, d.status AS delivery_status, d.provider_delivery_id,
         CASE
           WHEN NULLIF(trim(d.provider_delivery_id), '') IS NULL THEN 'unknown_booking_id'
           WHEN EXISTS (SELECT 1 FROM grab_webhook_events e WHERE e.delivery_id = d.id
                         AND e.disposition IN ('CANCEL_RECONCILIATION', 'MANUAL_CONFLICT', 'LEGACY_CONFLICT'))
             THEN 'review_required'
           WHEN d.status IN ('DELIVERED', 'FAILED', 'CANCELLED', 'EXPIRED') THEN 'closed'
           ELSE 'active'
         END AS phase
    FROM deliveries d
   WHERE d.provider = 'GRABEXPRESS'
)
"""


def audit(database_url, limit=0, *, grab_bookings=False, after_id=0):
    if make_url(database_url).get_backend_name() != "postgresql":
        raise ValueError("Legacy delivery audit requires PostgreSQL")
    query_args = {"terminal": tuple(sorted(TERMINAL_JOB_STATUSES)), "pending": NOT_PICKED_UP,
                  "attestation": LEGACY_ATTESTATION, "limit": limit}
    engine = create_engine(database_url)
    def statement(query):
        return text(AUDIT + query).bindparams(bindparam("terminal", expanding=True), bindparam("pending", expanding=True))
    try:
        with engine.begin() as connection:
            connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
            if grab_bookings:
                return _grab_inventory(connection, limit, after_id)
            counts = connection.execute(statement("""
                SELECT phase, review_recorded, count(*) AS count
                FROM legacy GROUP BY phase, review_recorded ORDER BY phase, review_recorded
            """), query_args).mappings()
            result = {"summary": [dict(row) for row in counts]}
            if limit:
                rows = connection.execute(statement("""
                    SELECT id AS job_id, phase, review_recorded
                    FROM legacy ORDER BY id LIMIT :limit
                """), query_args).mappings()
                result["sample"] = [dict(row) for row in rows]
            return result
    finally:
        engine.dispose()


def _grab_inventory(connection, limit, after_id):
    counts = connection.execute(text(GRAB_BOOKINGS + """
        SELECT phase, count(*) AS count FROM legacy GROUP BY phase ORDER BY phase
    """)).mappings()
    result = {"summary": [dict(row) for row in counts]}
    result["unlinked_callback_bookings"] = connection.execute(text("""
        SELECT count(DISTINCT e.booking_id) FROM grab_webhook_events e
        WHERE e.disposition = 'UNKNOWN_BOOKING'
          AND NOT EXISTS (SELECT 1 FROM deliveries d WHERE d.provider = 'GRABEXPRESS'
                          AND d.provider_delivery_id = e.booking_id)
    """)).scalar_one()
    if limit:
        rows = list(connection.execute(text(GRAB_BOOKINGS + """
            SELECT delivery_id, seller_order_id, delivery_status, provider_delivery_id, phase,
                   'seller-order-' || seller_order_id AS merchant_reference
            FROM legacy WHERE phase <> 'closed' AND seller_order_id > :after_id
            ORDER BY seller_order_id LIMIT :limit
        """), {"limit": limit + 1, "after_id": after_id}).mappings())
        result["open_bookings"] = [dict(row) for row in rows[:limit]]
        result["next_after_id"] = rows[limit - 1]["seller_order_id"] if len(rows) > limit else None
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, choices=range(0, 101), default=0, metavar="0-100",
                        help="show at most this many IDs, without addresses or personal information")
    parser.add_argument("--grab-bookings", action="store_true", help="inventory existing GrabExpress records")
    parser.add_argument("--after-id", type=int, default=0, help="next Grab inventory page cursor")
    args = parser.parse_args()
    url = os.environ.get("AUDIT_DATABASE_URL")
    if not url:
        print(json.dumps({"status": "BLOCKED_EXTERNAL", "code": "AUDIT_CONNECTION_MISSING"}))
        return 2
    try:
        result = audit(url, args.limit, grab_bookings=args.grab_bookings, after_id=args.after_id)
    except Exception as exc:
        print(json.dumps({"status": "FAILED", "error_type": type(exc).__name__}))
        return 1
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
