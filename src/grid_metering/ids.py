"""Prefixed UUIDv7 identifiers (Stripe-style).

UUIDv7 (RFC 9562) starts with a 48-bit millisecond timestamp, so IDs are
globally unique without a central allocator and sort by creation time.
That is what lets many per-site databases unify later without remapping.
"""
import uuid
from uuid import uuid7

PREFIXES = {
    "event": "evt", "customer": "cus", "site": "site", "node": "node",
    "job": "job", "pod": "pod", "function_run": "fnr",
    "inference": "inf",
}


def new_id(kind: str) -> str:
    return f"{PREFIXES[kind]}_{uuid7()}"


def is_valid_id(value: str, kind: str | None = None) -> bool:
    if "_" not in value:
        return False
    prefix, _, rest = value.partition("_")
    if prefix not in PREFIXES.values() or (kind is not None and prefix != PREFIXES.get(kind)):
        return False
    try:
        u = uuid.UUID(rest)
    except ValueError:
        return False
    return u.version == 7
