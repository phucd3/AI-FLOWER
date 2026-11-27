from sqlalchemy import create_engine, inspect

from app.dispatch_migration import upgrade_dispatch


def test_dispatch_schema_upgrade_is_additive_and_repeatable_on_disposable_sqlite():
    engine = create_engine("sqlite:///:memory:")
    try:
        with engine.begin() as connection:
            connection.exec_driver_sql("CREATE TABLE orders (id INTEGER PRIMARY KEY)")
            connection.exec_driver_sql("CREATE TABLE deliveries (id INTEGER PRIMARY KEY)")
            connection.exec_driver_sql("CREATE TABLE delivery_jobs (id INTEGER PRIMARY KEY)")
            upgrade_dispatch(connection)
            upgrade_dispatch(connection)
            assert {"confirmed_at"} <= {column["name"] for column in inspect(connection).get_columns("orders")}
            assert {"sla_started_at", "sla_deadline_at", "sla_delivered_at", "sla_breached"} <= {
                column["name"] for column in inspect(connection).get_columns("deliveries")}
            assert {"route_eta_minutes", "route_eta_at"} <= {
                column["name"] for column in inspect(connection).get_columns("delivery_jobs")}
            assert connection.exec_driver_sql("PRAGMA integrity_check").scalar_one() == "ok"
    finally:
        engine.dispose()
