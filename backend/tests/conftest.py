"""Shared pytest configuration for the backend tests.

The PostGIS integration tests seed a throwaway database. Point the application at the
same database, otherwise the endpoints under test would query ``DATABASE_URL`` (the
development database) while the fixtures seed ``SKYHALER_TEST_DATABASE_URL``.

This must run before ``app.database`` is imported, hence ``conftest.py``.
"""

import os

import pytest

_test_url = os.getenv("SKYHALER_TEST_DATABASE_URL")
if _test_url:
    os.environ["DATABASE_URL"] = _test_url


@pytest.fixture(autouse=True)
def _empty_response_cache():
    """Every test starts with an empty response cache (it is a process-wide singleton)."""
    from app.core.cache import response_cache

    response_cache.clear()
    yield
    response_cache.clear()
