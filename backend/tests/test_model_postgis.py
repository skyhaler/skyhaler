"""Integration test: ``GET /model/metrics`` reads ``model_runs`` and risk cells from PostGIS.

Same requirements as ``test_risk_postgis.py``: ``SKYHALER_TEST_DATABASE_URL`` pointing at
a migrated database whose name ends with ``_test`` (the tables are truncated).
"""

from __future__ import annotations

import json
import os

import psycopg2
import pytest
from fastapi.testclient import TestClient

from app.main import app

DATABASE_URL = os.getenv("SKYHALER_TEST_DATABASE_URL")
TEST_DB_NAME = (
    DATABASE_URL.replace("+psycopg2", "").rsplit("/", 1)[-1].split("?")[0] if DATABASE_URL else ""
)

pytestmark = [
    pytest.mark.skipif(not DATABASE_URL, reason="SKYHALER_TEST_DATABASE_URL is not set"),
    pytest.mark.skipif(
        not TEST_DB_NAME.endswith("_test"),
        reason="refusing to truncate a non-test database; set the URL to a database "
        "whose name ends with '_test' (e.g. skyhaler_test)",
    ),
]

CELL = "ST_GeomFromText('POLYGON((26 44.4, 26.1 44.4, 26.1 44.5, 26 44.5, 26 44.4))', 4326)"

PARAMS = {
    "risk_formula": "multiplicative_amplifier",
    "k": 0.5,
    "resolution_m": 100,
    "thresholds": [0.33, 0.66],
}
VALIDATION = {
    "auc": 0.71,
    "boyce": 0.84,
    "n_presence": 42,
    "n_background": 22000,
    "points_source": "ragweed_pts",
    "evaluated_at": "2026-12-06",
}


def _url() -> str:
    return DATABASE_URL.replace("+psycopg2", "")


def _truncate() -> None:
    with psycopg2.connect(_url()) as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE risk_cells, no2_cells, periods, model_runs CASCADE;")
        conn.commit()


@pytest.fixture
def seeded_db():
    """Two versions: ``v2`` (older, unvalidated, one July period) and ``rules-v1``
    (newer, validated, cells in July and August, two cells in August)."""
    _truncate()
    with psycopg2.connect(_url()) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO model_runs (version, created_at, params, k, metrics) VALUES "
                "('v2', '2026-11-01T10:00:00Z', %s::jsonb, 0.5, '{}'::jsonb), "
                "('rules-v1', '2026-12-05T16:00:00Z', %s::jsonb, 0.5, %s::jsonb);",
                (json.dumps(PARAMS), json.dumps(PARAMS), json.dumps({"validation": VALIDATION})),
            )
            cur.execute(
                "INSERT INTO periods (start_date, end_date, label) VALUES "
                "('2023-07-01', '2023-07-10', 'jul'), ('2023-08-21', '2023-08-31', 'aug'), "
                "('2023-09-21', '2023-09-30', 'sep-empty') RETURNING id;"
            )
            jul, aug, _sep = (row[0] for row in cur.fetchall())
            cur.execute(
                "INSERT INTO risk_cells (geom, period_id, ambrosia_score, no2_normalized, "
                "risk_value, risk_level, model_version) VALUES "
                f"({CELL}, {jul}, 0.7, 0.5, 0.875, 'high', 'rules-v1'), "
                f"({CELL}, {aug}, 0.2, NULL, 0.2, 'low', 'rules-v1'), "
                f"({CELL}, {aug}, 0.3, 0.1, 0.315, 'low', 'rules-v1'), "
                f"({CELL}, {jul}, 0.5, 0.5, 0.625, 'medium', 'v2');"
            )
        conn.commit()
    yield
    _truncate()


def test_latest_version_from_postgis(seeded_db) -> None:
    response = TestClient(app).get("/api/v1/model/metrics")
    assert response.status_code == 200
    data = response.json()
    assert data["model_version"] == "rules-v1"
    assert data["created_at"].startswith("2026-12-05T16:00:00")
    assert data["formula"]["thresholds"] == [0.33, 0.66]
    assert data["sources"][-1] == {
        "id": "grid",
        "name": "Risk grid",
        "resolution_m": 100,
        "role": "output cells",
    }
    # The September period has no cells for this version, so it is not counted.
    assert data["coverage"] == {
        "periods": 2,
        "start_date": "2023-07-01",
        "end_date": "2023-08-31",
        "risk_cells": 3,
    }
    assert data["validation"] == VALIDATION


def test_explicit_older_version_from_postgis(seeded_db) -> None:
    response = TestClient(app).get("/api/v1/model/metrics", params={"model_version": "v2"})
    assert response.status_code == 200
    data = response.json()
    assert data["model_version"] == "v2"
    assert data["coverage"] == {
        "periods": 1,
        "start_date": "2023-07-01",
        "end_date": "2023-07-10",
        "risk_cells": 1,
    }
    assert data["validation"] is None


def test_unknown_version_from_postgis(seeded_db) -> None:
    response = TestClient(app).get("/api/v1/model/metrics", params={"model_version": "nope"})
    assert response.status_code == 404


def test_version_without_cells_from_postgis() -> None:
    _truncate()
    try:
        with psycopg2.connect(_url()) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "INSERT INTO model_runs (version, params, k, metrics) "
                    "VALUES ('empty', %s::jsonb, 0.5, '{}'::jsonb);",
                    (json.dumps(PARAMS),),
                )
            conn.commit()
        data = TestClient(app).get("/api/v1/model/metrics").json()
        assert data["model_version"] == "empty"
        assert data["coverage"] == {
            "periods": 0,
            "start_date": None,
            "end_date": None,
            "risk_cells": 0,
        }
    finally:
        _truncate()


def test_no_model_runs_from_postgis() -> None:
    _truncate()
    response = TestClient(app).get("/api/v1/model/metrics")
    assert response.status_code == 404
