from contextvars import ContextVar

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker
from app.config import settings

class Base(DeclarativeBase):
    pass

connect_args = {"check_same_thread": False} if "sqlite" in settings.database_url else {}
engine = create_engine(settings.database_url, pool_pre_ping=True, connect_args=connect_args)
if engine.dialect.name == "sqlite":
    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        connection.execute("PRAGMA foreign_keys=ON")

SessionLocal = sessionmaker(bind=engine, autoflush=False, autocommit=False)
demo_read_transaction = ContextVar("demo_read_transaction", default=False)


def set_read_only(_session, _transaction, connection):
    if settings.commercial_live and settings.commercial_operational_guard_enabled:
        connection.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
    else:
        connection.exec_driver_sql("SET TRANSACTION READ ONLY")

def get_db():
    db = SessionLocal()
    try:
        if demo_read_transaction.get():
            # Limit request data sessions only. The ingress security and session
            # rate counters use their own transactions.
            event.listen(db, "after_begin", set_read_only)
        yield db
    finally:
        db.close()
