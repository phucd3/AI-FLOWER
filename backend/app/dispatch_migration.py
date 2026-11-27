"""Add immutable Standard delivery SLA and route evidence fields."""

from sqlalchemy import inspect


def upgrade_dispatch(connection):
    additions = {
        "orders": {"confirmed_at": "TIMESTAMP NULL"},
        "deliveries": {
            "sla_started_at": "TIMESTAMP NULL",
            "sla_deadline_at": "TIMESTAMP NULL",
            "sla_delivered_at": "TIMESTAMP NULL",
            "sla_breached": "BOOLEAN NOT NULL DEFAULT FALSE",
        },
        "delivery_jobs": {"route_eta_minutes": "INTEGER NULL", "route_eta_at": "TIMESTAMP NULL"},
    }
    inspector = inspect(connection)
    for table, columns in additions.items():
        if table not in inspector.get_table_names():
            raise RuntimeError(f"Required dispatch table is missing: {table}")
        known = {column["name"] for column in inspector.get_columns(table)}
        for name, ddl in columns.items():
            if name not in known:
                connection.exec_driver_sql(f'ALTER TABLE "{table}" ADD COLUMN "{name}" {ddl}')
    for table, name in (("orders", "confirmed_at"), ("deliveries", "sla_started_at"), ("deliveries", "sla_deadline_at")):
        connection.exec_driver_sql(f'CREATE INDEX IF NOT EXISTS "ix_{table}_{name}" ON "{table}" ("{name}")')
