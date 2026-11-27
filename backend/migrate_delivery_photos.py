"""One-shot SQLite migration: add delivery_photos table."""
import sqlite3

DB_PATH = "C:/AI-FLOWER/backend/demo_disposable.db"

conn = sqlite3.connect(DB_PATH)
cur = conn.cursor()

cur.executescript("""
CREATE TABLE IF NOT EXISTS delivery_photos (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    delivery_job_id INTEGER NOT NULL REFERENCES delivery_jobs(id) ON DELETE CASCADE,
    driver_id INTEGER NOT NULL REFERENCES driver_profiles(id) ON DELETE CASCADE,
    file_path VARCHAR(500) NOT NULL,
    original_filename VARCHAR(255) NOT NULL,
    content_type VARCHAR(80) NOT NULL,
    file_size_bytes INTEGER NOT NULL CHECK(file_size_bytes > 0),
    uploaded_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS ix_delivery_photos_job ON delivery_photos(delivery_job_id);
CREATE INDEX IF NOT EXISTS ix_delivery_photos_driver ON delivery_photos(driver_id);
""")

conn.commit()
tables = [r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()]
cols = [r[1] for r in cur.execute("PRAGMA table_info(delivery_photos)").fetchall()]
print("delivery_photos exists:", "delivery_photos" in tables)
print("columns:", cols)
conn.close()
print("Migration done.")
