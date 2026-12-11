"""Unit tests for the response cache (TTL, size bound, data-version invalidation)."""

from __future__ import annotations

from app.core.cache import ResponseCache


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


def test_get_returns_what_was_set() -> None:
    cache = ResponseCache(ttl_seconds=60, max_bytes=1000)
    cache.set("a", b"body")
    assert cache.get("a") == b"body"
    assert cache.get("missing") is None


def test_entries_expire_after_ttl() -> None:
    clock = FakeClock()
    cache = ResponseCache(ttl_seconds=60, max_bytes=1000, clock=clock)
    cache.set("a", b"body")

    clock.now = 59.9
    assert cache.get("a") == b"body"
    clock.now = 60.0
    assert cache.get("a") is None
    assert len(cache) == 0
    assert cache.size_bytes == 0


def test_least_recently_used_entry_is_evicted_when_over_max_bytes() -> None:
    cache = ResponseCache(ttl_seconds=60, max_bytes=10)
    cache.set("a", b"aaaa")
    cache.set("b", b"bbbb")
    assert cache.get("a") == b"aaaa"  # "a" is now the most recently used

    cache.set("c", b"cccc")  # 12 bytes > 10: evict "b"

    assert cache.get("b") is None
    assert cache.get("a") == b"aaaa"
    assert cache.get("c") == b"cccc"
    assert cache.size_bytes == 8


def test_body_larger_than_the_cache_is_not_stored() -> None:
    cache = ResponseCache(ttl_seconds=60, max_bytes=4)
    cache.set("a", b"too big")
    assert cache.get("a") is None
    assert cache.size_bytes == 0


def test_replacing_a_key_keeps_the_size_accurate() -> None:
    cache = ResponseCache(ttl_seconds=60, max_bytes=100)
    cache.set("a", b"12345")
    cache.set("a", b"12")
    assert cache.get("a") == b"12"
    assert cache.size_bytes == 2


def test_new_data_version_drops_every_entry() -> None:
    cache = ResponseCache(ttl_seconds=60, max_bytes=100)
    cache.sync_version((1,))
    cache.set("a", b"old")

    cache.sync_version((1,))  # same version: kept
    assert cache.get("a") == b"old"

    cache.sync_version((2,))  # loader ran: dropped
    assert cache.get("a") is None
    assert cache.size_bytes == 0


def test_disabled_cache_stores_nothing() -> None:
    for cache in (
        ResponseCache(ttl_seconds=0, max_bytes=100),
        ResponseCache(ttl_seconds=60, max_bytes=0),
    ):
        assert not cache.enabled
        cache.set("a", b"body")
        assert cache.get("a") is None
