"""Append-only usage records."""
import os
import math
from zoneinfo import ZoneInfo

from psycopg.types.json import Jsonb

from .ids import new_id


def clean_json(value):
    """Normalize values PostgreSQL JSONB cannot represent."""
    if isinstance(value, str):
        return value.replace('\x00', '\ufffd').encode('utf-8', errors='replace').decode('utf-8')
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if isinstance(value, dict):
        return {clean_json(k): clean_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean_json(v) for v in value]
    return value


class EventStore:
    def __init__(self, db, site_id, node_id, site_timezone=None):
        self.db = db
        self.site_id = site_id
        self.node_id = node_id
        self.timezone = site_timezone or os.getenv("SITE_TIMEZONE", "Asia/Jerusalem")
        ZoneInfo(self.timezone)
        self.location_name = os.getenv("LOCATION_NAME", "Tel Aviv, Israel (demo)")
        self.location_lat = float(os.getenv("LOCATION_LAT", "32.0853"))
        self.location_lon = float(os.getenv("LOCATION_LON", "34.7818"))
        if not (-90 <= self.location_lat <= 90 and -180 <= self.location_lon <= 180):
            raise ValueError("Invalid site coordinates")

    def append(self, type, *, customer_id=None, subject_id=None, data=None,
               metrics=None, metadata=None, event_id=None):
        event_id = event_id or new_id("event")
        data, metrics, metadata = (clean_json(v or {}) for v in (data, metrics, metadata))
        rows = self.db.query("""
            INSERT INTO events (id,type,created,site_id,timezone,node_id,
                customer_id,subject_id,data,metrics,metadata,
                location_name,location_lat,location_lon,customer)
            VALUES (%s,%s,clock_timestamp(),%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                (SELECT name FROM customers WHERE id=%s))
            ON CONFLICT (id) DO NOTHING RETURNING *
        """, (event_id, type, self.site_id, self.timezone, self.node_id,
              customer_id, subject_id, Jsonb(data or {}), Jsonb(metrics or {}),
              Jsonb(metadata or {}), self.location_name,
              self.location_lat, self.location_lon, customer_id))
        if rows:
            return rows[0]
        existing = self.get(event_id)
        if existing is None:
            raise RuntimeError("Conflicting event not found")
        if any(existing[k] != v for k, v in {
            "type": type, "customer_id": customer_id, "subject_id": subject_id,
            "site_id": self.site_id, "node_id": self.node_id,
            "data": data or {}, "metrics": metrics or {}, "metadata": metadata or {},
        }.items()):
            raise ValueError("Event ID reused for different content")
        return existing

    def get(self, event_id):
        rows = self.db.query("SELECT * FROM events WHERE id=%s", (event_id,))
        return rows[0] if rows else None

    def list(self, type=None, customer_id=None, limit=100):
        clauses = ["site_id=%s", "node_id=%s"]
        params = [self.site_id, self.node_id]
        for field, value in (("type", type), ("customer_id", customer_id)):
            if value is not None:
                clauses.append(field + "=%s")
                params.append(value)
        return self.db.query("SELECT * FROM events WHERE " + " AND ".join(clauses)
                             + " ORDER BY created DESC,id DESC LIMIT %s", (*params, limit))
