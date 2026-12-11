"""Integration test: risk endpoints return real data from PostGIS.

Set ``SKYHALER_TEST_DATABASE_URL`` and apply migrations to enable it. CI does this in
the ``test`` job (PostGIS service + ``alembic upgrade head``).

These tests TRUNCATE the tables they use, so the URL must point at a throwaway database:
the database name has to end with ``_test`` (e.g. ``skyhaler_test``), which keeps a
``pytest`` run from wiping the development database.
"""

from __future__ import annotations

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

CELL_POLYGON = "POLYGON((26 44.4, 26.1 44.4, 26.1 44.5, 26 44.5, 26 44.4))"
FAR_POLYGON = "POLYGON((26.2 44.4, 26.3 44.4, 26.3 44.5, 26.2 44.5, 26.2 44.4))"

CELL_BBOX = {"minx": 26.0, "miny": 44.4, "maxx": 26.1, "maxy": 44.5}
FAR_BBOX = {"minx": 26.2, "miny": 44.4, "maxx": 26.3, "maxy": 44.5}
BOTH_BBOX = {"minx": 26.0, "miny": 44.4, "maxx": 26.3, "maxy": 44.5}
EMPTY_BBOX = {"minx": 26.4, "miny": 44.4, "maxx": 26.5, "maxy": 44.5}


def _geom(wkt: str) -> str:
    return f"ST_GeomFromText('{wkt}', 4326)"


def _box(minx: float, miny: float, maxx: float, maxy: float) -> str:
    return f"POLYGON(({minx} {miny}, {maxx} {miny}, {maxx} {maxy}, {minx} {maxy}, {minx} {miny}))"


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
            cur.execute(
                "INSERT INTO risk_cells "
                "(geom, period_id, ambrosia_score, no2_normalized, "
                "risk_value, risk_level, model_version) VALUES "
                f"({_geom(CELL_POLYGON)}, {period_id}, 0.7, 0.5, 0.875, 'high', 'v2'), "
                f"({_geom(FAR_POLYGON)}, {period_id}, 0.2, NULL, 0.2, 'low', 'v2');"
            )
            cur.execute(
                "INSERT INTO no2_cells (geom, period_id, no2_mol_m2, no2_normalized) VALUES "
                f"({_geom(CELL_POLYGON)}, {period_id}, 0.0001, 0.5);"
            )
        conn.commit()
    yield period_id
    with psycopg2.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE risk_cells, no2_cells, periods, model_runs CASCADE;")
        conn.commit()


@pytest.fixture
def second_period(seeded_db: int):
    """An August period with one cell on the same geometry as the July one."""
    url = DATABASE_URL.replace("+psycopg2", "")
    with psycopg2.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO periods (start_date, end_date, label) "
                "VALUES ('2025-08-01', '2025-08-10', '2025-08-01_2025-08-10') RETURNING id;"
            )
            period_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO risk_cells "
                "(geom, period_id, ambrosia_score, no2_normalized, "
                "risk_value, risk_level, model_version) VALUES "
                f"({_geom(CELL_POLYGON)}, {period_id}, 0.3, NULL, 0.3, 'medium', 'v2');"
            )
        conn.commit()
    yield period_id
    # The seeded_db teardown truncates everything, so no extra cleanup is needed.


def test_periods_from_postgis(seeded_db: int) -> None:
    client = TestClient(app)
    response = client.get("/api/v1/risk/periods")
    assert response.status_code == 200
    periods = response.json()["periods"]
    assert len(periods) == 1
    assert periods[0]["label"] == "2025-07-01_2025-07-10"
    assert periods[0]["kind"] == "decade"


def test_period_kind_season(seeded_db: int) -> None:
    url = DATABASE_URL.replace("+psycopg2", "")
    with psycopg2.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO periods (start_date, end_date, label) "
                "VALUES ('2025-07-01', '2025-09-30', 'season-2025');"
            )
        conn.commit()
    client = TestClient(app)
    periods = {p["label"]: p for p in client.get("/api/v1/risk/periods").json()["periods"]}
    assert periods["season-2025"]["kind"] == "season"
    assert periods["2025-07-01_2025-07-10"]["kind"] == "decade"


def test_risk_from_postgis(seeded_db: int) -> None:
    client = TestClient(app)
    response = client.get("/api/v1/risk", params={**CELL_BBOX, "period_id": seeded_db})
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["truncated"] is False
    feature = data["features"][0]
    assert feature["geometry"]["type"] == "Polygon"
    assert feature["properties"]["risk_value"] == pytest.approx(0.875)
    assert feature["properties"]["risk_level"] == "high"
    assert feature["properties"]["no2_normalized"] == pytest.approx(0.5)


def test_risk_bbox_excludes_far_cell(seeded_db: int) -> None:
    client = TestClient(app)
    response = client.get("/api/v1/risk", params={**EMPTY_BBOX, "period_id": seeded_db})
    assert response.status_code == 200
    assert response.json()["count"] == 0


def test_risk_null_no2_from_postgis(seeded_db: int) -> None:
    client = TestClient(app)
    response = client.get("/api/v1/risk", params={**FAR_BBOX, "period_id": seeded_db})
    assert response.status_code == 200
    feature = response.json()["features"][0]
    assert feature["properties"]["no2_normalized"] is None
    assert feature["properties"]["risk_value"] == pytest.approx(0.2)


def test_no2_from_postgis(seeded_db: int) -> None:
    client = TestClient(app)
    response = client.get("/api/v1/risk/no2", params={**CELL_BBOX, "period_id": seeded_db})
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["truncated"] is False
    assert data["features"][0]["properties"]["no2_mol_m2"] == pytest.approx(0.0001)


def test_risk_period_id_returns_single_period(seeded_db: int, second_period: int) -> None:
    """Same geometry exists in two periods; period_id must return only the chosen one."""
    client = TestClient(app)

    july = client.get("/api/v1/risk", params={**CELL_BBOX, "period_id": seeded_db}).json()
    assert july["count"] == 1
    assert july["features"][0]["properties"]["risk_level"] == "high"
    assert july["features"][0]["properties"]["period_id"] == seeded_db

    august = client.get("/api/v1/risk", params={**CELL_BBOX, "period_id": second_period}).json()
    assert august["count"] == 1
    assert august["features"][0]["properties"]["risk_level"] == "medium"
    assert august["features"][0]["properties"]["period_id"] == second_period


def test_risk_unknown_period_id_is_empty(seeded_db: int) -> None:
    client = TestClient(app)
    response = client.get("/api/v1/risk", params={**CELL_BBOX, "period_id": seeded_db + 999})
    assert response.status_code == 200
    assert response.json()["count"] == 0


def test_risk_period_id_and_dates_is_422(seeded_db: int) -> None:
    client = TestClient(app)
    response = client.get(
        "/api/v1/risk",
        params={**CELL_BBOX, "period_id": seeded_db, "start_date": "2025-07-01"},
    )
    assert response.status_code == 422
    assert "mutually exclusive" in response.json()["detail"]


def test_risk_no_period_is_422(seeded_db: int) -> None:
    client = TestClient(app)
    response = client.get("/api/v1/risk", params=CELL_BBOX)
    assert response.status_code == 422
    assert "choose a period" in response.json()["detail"]


def test_no2_period_validation_is_422(seeded_db: int) -> None:
    client = TestClient(app)
    assert client.get("/api/v1/risk/no2", params=CELL_BBOX).status_code == 422
    both = client.get(
        "/api/v1/risk/no2",
        params={**CELL_BBOX, "period_id": seeded_db, "end_date": "2025-07-31"},
    )
    assert both.status_code == 422


def test_risk_inverted_date_range_is_422(seeded_db: int) -> None:
    client = TestClient(app)
    response = client.get(
        "/api/v1/risk",
        params={**CELL_BBOX, "start_date": "2025-08-01", "end_date": "2025-07-01"},
    )
    assert response.status_code == 422


def test_risk_truncated_true_and_keeps_highest_risk(seeded_db: int) -> None:
    """2 cells match, limit=1 -> truncated, and the surviving cell is the riskiest."""
    client = TestClient(app)
    response = client.get("/api/v1/risk", params={**BOTH_BBOX, "period_id": seeded_db, "limit": 1})
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["truncated"] is True
    assert data["features"][0]["properties"]["risk_level"] == "high"


def test_risk_truncated_false_when_limit_equals_matches(seeded_db: int) -> None:
    """Exactly ``limit`` matches is not truncation (the limit+1 probe row is absent)."""
    client = TestClient(app)
    response = client.get("/api/v1/risk", params={**BOTH_BBOX, "period_id": seeded_db, "limit": 2})
    data = response.json()
    assert data["count"] == 2
    assert data["truncated"] is False
    values = [f["properties"]["risk_value"] for f in data["features"]]
    assert values == sorted(values, reverse=True)


def test_risk_date_range_can_return_several_periods(seeded_db: int, second_period: int) -> None:
    """Date ranges use overlap semantics, so one range can match several periods.

    This is documented behavior of the date-range mode (useful for time-series
    charts). Map views must use ``period_id`` instead.
    """
    client = TestClient(app)

    def query(start: str, end: str) -> dict:
        response = client.get(
            "/api/v1/risk", params={**CELL_BBOX, "start_date": start, "end_date": end}
        )
        assert response.status_code == 200
        return response.json()

    july = query("2025-07-01", "2025-07-31")
    assert july["count"] == 1
    assert july["features"][0]["properties"]["risk_level"] == "high"

    august = query("2025-08-01", "2025-08-31")
    assert august["count"] == 1
    assert august["features"][0]["properties"]["risk_level"] == "medium"

    both = query("2025-07-01", "2025-08-31")
    assert both["count"] == 2
    assert {f["properties"]["period_id"] for f in both["features"]} == {seeded_db, second_period}


def test_point_from_postgis(seeded_db: int) -> None:
    """Point inside the seeded high-risk cell returns its fields; nearest is itself (0 m)."""
    client = TestClient(app)
    response = client.get(
        "/api/v1/risk/point",
        params={"lon": 26.05, "lat": 44.45, "period_id": seeded_db},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["lon"] == 26.05
    assert data["lat"] == 44.45
    assert data["risk_level"] == "high"
    assert data["risk_value"] == pytest.approx(0.875)
    assert data["ambrosia_score"] == pytest.approx(0.7)
    assert data["no2_normalized"] == pytest.approx(0.5)
    assert data["model_version"] == "v2"
    assert data["period_id"] == seeded_db
    assert data["nearest_high_risk_m"] == pytest.approx(0.0, abs=1.0)


def test_point_in_low_risk_cell_has_distance_to_high_risk(seeded_db: int) -> None:
    """Point in the low-risk cell: fields from that cell, distance to nearest high > 0."""
    client = TestClient(app)
    response = client.get(
        "/api/v1/risk/point",
        params={"lon": 26.25, "lat": 44.45, "period_id": seeded_db},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["risk_level"] == "low"
    assert data["risk_value"] == pytest.approx(0.2)
    assert data["nearest_high_risk_m"] is not None
    assert data["nearest_high_risk_m"] > 0
    # ~0.15 degrees longitude at Bucharest latitude ≈ 12 km
    assert 5000 < data["nearest_high_risk_m"] < 20000


def test_point_outside_all_cells_is_404(seeded_db: int) -> None:
    """Point with no covering cell returns 404."""
    client = TestClient(app)
    response = client.get(
        "/api/v1/risk/point",
        params={"lon": 26.5, "lat": 44.6, "period_id": seeded_db},
    )
    assert response.status_code == 404


def test_point_period_id_and_dates_is_422(seeded_db: int) -> None:
    client = TestClient(app)
    response = client.get(
        "/api/v1/risk/point",
        params={"lon": 26.05, "lat": 44.45, "period_id": seeded_db, "start_date": "2025-07-01"},
    )
    assert response.status_code == 422
    assert "mutually exclusive" in response.json()["detail"]


def test_point_no_period_is_422(seeded_db: int) -> None:
    client = TestClient(app)
    response = client.get("/api/v1/risk/point", params={"lon": 26.05, "lat": 44.45})
    assert response.status_code == 422
    assert "choose a period" in response.json()["detail"]


def test_point_inverted_date_range_is_422(seeded_db: int) -> None:
    client = TestClient(app)
    response = client.get(
        "/api/v1/risk/point",
        params={"lon": 26.05, "lat": 44.45, "start_date": "2025-08-01", "end_date": "2025-07-01"},
    )
    assert response.status_code == 422


def test_point_date_range_scopes_nearest_high_to_matching_periods(
    seeded_db: int, second_period: int
) -> None:
    """August has only a 'medium' cell, so no high-risk cell exists in that date range.

    A cross join with the periods table would see July's high cell and return 0 m.
    """
    client = TestClient(app)
    response = client.get(
        "/api/v1/risk/point",
        params={"lon": 26.05, "lat": 44.45, "start_date": "2025-08-01", "end_date": "2025-08-31"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["risk_level"] == "medium"
    assert data["nearest_high_risk_m"] is None


def test_point_on_cell_edge_is_found(seeded_db: int) -> None:
    """A point exactly on the cell boundary must resolve, not 404."""
    client = TestClient(app)
    response = client.get(
        "/api/v1/risk/point",
        params={"lon": 26.1, "lat": 44.45, "period_id": seeded_db},
    )
    assert response.status_code == 200
    assert response.json()["risk_level"] == "high"


def test_point_nearest_high_is_in_same_period_as_cell(seeded_db: int, second_period: int) -> None:
    """Date range spans July and August; the distance must come from the cell's period.

    At the far cell, August's 'medium' cell wins on risk_value and August has no
    high-risk cell, so the distance must be None. Searching every matching period would
    wrongly find July's high-risk cell (~12 km away).
    """
    url = DATABASE_URL.replace("+psycopg2", "")
    with psycopg2.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO risk_cells "
                "(geom, period_id, ambrosia_score, no2_normalized, "
                "risk_value, risk_level, model_version) VALUES "
                f"({_geom(FAR_POLYGON)}, {second_period}, 0.5, NULL, 0.5, 'medium', 'v2');"
            )
        conn.commit()
    client = TestClient(app)
    response = client.get(
        "/api/v1/risk/point",
        params={"lon": 26.25, "lat": 44.45, "start_date": "2025-07-01", "end_date": "2025-08-31"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["period_id"] == second_period
    assert data["risk_level"] == "medium"
    assert data["nearest_high_risk_m"] is None


def test_point_nearest_high_is_measured_in_meters_not_degrees(seeded_db: int) -> None:
    """At ~44.5 N a degree of longitude is ~71% of a degree of latitude.

    Ten high cells sit ~1.20 km north (0.0108 deg), one sits ~1.00 km east (0.0126 deg).
    Candidates ordered by degrees are all north cells, so a degree-ordered KNN alone
    reports ~1.2 km instead of ~1.0 km.
    """
    lon, lat = 27.0, 44.45
    cells = [(_box(lon - 0.001, lat - 0.001, lon + 0.001, lat + 0.001), 0.1, "low")]
    cells.append((_box(lon + 0.0126, lat - 0.001, lon + 0.0136, lat + 0.001), 0.9, "high"))
    for i in range(10):
        x0 = round(lon + i * 0.0006, 6)
        cells.append(
            (
                _box(x0, round(lat + 0.0108, 6), round(x0 + 0.0005, 6), round(lat + 0.0113, 6)),
                0.9,
                "high",
            )
        )
    values = ", ".join(
        f"({_geom(wkt)}, {seeded_db}, 0.5, NULL, {risk}, '{level}', 'v2')"
        for wkt, risk, level in cells
    )
    url = DATABASE_URL.replace("+psycopg2", "")
    with psycopg2.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO risk_cells "
                "(geom, period_id, ambrosia_score, no2_normalized, "
                "risk_value, risk_level, model_version) VALUES " + values + ";"
            )
        conn.commit()
    client = TestClient(app)
    response = client.get(
        "/api/v1/risk/point", params={"lon": lon, "lat": lat, "period_id": seeded_db}
    )
    assert response.status_code == 200
    data = response.json()
    assert data["risk_level"] == "low"
    # East cell ~1003 m; degree order alone would report ~1200 m.
    assert 900 < data["nearest_high_risk_m"] < 1100


def test_point_model_version_scopes_cell_and_distance(seeded_db: int) -> None:
    """Two model versions on the same geometry must not be mixed."""
    url = DATABASE_URL.replace("+psycopg2", "")
    with psycopg2.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO model_runs (version, params, k, metrics) "
                "VALUES ('v3', '{}'::jsonb, 0.5, '{}'::jsonb);"
            )
            cur.execute(
                "INSERT INTO risk_cells "
                "(geom, period_id, ambrosia_score, no2_normalized, "
                "risk_value, risk_level, model_version) VALUES "
                f"({_geom(CELL_POLYGON)}, {seeded_db}, 0.9, NULL, 0.9, 'medium', 'v3');"
            )
        conn.commit()
    client = TestClient(app)
    params = {"lon": 26.05, "lat": 44.45, "period_id": seeded_db}

    v2 = client.get("/api/v1/risk/point", params={**params, "model_version": "v2"}).json()
    assert v2["model_version"] == "v2"
    assert v2["risk_level"] == "high"
    assert v2["nearest_high_risk_m"] == pytest.approx(0.0, abs=1.0)

    v3 = client.get("/api/v1/risk/point", params={**params, "model_version": "v3"}).json()
    assert v3["model_version"] == "v3"
    assert v3["risk_level"] == "medium"
    assert v3["nearest_high_risk_m"] is None  # v3 has no high cell; v2's must not leak in

    # No filter: the highest-risk cell wins (v3, 0.9 > 0.875) and the distance is scoped to v3.
    default = client.get("/api/v1/risk/point", params=params).json()
    assert default["model_version"] == "v3"
    assert default["nearest_high_risk_m"] is None


def test_risk_features_built_in_sql_match_the_schema(seeded_db: int) -> None:
    """The GeoJSON assembled by PostgreSQL has exactly the documented feature shape."""
    client = TestClient(app)
    response = client.get("/api/v1/risk", params={**BOTH_BBOX, "period_id": seeded_db})
    assert response.status_code == 200
    high, low = response.json()["features"]
    assert high["type"] == "Feature"
    assert high["geometry"]["type"] == "Polygon"
    assert high["geometry"]["coordinates"][0][0] == [26, 44.4]
    assert high["properties"] == {
        "ambrosia_score": 0.7,
        "no2_normalized": 0.5,
        "risk_value": 0.875,
        "risk_level": "high",
        "model_version": "v2",
        "period_id": seeded_db,
    }
    assert low["properties"]["no2_normalized"] is None


def test_cached_response_is_dropped_after_new_cells_are_loaded(seeded_db: int) -> None:
    """Loader-style DELETE + INSERT changes the data version, so the cache cannot go stale."""
    client = TestClient(app)
    params = {**BOTH_BBOX, "period_id": seeded_db}

    first = client.get("/api/v1/risk", params=params)
    assert first.headers["x-cache"] == "MISS"
    assert client.get("/api/v1/risk", params=params).headers["x-cache"] == "HIT"

    url = DATABASE_URL.replace("+psycopg2", "")
    with psycopg2.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM risk_cells WHERE period_id = %s;", (seeded_db,))
            cur.execute(
                "INSERT INTO risk_cells "
                "(geom, period_id, ambrosia_score, no2_normalized, "
                "risk_value, risk_level, model_version) VALUES "
                f"({_geom(CELL_POLYGON)}, {seeded_db}, 0.1, NULL, 0.1, 'low', 'v2');"
            )
        conn.commit()

    after = client.get("/api/v1/risk", params=params)
    assert after.headers["x-cache"] == "MISS"
    assert after.json()["count"] == 1
    assert after.json()["features"][0]["properties"]["risk_level"] == "low"


# --- /risk/periods high_cells, /risk/point sector, /risk/plots (issue #26) -------------


def _execute(sql: str, params: tuple = ()) -> list[tuple]:
    url = DATABASE_URL.replace("+psycopg2", "")
    with psycopg2.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            rows = cur.fetchall() if cur.description else []
        conn.commit()
    return rows


@pytest.fixture
def sectors():
    """Empty ``sectors`` table; returns a helper inserting a sector from WKT."""
    _execute("TRUNCATE TABLE sectors RESTART IDENTITY;")

    def add(name: str, wkt: str) -> None:
        _execute(
            "INSERT INTO sectors (name, geom) VALUES (%s, ST_Multi(ST_GeomFromText(%s, 4326)));",
            (name, wkt),
        )

    yield add
    _execute("TRUNCATE TABLE sectors RESTART IDENTITY;")


# Plots are cut on a 500 m grid in UTM 35N (EPSG:32635), so the test cells are built in
# that projection: 100 m squares placed relative to a tile corner (TILE_X0, TILE_Y0 are
# multiples of 500 m, near central Bucharest), then transformed to EPSG:4326.
TILE_X0 = 428_000
TILE_Y0 = 4_919_000


def _utm_cell(x0: float, y0: float, size: float = 100) -> str:
    """SQL for a ``size`` m square at (TILE_X0 + x0, TILE_Y0 + y0), in EPSG:4326."""
    x, y = TILE_X0 + x0, TILE_Y0 + y0
    return f"ST_Transform(ST_MakeEnvelope({x}, {y}, {x + size}, {y + size}, 32635), 4326)"


@pytest.fixture
def plots_period(seeded_db: int) -> int:
    """One period with, inside SECTOR_BOX:
    - A: two touching high cells in the same 500 m tile (one plot, 2 cells, priority 1.1);
    - B: a lone high cell in that tile, 150 m away (risk 0.9);
    - a medium cell touching A (not high: ignored);
    - S1 / S2: two touching high cells on either side of a tile edge (two plots);
    and one high cell ~25 km east, outside SECTOR_BOX.
    """
    (period_id,) = _execute(
        "INSERT INTO periods (start_date, end_date, label) "
        "VALUES ('2025-08-11', '2025-08-20', 'plots') RETURNING id;"
    )[0]
    cells = [
        (_utm_cell(100, 100), 0.5, "high"),  # A
        (_utm_cell(200, 100), 0.6, "high"),  # A, shares an edge with the previous one
        (_utm_cell(100, 350), 0.9, "high"),  # B
        (_utm_cell(300, 100), 0.2, "medium"),  # touches A, not high
        (_utm_cell(1400, 100), 0.7, "high"),  # S1: tile 2 (centre at x = 1450)
        (_utm_cell(1500, 100), 0.3, "high"),  # S2: tile 3 (centre at x = 1550), touches S1
        (_utm_cell(25_000, 100), 0.4, "high"),  # outside SECTOR_BOX
    ]
    for geom_sql, risk, level in cells:
        _execute(
            "INSERT INTO risk_cells (geom, period_id, ambrosia_score, no2_normalized, "
            "risk_value, risk_level, model_version) "
            f"VALUES ({geom_sql}, %s, %s, NULL, %s, %s, 'v2');",
            (period_id, risk, risk, level),
        )
    return period_id


SECTOR_BOX = _box(25.9, 44.3, 26.3, 44.6)


def test_periods_report_high_cells(seeded_db: int, second_period: int) -> None:
    periods = TestClient(app).get("/api/v1/risk/periods").json()["periods"]
    counts = {p["id"]: p["high_cells"] for p in periods}
    assert counts == {seeded_db: 1, second_period: 0}


def test_point_reports_its_sector(seeded_db: int, sectors) -> None:
    sectors("Sector 1", _box(25.9, 44.3, 26.2, 44.6))
    data = (
        TestClient(app)
        .get("/api/v1/risk/point", params={"lon": 26.05, "lat": 44.45, "period_id": seeded_db})
        .json()
    )
    assert data["sector"] == "Sector 1"


def test_point_sector_is_null_without_sectors(seeded_db: int, sectors) -> None:
    data = (
        TestClient(app)
        .get("/api/v1/risk/point", params={"lon": 26.05, "lat": 44.45, "period_id": seeded_db})
        .json()
    )
    assert data["sector"] is None


def test_plots_group_touching_cells_and_rank_per_sector(plots_period: int, sectors) -> None:
    sectors("Sector 1", SECTOR_BOX)
    response = TestClient(app).get("/api/v1/risk/plots", params={"period_id": plots_period})
    assert response.status_code == 200
    plots = response.json()["plots"]

    in_sector = [p for p in plots if p["sector"] == "Sector 1"]
    # A (2 cells), B, S1, S2, ranked by priority = sum of risk_value.
    assert [(p["rank"], p["cells"]) for p in in_sector] == [(1, 2), (2, 1), (3, 1), (4, 1)]
    assert [p["priority"] for p in in_sector] == pytest.approx([1.1, 0.9, 0.7, 0.3])
    plot_a = in_sector[0]
    assert plot_a["max_risk"] == pytest.approx(0.6)
    assert plot_a["mean_risk"] == pytest.approx(0.55)
    # Areas are geodesic, in hectares: a 100 m UTM square is ~1 ha.
    assert plot_a["area_ha"] == pytest.approx(2.0, rel=0.01)
    assert in_sector[1]["area_ha"] == pytest.approx(1.0, rel=0.01)
    # The anchor point lies inside the plot's bbox.
    minx, miny, maxx, maxy = plot_a["bbox"]
    assert minx <= plot_a["lon"] <= maxx and miny <= plot_a["lat"] <= maxy

    outside = [p for p in plots if p["sector"] is None]
    assert [(p["rank"], p["cells"]) for p in outside] == [(1, 1)]
    assert plots[-1]["sector"] is None  # unassigned plots come last


def test_plots_are_cut_at_the_500_m_tile_edge(plots_period: int, sectors) -> None:
    """S1 and S2 touch but lie in different 500 m tiles: two plots, not one."""
    sectors("Sector 1", SECTOR_BOX)
    response = TestClient(app).get("/api/v1/risk/plots", params={"period_id": plots_period})
    plots = response.json()["plots"]
    singles = sorted(p["priority"] for p in plots if p["sector"] == "Sector 1" and p["cells"] == 1)
    assert singles == pytest.approx([0.3, 0.7, 0.9])  # S2, S1, B: none merged


def test_plots_per_sector_and_sector_filter(plots_period: int, sectors) -> None:
    sectors("Sector 1", SECTOR_BOX)
    client = TestClient(app)
    top = client.get(
        "/api/v1/risk/plots", params={"period_id": plots_period, "per_sector": 1}
    ).json()["plots"]
    assert [(p["sector"], p["cells"]) for p in top] == [("Sector 1", 2), (None, 1)]

    only = client.get(
        "/api/v1/risk/plots", params={"period_id": plots_period, "sector": "Sector 1"}
    ).json()["plots"]
    assert {p["sector"] for p in only} == {"Sector 1"}
    assert len(only) == 4


def test_plots_without_sectors_are_unassigned(plots_period: int, sectors) -> None:
    response = TestClient(app).get("/api/v1/risk/plots", params={"period_id": plots_period})
    plots = response.json()["plots"]
    assert {p["sector"] for p in plots} == {None}
    assert sorted(p["cells"] for p in plots) == [1, 1, 1, 1, 2]


def test_plots_unknown_period_is_empty(seeded_db: int, sectors) -> None:
    response = TestClient(app).get("/api/v1/risk/plots", params={"period_id": 999999})
    assert response.status_code == 200
    assert response.json()["plots"] == []
