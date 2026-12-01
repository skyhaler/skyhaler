"""Integration test: risk endpoints return real data from PostGIS.

Set ``SKYHALER_TEST_DATABASE_URL`` and apply migrations to enable it.
CI does this in the ``test`` job (PostGIS service + ``alembic upgrade head``).
"""

from __future__ import annotations

import os

import psycopg2
import pytest
from fastapi.testclient import TestClient

from app.main import app

DATABASE_URL = os.getenv("SKYHALER_TEST_DATABASE_URL")

pytestmark = pytest.mark.skipif(not DATABASE_URL, reason="SKYHALER_TEST_DATABASE_URL is not set")


@pytest.fixture
def seeded_db():
    url = DATABASE_URL.replace("+psycopg2", "")
    with psycopg2.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE risk_cells, no2_cells, periods, model_runs CASCADE;")
            cur.execute(
                "INSERT INTO model_runs (version, params, k, metrics) "
                "VALUES ('v2', '{}'::jsonb, 0.5, '{}'::jsonb);"
            )
            cur.execute(
                "INSERT INTO periods (start_date, end_date, label) "
                "VALUES ('2025-07-01', '2025-07-10', '2025-07-01_2025-07-10') RETURNING id;"
            )
            period_id = cur.fetchone()[0]
            cell_geom = (
                "ST_GeomFromText("
                "'POLYGON((26 44.4, 26.1 44.4, 26.1 44.5, 26 44.5, 26 44.4))', 4326)"
            )
            far_geom = (
                "ST_GeomFromText("
                "'POLYGON((26.2 44.4, 26.3 44.4, 26.3 44.5, 26.2 44.5, 26.2 44.4))', 4326)"
            )
            cur.execute(
                "INSERT INTO risk_cells "
                "(geom, period_id, ambrosia_score, no2_normalized, "
                "risk_value, risk_level, model_version) VALUES "
                f"({cell_geom}, {period_id}, 0.7, 0.5, 0.875, 'high', 'v2'), "
                f"({far_geom}, {period_id}, 0.2, NULL, 0.2, 'low', 'v2');"
            )
            cur.execute(
                "INSERT INTO no2_cells (geom, period_id, no2_mol_m2, no2_normalized) VALUES "
                f"({cell_geom}, {period_id}, 0.0001, 0.5);"
            )
        conn.commit()
    yield period_id
    with psycopg2.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE risk_cells, no2_cells, periods, model_runs CASCADE;")
        conn.commit()


def test_periods_from_postgis(seeded_db: int) -> None:
    client = TestClient(app)
    response = client.get("/api/v1/risk/periods")
    assert response.status_code == 200
    periods = response.json()["periods"]
    assert len(periods) == 1
    assert periods[0]["label"] == "2025-07-01_2025-07-10"


def test_risk_from_postgis(seeded_db: int) -> None:
    client = TestClient(app)
    response = client.get(
        "/api/v1/risk/",
        params={"minx": 26.0, "miny": 44.4, "maxx": 26.1, "maxy": 44.5},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    feature = data["features"][0]
    assert feature["geometry"]["type"] == "Polygon"
    assert feature["properties"]["risk_value"] == pytest.approx(0.875)
    assert feature["properties"]["risk_level"] == "high"
    assert feature["properties"]["no2_normalized"] == pytest.approx(0.5)


def test_risk_bbox_excludes_far_cell(seeded_db: int) -> None:
    client = TestClient(app)
    response = client.get(
        "/api/v1/risk/",
        params={"minx": 26.4, "miny": 44.4, "maxx": 26.5, "maxy": 44.5},
    )
    assert response.status_code == 200
    assert response.json()["count"] == 0


def test_risk_null_no2_from_postgis(seeded_db: int) -> None:
    client = TestClient(app)
    response = client.get(
        "/api/v1/risk/",
        params={"minx": 26.2, "miny": 44.4, "maxx": 26.3, "maxy": 44.5},
    )
    assert response.status_code == 200
    feature = response.json()["features"][0]
    assert feature["properties"]["no2_normalized"] is None
    assert feature["properties"]["risk_value"] == pytest.approx(0.2)


def test_no2_from_postgis(seeded_db: int) -> None:
    client = TestClient(app)
    response = client.get(
        "/api/v1/risk/no2",
        params={"minx": 26.0, "miny": 44.4, "maxx": 26.1, "maxy": 44.5},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["features"][0]["properties"]["no2_mol_m2"] == pytest.approx(0.0001)


def test_risk_date_range_overlap(seeded_db: int) -> None:
    """Periods overlapping the query range must be returned; non-overlapping excluded."""
    url = DATABASE_URL.replace("+psycopg2", "")
    # A second period fully outside July 2025, but inside query range elsewhere.
    with psycopg2.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO periods (start_date, end_date, label) "
                "VALUES ('2025-08-01', '2025-08-10', '2025-08-01_2025-08-10') RETURNING id;"
            )
            period_id_aug = cur.fetchone()[0]
            cell_geom_aug = (
                "ST_GeomFromText("
                "'POLYGON((26 44.4, 26.1 44.4, 26.1 44.5, 26 44.5, 26 44.4))', 4326)"
            )
            cur.execute(
                "INSERT INTO risk_cells "
                "(geom, period_id, ambrosia_score, no2_normalized, "
                "risk_value, risk_level, model_version) VALUES "
                f"({cell_geom_aug}, {period_id_aug}, 0.3, NULL, 0.3, 'medium', 'v2');"
            )
        conn.commit()
    try:
        client = TestClient(app)
        # Query range overlaps July period only.
        response = client.get(
            "/api/v1/risk/",
            params={
                "minx": 26.0,
                "miny": 44.4,
                "maxx": 26.1,
                "maxy": 44.5,
                "start_date": "2025-07-01",
                "end_date": "2025-07-31",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["count"] == 1
        assert data["features"][0]["properties"]["risk_level"] == "high"

        # Query range overlaps August period only.
        response = client.get(
            "/api/v1/risk/",
            params={
                "minx": 26.0,
                "miny": 44.4,
                "maxx": 26.1,
                "maxy": 44.5,
                "start_date": "2025-08-01",
                "end_date": "2025-08-31",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["count"] == 1
        assert data["features"][0]["properties"]["risk_level"] == "medium"

        # Query range overlaps both periods.
        response = client.get(
            "/api/v1/risk/",
            params={
                "minx": 26.0,
                "miny": 44.4,
                "maxx": 26.1,
                "maxy": 44.5,
                "start_date": "2025-07-01",
                "end_date": "2025-08-31",
            },
        )
        assert response.status_code == 200
        data = response.json()
        assert data["count"] == 2
    finally:
        with psycopg2.connect(url) as conn:
            with conn.cursor() as cur:
                cur.execute(
                    "DELETE FROM risk_cells WHERE period_id IN "
                    "(SELECT id FROM periods WHERE label = '2025-08-01_2025-08-10');"
                )
                cur.execute("DELETE FROM periods WHERE label = '2025-08-01_2025-08-10';")
            conn.commit()
