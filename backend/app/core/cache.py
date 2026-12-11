"""In-process cache for the large GeoJSON responses of ``/risk`` and ``/risk/no2``.

The cell tables only change when the loader runs, so a city-wide response can be reused
until then. Entries are keyed by the request parameters plus a *data version* read from
the database (see ``RiskRepository.get_data_version``): when the loader reloads the
tables the version changes and the whole cache is dropped. The TTL is a backstop for
changes the version does not see.

Each worker process has its own cache; nothing is shared between processes.
"""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from collections.abc import Callable, Hashable
from typing import Any

from app.core.config import settings


class ResponseCache:
    """Thread-safe TTL + LRU cache of response bodies, bounded by total size in bytes."""

    def __init__(
        self,
        ttl_seconds: float,
        max_bytes: int,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.ttl_seconds = ttl_seconds
        self.max_bytes = max_bytes
        self._clock = clock
        self._lock = threading.Lock()
        self._entries: OrderedDict[Hashable, tuple[float, bytes]] = OrderedDict()
        self._size = 0
        self._version: Any = None

    @property
    def enabled(self) -> bool:
        return self.ttl_seconds > 0 and self.max_bytes > 0

    @property
    def size_bytes(self) -> int:
        return self._size

    def __len__(self) -> int:
        return len(self._entries)

    def clear(self) -> None:
        with self._lock:
            self._entries.clear()
            self._size = 0
            self._version = None

    def sync_version(self, version: Any) -> None:
        """Drop every entry if the data version differs from the one cached so far."""
        with self._lock:
            if version != self._version:
                self._entries.clear()
                self._size = 0
                self._version = version

    def get(self, key: Hashable) -> bytes | None:
        with self._lock:
            entry = self._entries.get(key)
            if entry is None:
                return None
            expires_at, body = entry
            if self._clock() >= expires_at:
                self._remove(key)
                return None
            self._entries.move_to_end(key)
            return body

    def set(self, key: Hashable, body: bytes) -> None:
        if not self.enabled or len(body) > self.max_bytes:
            return
        with self._lock:
            if key in self._entries:
                self._remove(key)
            self._entries[key] = (self._clock() + self.ttl_seconds, body)
            self._size += len(body)
            while self._size > self.max_bytes:
                self._remove(next(iter(self._entries)))

    def _remove(self, key: Hashable) -> None:
        _, body = self._entries.pop(key)
        self._size -= len(body)


response_cache = ResponseCache(
    ttl_seconds=settings.RESPONSE_CACHE_TTL_SECONDS,
    max_bytes=settings.RESPONSE_CACHE_MAX_MB * 1024 * 1024,
)
