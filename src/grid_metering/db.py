"""PostgreSQL storage for the site ledger."""
import os
from datetime import datetime

import psycopg
from psycopg.rows import dict_row

SCHEMA = """
CREATE TABLE IF NOT EXISTS customers (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created TIMESTAMPTZ NOT NULL DEFAULT now(),
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE TABLE IF NOT EXISTS events (
    id TEXT PRIMARY KEY,
    type TEXT NOT NULL,
    created TIMESTAMPTZ NOT NULL,
    site_id TEXT NOT NULL,
    timezone TEXT NOT NULL,
    location_name TEXT,
    location_lat DOUBLE PRECISION,
    location_lon DOUBLE PRECISION,
    node_id TEXT NOT NULL,
    customer_id TEXT,
    subject_id TEXT,
    customer TEXT,
    data JSONB NOT NULL DEFAULT '{}'::jsonb,
    metrics JSONB NOT NULL DEFAULT '{}'::jsonb,
    metadata JSONB NOT NULL DEFAULT '{}'::jsonb
);
CREATE INDEX IF NOT EXISTS events_type_created ON events (type, created);
CREATE INDEX IF NOT EXISTS events_customer ON events (customer_id, created);
CREATE INDEX IF NOT EXISTS events_subject ON events (subject_id);
-- Append-only: block changes and truncation at the database level.
CREATE OR REPLACE FUNCTION events_append_only() RETURNS trigger AS $$
BEGIN RAISE EXCEPTION '% is append-only', TG_TABLE_NAME; END;
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS events_no_update ON events;
CREATE TRIGGER events_no_update BEFORE UPDATE OR DELETE ON events
    FOR EACH ROW EXECUTE FUNCTION events_append_only();
DROP TRIGGER IF EXISTS events_no_truncate ON events;
CREATE TRIGGER events_no_truncate BEFORE TRUNCATE ON events
    FOR EACH STATEMENT EXECUTE FUNCTION events_append_only();

"""


class DB:
    description = "PostgreSQL"

    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=()):
        return self.conn.execute(sql, params)

    def query(self, sql, params=()):
        rows = self.execute(sql, params).fetchall()
        for row in rows:
            if isinstance(row.get("created"), datetime):
                row["created"] = row["created"].isoformat()
        return rows

    def init_schema(self):
        with self.conn.transaction():
            self.conn.execute("SELECT pg_advisory_xact_lock(731928451)")
            self.conn.execute(SCHEMA)

    def close(self):
        self.conn.close()


def connect(database_url=None):
    url = database_url or os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("Set DATABASE_URL to the PostgreSQL connection URL.")
    return DB(psycopg.connect(url, row_factory=dict_row, autocommit=True,
                              options="-c timezone=UTC"))
