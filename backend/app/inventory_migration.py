"""Add nullable checkout reservation evidence without inferring legacy inventory sources."""
from sqlalchemy import inspect


def upgrade_inventory_reservation(connection):
    columns = {column["name"]: column for column in inspect(connection).get_columns("order_items")}
    if "inventory_reservation" not in columns:
        connection.exec_driver_sql("ALTER TABLE order_items ADD COLUMN inventory_reservation JSON NULL")
    else:
        column = columns["inventory_reservation"]
        if not column["nullable"] or str(column["type"]).upper() != "JSON":
            raise RuntimeError("Expected nullable JSON order_items.inventory_reservation")
