"""Upgrade the review journal and derived rating cache in one caller-owned transaction."""
import re

from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.models import Product, Review, ReviewEvent, ReviewImage
from app.inventory_migration import upgrade_inventory_reservation
from app.services.review_service import rebuild_product_reviews


def sqlite_nullable_rating(connection):
    ddl = connection.exec_driver_sql("SELECT sql FROM sqlite_master WHERE type='table' AND name='products'").scalar_one()
    # Only transform the known column declaration. Preserve all other columns,
    # constraints, and custom indexes/triggers verbatim.
    rating = re.compile(r'(?im)(^\s*|\(\s*|,\s*)("?rating"?\s+NUMERIC\s*\(\s*2\s*,\s*1\s*\))(?:\s+(?:DEFAULT\s+\(?[\d.]+\)?|NOT\s+NULL))*')
    new, count = rating.subn(r"\1\2", ddl)
    if count != 1:
        raise RuntimeError("Unrecognized products.rating declaration")
    review_count = re.compile(r'(?im)(^\s*|\(\s*|,\s*)("?review_count"?\s+INTEGER)(?:\s+(?:DEFAULT\s+\(?[\d]+\)?|NOT\s+NULL))*')
    new, count = review_count.subn(r"\1\2 DEFAULT 0 NOT NULL", new)
    if count != 1:
        raise RuntimeError("Unrecognized products.review_count declaration")
    if new == ddl:
        return
    new, count = re.subn(r'(?i)^CREATE\s+TABLE\s+"?products"?\s*\(', 'CREATE TABLE products_review_upgrade (', new)
    if count != 1:
        raise RuntimeError("Unrecognized products table declaration")
    schema = connection.exec_driver_sql("""SELECT sql FROM sqlite_master WHERE tbl_name='products'
        AND type IN ('index','trigger') AND sql IS NOT NULL ORDER BY type, name""").scalars().all()
    columns = [r[1] for r in connection.exec_driver_sql("PRAGMA table_xinfo(products)") if not r[6]]
    names = ",".join('"' + name.replace('"', '""') + '"' for name in columns)
    values = ",".join('COALESCE("review_count",0)' if name == 'review_count' else '"' + name.replace('"', '""') + '"' for name in columns)
    connection.exec_driver_sql(new)
    connection.exec_driver_sql(f"INSERT INTO products_review_upgrade ({names}) SELECT {values} FROM products")
    connection.exec_driver_sql("DROP TABLE products")
    connection.exec_driver_sql("ALTER TABLE products_review_upgrade RENAME TO products")
    for statement in schema:
        connection.exec_driver_sql(statement)


def upgrade_reviews(connection):
    sqlite = connection.dialect.name == "sqlite"
    if sqlite:
        if connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one():
            raise RuntimeError("Disposable SQLite copy must temporarily suspend FK actions during table rebuild")
        sqlite_nullable_rating(connection)
    elif connection.dialect.name == "postgresql":
        # The caller's transaction also protects the initial aggregate rebuild.
        connection.exec_driver_sql("LOCK TABLE products, reviews IN SHARE ROW EXCLUSIVE MODE")
        connection.exec_driver_sql("ALTER TABLE products ALTER COLUMN rating DROP NOT NULL")
        connection.exec_driver_sql("ALTER TABLE products ALTER COLUMN rating DROP DEFAULT")
        connection.exec_driver_sql("UPDATE products SET review_count=0 WHERE review_count IS NULL")
        connection.exec_driver_sql("ALTER TABLE products ALTER COLUMN review_count SET DEFAULT 0")
        connection.exec_driver_sql("ALTER TABLE products ALTER COLUMN review_count SET NOT NULL")
    else:
        raise RuntimeError("Unsupported database for review migration")
    session_column = next((c for c in inspect(connection).get_columns("users") if c["name"] == "session_version"), None)
    if session_column is None:
        connection.exec_driver_sql("ALTER TABLE users ADD COLUMN session_version VARCHAR(32) NULL")
    elif not session_column["nullable"] or str(session_column["type"]).upper() != "VARCHAR(32)":
        raise RuntimeError("Expected nullable users.session_version VARCHAR(32)")
    ReviewEvent.__table__.create(connection, checkfirst=True)
    ReviewImage.__table__.create(connection, checkfirst=True)
    # The current OrderItem mapping loads reservation evidence when validating a legacy purchase.
    upgrade_inventory_reservation(connection)
    cols = {col["name"]: col for col in inspect(connection).get_columns("products")}
    if not cols["rating"]["nullable"] or cols["rating"]["default"] is not None:
        raise RuntimeError("Expected nullable products.rating without a default")
    if cols["review_count"]["nullable"] or cols["review_count"]["default"] != "0":
        raise RuntimeError("Expected non-null products.review_count with default 0")
    with Session(connection) as db:
        # Historical reviews survive the change. Verify each against actual purchase/receipt
        # evidence; legacy averages and product defaults cannot establish a verified review.
        db.execute(Product.__table__.update().where(~select(Review.id).where(
            Review.product_id == Product.id).exists()).values(rating=None, review_count=0))
        has_reviews = select(Review.id).where(Review.product_id == Product.id).exists()
        products = db.scalars(select(Product).where(has_reviews)).all()
        for product in products:
            rebuild_product_reviews(db, product)
        db.flush()
    if sqlite and (connection.exec_driver_sql("PRAGMA foreign_key_check").first()
                   or connection.exec_driver_sql("PRAGMA integrity_check").scalar_one() != "ok"):
        raise RuntimeError("SQLite integrity check failed")
