"""RFC 9562 monotonic UUIDv7 generator (pure stdlib, thread-safe, PG16-compatible)."""

from __future__ import annotations

import os
import threading
import time
import uuid

_LOCK = threading.Lock()
_LAST_MS = 0
_LAST_SEQ = 0
_MAX_SEQ = 0x0FFF  # 12-bit rand_a sub-millisecond monotonic sequence


def new_uuid7() -> uuid.UUID:
    """Return a time-ordered RFC 9562 UUIDv7 with 12-bit monotonic sequence.

    Layout (128 bits):
      - 48 bits: Unix epoch milliseconds (big-endian)
      -  4 bits: version = 0b0111 (7)
      - 12 bits: monotonic sequence within the same millisecond (rand_a)
      -  2 bits: variant = 0b10 (RFC 9562)
      - 62 bits: cryptographically random bits (rand_b)
    """
    global _LAST_MS, _LAST_SEQ

    with _LOCK:
        now_ms = time.time_ns() // 1_000_000
        if now_ms > _LAST_MS:
            _LAST_MS = now_ms
            # Seed low bits randomly while keeping room for monotonic increments.
            _LAST_SEQ = int.from_bytes(os.urandom(2), "big") & 0x03FF
        else:
            _LAST_SEQ += 1
            if _LAST_SEQ > _MAX_SEQ:
                _LAST_MS += 1
                _LAST_SEQ = 0
        ts_ms = _LAST_MS
        seq = _LAST_SEQ

    rand_b = int.from_bytes(os.urandom(8), "big") & ((1 << 62) - 1)
    value = (
        ((ts_ms & 0xFFFFFFFFFFFF) << 80)
        | (0x7 << 76)
        | ((seq & 0x0FFF) << 64)
        | (0x2 << 62)
        | rand_b
    )
    return uuid.UUID(int=value)


def uuid7_timestamp_ms(uid: uuid.UUID) -> int:
    """Extract the 48-bit Unix epoch millisecond timestamp embedded in a UUIDv7."""
    if uid.version != 7:
        raise ValueError(f"Expected UUIDv7, got version {uid.version}")
    return uid.int >> 80
