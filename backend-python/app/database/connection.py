from sqlalchemy import create_engine, event
from sqlalchemy.orm import scoped_session, sessionmaker
from app.core.config import settings
from app.database.models import Base

db_url = f"sqlite:///{settings.database_path}"
engine = create_engine(
    db_url,
    connect_args={"check_same_thread": False},
    echo=False
)


@event.listens_for(engine, "connect")
def _set_sqlite_pragmas(dbapi_connection, connection_record):
    """Enforce foreign-key referential integrity on every SQLite connection."""
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=ON;")
    finally:
        cursor.close()


SessionLocal = scoped_session(sessionmaker(autocommit=False, autoflush=False, bind=engine))


def init_db():
    Base.metadata.create_all(bind=engine)
    # Lightweight additive schema migration for existing SQLite databases
    migrations = {
        "bulk_merge_jobs": [
            ("uncertain_merges", "INTEGER NOT NULL DEFAULT 0"),
            ("verified_merges", "INTEGER NOT NULL DEFAULT 0"),
            ("approval_notes", "TEXT"),
        ],
        "bulk_merge_items": [
            ("merged_victim_ids_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("field_changes_json", "TEXT NOT NULL DEFAULT '[]'"),
            ("retry_count", "INTEGER NOT NULL DEFAULT 0"),
            ("verification_status", "TEXT NOT NULL DEFAULT 'NOT_VERIFIED'"),
            # Wave 2 / B-4: bulk items persist their match classification + hard conflicts so a
            # restart can never promote a review-required cluster to executable.
            ("match_label", "TEXT NOT NULL DEFAULT 'review_required'"),
            ("hard_conflicts_json", "TEXT NOT NULL DEFAULT '[]'"),
        ],
    }
    try:
        with engine.begin() as conn:
            conn.exec_driver_sql("PRAGMA journal_mode=WAL;")
            conn.exec_driver_sql("PRAGMA synchronous=NORMAL;")
            conn.exec_driver_sql("PRAGMA foreign_keys=ON;")
            conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_merge_tx_org_created ON merge_transactions(org_id, created_at);")
            conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_op_events_org_ts ON operational_events(org_id, timestamp);")
            conn.exec_driver_sql("CREATE INDEX IF NOT EXISTS idx_bulk_jobs_org_status ON bulk_merge_jobs(org_id, status);")
            for table, cols in migrations.items():
                existing = {
                    row[1]
                    for row in conn.exec_driver_sql(f"PRAGMA table_info({table});").fetchall()
                }
                for col_name, col_def in cols:
                    if col_name not in existing:
                        conn.exec_driver_sql(f"ALTER TABLE {table} ADD COLUMN {col_name} {col_def};")
    except Exception:
        pass
