"""Tests for risk API endpoints, period selection rules and BBox validation."""

from __future__ import annotations

import json
from datetime import date
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.v1.risk import get_repository
from app.core.cache import response_cache
from app.main import app
from app.schemas.risk import BBoxQuery, PeriodResponse

RISK_FEATURE = {
    "type": "Feature",
    "geometry": {
        "type": "Polygon",
        "coordinates": [
            [
                [26.0, 44.4],
                [26.1, 44.4],
                [26.1, 44.5],
                [26.0, 44.5],
                [26.0, 44.4],
            ]
        ],
    },
    "properties": {
        "ambrosia_score": 0.7,
        "no2_normalized": 0.5,
        "risk_value": 0.875,
        "risk_level": "high",
        "model_version": "v2",
        "period_id": 1,
    },
}

NO2_FEATURE = {
    "type": "Feature",
    "geometry": RISK_FEATURE["geometry"],
    "properties": {
        "no2_mol_m2": 0.0001,
        "no2_normalized": 0.5,
        "period_id": 1,
    },
}

BBOX_PARAMS = {"minx": 26.0, "miny": 44.4, "maxx": 26.2, "maxy": 44.5}
POINT_PARAMS = {"lon": 26.05, "lat": 44.45}

POINT_RISK = {
    "lon": 26.05,
    "lat": 44.45,
    "risk_level": "high",
    "risk_value": 0.875,
    "ambrosia_score": 0.7,
    "no2_normalized": 0.5,
    "nearest_high_risk_m": 0.0,
    "model_version": "v2",
    "period_id": 1,
}


def _period(period_id: int, start: date, end: date, label: str = "period") -> SimpleNamespace:
    """Stand-in for a ``Period`` ORM row (the API validates attributes)."""
    return SimpleNamespace(id=period_id, start_date=start, end_date=end, label=label)


class FakeRepository:
    """Repository stub returning deterministic features, recording call arguments."""

    def __init__(self) -> None:
        self.calls: dict[str, Any] = {}
        self.periods: list[Any] = []
        self.risk_features: list[dict[str, Any]] = []
        self.no2_features: list[dict[str, Any]] = []
        self.point_risk: Optional[dict[str, Any]] = None
        self.plots: list[dict[str, Any]] = []
        self.risk_truncated = False
        self.no2_truncated = False
        self.data_version: Any = (1,)
        self.call_counts: dict[str, int] = {"risk": 0, "no2": 0, "plots": 0}

    def get_periods(self):
        return self.periods

    def get_data_version(self) -> Any:
        return self.data_version

    # The real repository returns each feature as JSON text built by PostgreSQL.
    def get_risk_features(self, **kwargs) -> tuple[list[str], bool]:
        self.calls["risk"] = kwargs
        self.call_counts["risk"] += 1
        return [json.dumps(f) for f in self.risk_features], self.risk_truncated

    def get_no2_features(self, **kwargs) -> tuple[list[str], bool]:
        self.calls["no2"] = kwargs
        self.call_counts["no2"] += 1
        return [json.dumps(f) for f in self.no2_features], self.no2_truncated

    def get_point_risk(self, **kwargs) -> Optional[dict[str, Any]]:
        self.calls["point"] = kwargs
        return self.point_risk

    def get_plots(self, **kwargs) -> list[dict[str, Any]]:
        self.calls["plots"] = kwargs
        self.call_counts["plots"] += 1
        return self.plots


@pytest.fixture
def fake_repo() -> FakeRepository:
    return FakeRepository()


@pytest.fixture
def client(fake_repo: FakeRepository) -> TestClient:
    app.dependency_overrides[get_repository] = lambda: fake_repo
    return TestClient(app)


@pytest.fixture(autouse=True)
def clear_overrides():
    yield
    app.dependency_overrides.clear()


def test_periods_endpoint(client: TestClient, fake_repo: FakeRepository) -> None:
    fake_repo.periods = [
        _period(1, date(2025, 7, 1), date(2025, 7, 10), "2025-07-01_2025-07-10"),
        _period(2, date(2025, 7, 1), date(2025, 9, 30), "season-2025"),
    ]
    response = client.get("/api/v1/risk/periods")
    assert response.status_code == 200
    data = response.json()
    assert [p["id"] for p in data["periods"]] == [1, 2]
    assert [p["kind"] for p in data["periods"]] == ["decade", "season"]


def test_periods_endpoint_empty(client: TestClient) -> None:
    response = client.get("/api/v1/risk/periods")
    assert response.status_code == 200
    assert response.json() == {"periods": []}


def test_layers_endpoint(client: TestClient) -> None:
    response = client.get("/api/v1/risk/layers")
    assert response.status_code == 200
    layer_ids = {layer["id"] for layer in response.json()["layers"]}
    assert layer_ids == {"risk", "no2"}


def test_risk_endpoint_requires_bbox(client: TestClient) -> None:
    assert client.get("/api/v1/risk").status_code == 422


def test_risk_endpoint_returns_geojson(client: TestClient, fake_repo: FakeRepository) -> None:
    fake_repo.risk_features = [RISK_FEATURE]
    response = client.get("/api/v1/risk", params={**BBOX_PARAMS, "period_id": 1})
    assert response.status_code == 200
    data = response.json()
    assert data["type"] == "FeatureCollection"
    assert data["count"] == 1
    assert data["truncated"] is False
    assert data["features"][0] == RISK_FEATURE
    assert data["features"][0]["geometry"]["type"] == "Polygon"


def test_risk_endpoint_passes_period_id_to_repository(
    client: TestClient, fake_repo: FakeRepository
) -> None:
    response = client.get("/api/v1/risk", params={**BBOX_PARAMS, "period_id": 7})
    assert response.status_code == 200
    assert fake_repo.calls["risk"] == {
        "bbox": (26.0, 44.4, 26.2, 44.5),
        "period_id": 7,
        "start_date": None,
        "end_date": None,
        "model_version": None,
        "limit": 50000,
    }


def test_risk_endpoint_passes_date_range_to_repository(
    client: TestClient, fake_repo: FakeRepository
) -> None:
    response = client.get(
        "/api/v1/risk",
        params={
            **BBOX_PARAMS,
            "start_date": "2025-07-01",
            "end_date": "2025-07-31",
            "model_version": "v2",
            "limit": 500,
        },
    )
    assert response.status_code == 200
    assert fake_repo.calls["risk"] == {
        "bbox": (26.0, 44.4, 26.2, 44.5),
        "period_id": None,
        "start_date": date(2025, 7, 1),
        "end_date": date(2025, 7, 31),
        "model_version": "v2",
        "limit": 500,
    }


def test_risk_endpoint_empty_result(client: TestClient) -> None:
    response = client.get("/api/v1/risk", params={**BBOX_PARAMS, "period_id": 1})
    assert response.status_code == 200
    assert response.json() == {
        "type": "FeatureCollection",
        "features": [],
        "count": 0,
        "truncated": False,
    }


def test_risk_endpoint_reports_truncation(client: TestClient, fake_repo: FakeRepository) -> None:
    fake_repo.risk_features = [RISK_FEATURE]
    fake_repo.risk_truncated = True
    response = client.get("/api/v1/risk", params={**BBOX_PARAMS, "period_id": 1, "limit": 1})
    assert response.status_code == 200
    assert response.json()["truncated"] is True


def test_no2_endpoint_reports_truncation(client: TestClient, fake_repo: FakeRepository) -> None:
    fake_repo.no2_features = [NO2_FEATURE]
    fake_repo.no2_truncated = True
    response = client.get("/api/v1/risk/no2", params={**BBOX_PARAMS, "period_id": 1, "limit": 1})
    assert response.status_code == 200
    assert response.json()["truncated"] is True


def test_risk_endpoint_gzips_city_sized_payloads(
    client: TestClient, fake_repo: FakeRepository
) -> None:
    """A city-wide payload is megabytes of GeoJSON, so it must go out gzipped."""
    fake_repo.risk_features = [RISK_FEATURE] * 50
    response = client.get(
        "/api/v1/risk",
        params={**BBOX_PARAMS, "period_id": 1},
        headers={"Accept-Encoding": "gzip"},
    )
    assert response.status_code == 200
    assert response.headers.get("content-encoding") == "gzip"
    assert response.json()["count"] == 50


def test_no2_endpoint_requires_bbox(client: TestClient) -> None:
    assert client.get("/api/v1/risk/no2").status_code == 422


def test_no2_endpoint_returns_geojson(client: TestClient, fake_repo: FakeRepository) -> None:
    fake_repo.no2_features = [NO2_FEATURE]
    response = client.get("/api/v1/risk/no2", params={**BBOX_PARAMS, "period_id": 1})
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["truncated"] is False
    assert data["features"][0] == NO2_FEATURE


def test_no2_endpoint_passes_filters_to_repository(
    client: TestClient, fake_repo: FakeRepository
) -> None:
    response = client.get(
        "/api/v1/risk/no2",
        params={**BBOX_PARAMS, "period_id": 4, "limit": 10},
    )
    assert response.status_code == 200
    assert fake_repo.calls["no2"] == {
        "bbox": (26.0, 44.4, 26.2, 44.5),
        "period_id": 4,
        "start_date": None,
        "end_date": None,
        "limit": 10,
    }


def test_point_endpoint_returns_risk(client: TestClient, fake_repo: FakeRepository) -> None:
    fake_repo.point_risk = POINT_RISK
    response = client.get("/api/v1/risk/point", params={**POINT_PARAMS, "period_id": 1})
    assert response.status_code == 200
    data = response.json()
    # ``sector`` is new (issue #26) and defaults to null when the repository omits it.
    assert data == {**POINT_RISK, "sector": None}


def test_point_endpoint_404_when_no_cell(client: TestClient, fake_repo: FakeRepository) -> None:
    fake_repo.point_risk = None
    response = client.get("/api/v1/risk/point", params={**POINT_PARAMS, "period_id": 1})
    assert response.status_code == 404
    assert "no risk cell" in response.json()["detail"]


def test_point_endpoint_passes_period_id_to_repository(
    client: TestClient, fake_repo: FakeRepository
) -> None:
    fake_repo.point_risk = POINT_RISK
    response = client.get("/api/v1/risk/point", params={**POINT_PARAMS, "period_id": 7})
    assert response.status_code == 200
    assert fake_repo.calls["point"] == {
        "lon": 26.05,
        "lat": 44.45,
        "period_id": 7,
        "start_date": None,
        "end_date": None,
        "model_version": None,
    }


def test_point_endpoint_passes_model_version_to_repository(
    client: TestClient, fake_repo: FakeRepository
) -> None:
    fake_repo.point_risk = POINT_RISK
    response = client.get(
        "/api/v1/risk/point", params={**POINT_PARAMS, "period_id": 7, "model_version": "v2"}
    )
    assert response.status_code == 200
    assert fake_repo.calls["point"]["model_version"] == "v2"


def test_point_endpoint_passes_date_range_to_repository(
    client: TestClient, fake_repo: FakeRepository
) -> None:
    fake_repo.point_risk = POINT_RISK
    response = client.get(
        "/api/v1/risk/point",
        params={
            **POINT_PARAMS,
            "start_date": "2025-07-01",
            "end_date": "2025-07-31",
        },
    )
    assert response.status_code == 200
    assert fake_repo.calls["point"] == {
        "lon": 26.05,
        "lat": 44.45,
        "period_id": None,
        "start_date": date(2025, 7, 1),
        "end_date": date(2025, 7, 31),
        "model_version": None,
    }


@pytest.mark.parametrize("params", [{"lon": 26.05}, {"lat": 44.45}, {}])
def test_point_endpoint_requires_lon_and_lat(client: TestClient, params: dict) -> None:
    response = client.get("/api/v1/risk/point", params={**params, "period_id": 1})
    assert response.status_code == 422


def test_point_period_id_and_dates_are_mutually_exclusive(
    client: TestClient, fake_repo: FakeRepository
) -> None:
    response = client.get(
        "/api/v1/risk/point",
        params={**POINT_PARAMS, "period_id": 1, "start_date": "2025-07-01"},
    )
    assert response.status_code == 422
    assert "mutually exclusive" in response.json()["detail"]


def test_point_missing_period_selection_is_422(
    client: TestClient, fake_repo: FakeRepository
) -> None:
    response = client.get("/api/v1/risk/point", params=POINT_PARAMS)
    assert response.status_code == 422
    assert "choose a period" in response.json()["detail"]


def test_point_inverted_date_range_is_422(client: TestClient, fake_repo: FakeRepository) -> None:
    response = client.get(
        "/api/v1/risk/point",
        params={**POINT_PARAMS, "start_date": "2025-08-01", "end_date": "2025-07-01"},
    )
    assert response.status_code == 422
    assert "must not be after" in response.json()["detail"]


@pytest.mark.parametrize("path", ["/api/v1/risk", "/api/v1/risk/no2"])
def test_period_id_and_dates_are_mutually_exclusive(client: TestClient, path: str) -> None:
    response = client.get(
        path,
        params={**BBOX_PARAMS, "period_id": 1, "start_date": "2025-07-01"},
    )
    assert response.status_code == 422
    assert "mutually exclusive" in response.json()["detail"]


@pytest.mark.parametrize("path", ["/api/v1/risk", "/api/v1/risk/no2"])
def test_missing_period_selection_is_422(client: TestClient, path: str) -> None:
    response = client.get(path, params=BBOX_PARAMS)
    assert response.status_code == 422
    assert "choose a period" in response.json()["detail"]


@pytest.mark.parametrize("path", ["/api/v1/risk", "/api/v1/risk/no2"])
def test_inverted_date_range_is_422(client: TestClient, path: str) -> None:
    response = client.get(
        path,
        params={**BBOX_PARAMS, "start_date": "2025-08-01", "end_date": "2025-07-01"},
    )
    assert response.status_code == 422
    assert "must not be after" in response.json()["detail"]


@pytest.mark.parametrize(
    ("params", "detail"),
    [
        (
            {"minx": 26.2, "miny": 44.4, "maxx": 26.0, "maxy": 44.5, "period_id": 1},
            "minx must be less than maxx",
        ),
        (
            {"minx": 26.0, "miny": 44.5, "maxx": 26.2, "maxy": 44.4, "period_id": 1},
            "miny must be less than maxy",
        ),
    ],
)
def test_risk_endpoint_invalid_bbox(client: TestClient, params: dict, detail: str) -> None:
    response = client.get("/api/v1/risk", params=params)
    assert response.status_code == 422
    assert detail in response.json()["detail"]


@pytest.mark.parametrize("limit", [0, 50001])
def test_risk_endpoint_rejects_out_of_range_limit(client: TestClient, limit: int) -> None:
    response = client.get("/api/v1/risk", params={**BBOX_PARAMS, "period_id": 1, "limit": limit})
    assert response.status_code == 422


@pytest.mark.parametrize("limit", [1, 50000])
def test_risk_endpoint_accepts_limit_boundaries(client: TestClient, limit: int) -> None:
    response = client.get("/api/v1/risk", params={**BBOX_PARAMS, "period_id": 1, "limit": limit})
    assert response.status_code == 200


def test_period_response_kind_uses_eleven_day_boundary() -> None:
    # 11 days apart is still a decade; a longer span is a season.
    eleven = PeriodResponse.model_validate(
        _period(1, date(2025, 7, 1), date(2025, 7, 12), "eleven")
    )
    twelve = PeriodResponse.model_validate(
        _period(2, date(2025, 7, 1), date(2025, 7, 13), "twelve")
    )
    assert eleven.kind == "decade"
    assert twelve.kind == "season"


def test_bbox_query_validates_order() -> None:
    with pytest.raises(ValidationError, match="minx must be less than maxx"):
        BBoxQuery(minx=26.2, miny=44.4, maxx=26.0, maxy=44.5)
    with pytest.raises(ValidationError, match="miny must be less than maxy"):
        BBoxQuery(minx=26.0, miny=44.5, maxx=26.2, maxy=44.4)


def test_bbox_query_to_polygon_wkt() -> None:
    bbox = BBoxQuery(minx=26.0, miny=44.4, maxx=26.1, maxy=44.5)
    assert bbox.to_polygon_wkt() == (
        "POLYGON((26.0 44.4, 26.1 44.4, 26.1 44.5, 26.0 44.5, 26.0 44.4))"
    )


# --------------------------------------------------------------------------- response cache


def test_identical_request_is_served_from_cache(
    client: TestClient, fake_repo: FakeRepository
) -> None:
    fake_repo.risk_features = [RISK_FEATURE]
    params = {**BBOX_PARAMS, "period_id": 1}

    first = client.get("/api/v1/risk", params=params)
    second = client.get("/api/v1/risk", params=params)

    assert first.headers["x-cache"] == "MISS"
    assert second.headers["x-cache"] == "HIT"
    assert second.content == first.content
    assert fake_repo.call_counts["risk"] == 1


@pytest.mark.parametrize(
    "changed",
    [
        {"period_id": 2},
        {"limit": 10},
        {"model_version": "v3"},
        {"maxx": 26.3},
    ],
)
def test_different_parameters_are_cached_separately(
    client: TestClient, fake_repo: FakeRepository, changed: dict
) -> None:
    params = {**BBOX_PARAMS, "period_id": 1}
    client.get("/api/v1/risk", params=params)
    response = client.get("/api/v1/risk", params={**params, **changed})

    assert response.headers["x-cache"] == "MISS"
    assert fake_repo.call_counts["risk"] == 2


def test_risk_and_no2_do_not_share_entries(client: TestClient, fake_repo: FakeRepository) -> None:
    fake_repo.risk_features = [RISK_FEATURE]
    fake_repo.no2_features = [NO2_FEATURE]
    params = {**BBOX_PARAMS, "period_id": 1}

    risk = client.get("/api/v1/risk", params=params).json()
    no2 = client.get("/api/v1/risk/no2", params=params).json()

    assert risk["features"] == [RISK_FEATURE]
    assert no2["features"] == [NO2_FEATURE]


def test_new_data_version_invalidates_the_cache(
    client: TestClient, fake_repo: FakeRepository
) -> None:
    """A loader run changes the data version; the next request must see the new cells."""
    params = {**BBOX_PARAMS, "period_id": 1}
    fake_repo.risk_features = [RISK_FEATURE]
    assert client.get("/api/v1/risk", params=params).json()["count"] == 1

    fake_repo.risk_features = [RISK_FEATURE, RISK_FEATURE]
    fake_repo.data_version = (2,)
    response = client.get("/api/v1/risk", params=params)

    assert response.headers["x-cache"] == "MISS"
    assert response.json()["count"] == 2


def test_invalid_requests_do_not_touch_the_cache(
    client: TestClient, fake_repo: FakeRepository
) -> None:
    response = client.get("/api/v1/risk", params={**BBOX_PARAMS})  # no period
    assert response.status_code == 422
    assert len(response_cache) == 0
    assert fake_repo.call_counts["risk"] == 0


def test_cache_can_be_disabled(
    client: TestClient, fake_repo: FakeRepository, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(response_cache, "ttl_seconds", 0)
    params = {**BBOX_PARAMS, "period_id": 1}

    client.get("/api/v1/risk", params=params)
    response = client.get("/api/v1/risk", params=params)

    assert response.headers["x-cache"] == "BYPASS"
    assert fake_repo.call_counts["risk"] == 2


def test_response_body_is_valid_geojson_with_null_properties(
    client: TestClient, fake_repo: FakeRepository
) -> None:
    feature = {**RISK_FEATURE, "properties": {**RISK_FEATURE["properties"]}}
    feature["properties"]["no2_normalized"] = None
    fake_repo.risk_features = [feature, RISK_FEATURE]
    fake_repo.risk_truncated = True

    response = client.get("/api/v1/risk", params={**BBOX_PARAMS, "period_id": 1})

    assert response.headers["content-type"] == "application/json"
    assert response.json() == {
        "type": "FeatureCollection",
        "features": [feature, RISK_FEATURE],
        "count": 2,
        "truncated": True,
    }


def test_cache_is_bypassed_when_the_data_version_is_unknown(
    client: TestClient, fake_repo: FakeRepository
) -> None:
    """Without a data version a loader run would go unnoticed, so nothing is cached."""
    fake_repo.data_version = None
    params = {**BBOX_PARAMS, "period_id": 1}

    client.get("/api/v1/risk", params=params)
    response = client.get("/api/v1/risk", params=params)

    assert response.headers["x-cache"] == "BYPASS"
    assert fake_repo.call_counts["risk"] == 2
    assert len(response_cache) == 0


# --- /risk/periods high_cells, /risk/point sector, /risk/plots (issue #26) -------------

PLOT = {
    "sector": "Sector 3",
    "rank": 1,
    "cells": 12,
    "area_ha": 12.0,
    "max_risk": 0.9,
    "mean_risk": 0.6,
    "priority": 7.2,
    "lon": 26.15,
    "lat": 44.42,
    "bbox": [26.14, 44.41, 26.16, 44.43],
}


def test_periods_endpoint_reports_high_cells(client: TestClient, fake_repo: FakeRepository) -> None:
    july = _period(1, date(2025, 7, 1), date(2025, 7, 10))
    august = _period(2, date(2025, 8, 1), date(2025, 8, 10))
    august.high_cells = 42
    fake_repo.periods = [july, august]
    periods = client.get("/api/v1/risk/periods").json()["periods"]
    # A row without the attribute (no high cells counted) reads as 0.
    assert [p["high_cells"] for p in periods] == [0, 42]


def test_point_endpoint_returns_sector(client: TestClient, fake_repo: FakeRepository) -> None:
    fake_repo.point_risk = {**POINT_RISK, "sector": "Sector 1"}
    data = client.get("/api/v1/risk/point", params={**POINT_PARAMS, "period_id": 1}).json()
    assert data["sector"] == "Sector 1"


def test_point_endpoint_sector_defaults_to_null(
    client: TestClient, fake_repo: FakeRepository
) -> None:
    fake_repo.point_risk = POINT_RISK
    data = client.get("/api/v1/risk/point", params={**POINT_PARAMS, "period_id": 1}).json()
    assert data["sector"] is None


def test_plots_endpoint_returns_plots(client: TestClient, fake_repo: FakeRepository) -> None:
    fake_repo.plots = [PLOT, {**PLOT, "sector": None, "rank": 1, "cells": 1}]
    response = client.get("/api/v1/risk/plots", params={"period_id": 3})
    assert response.status_code == 200
    data = response.json()
    assert data["period_id"] == 3
    assert data["per_sector"] == 10
    assert data["plots"][0] == PLOT
    assert data["plots"][1]["sector"] is None
    assert fake_repo.calls["plots"] == {
        "period_id": 3,
        "model_version": None,
        "sector": None,
        "per_sector": 10,
    }


def test_plots_endpoint_passes_filters(client: TestClient, fake_repo: FakeRepository) -> None:
    params = {"period_id": 2, "sector": "Sector 6", "per_sector": 3, "model_version": "rules-v1"}
    assert client.get("/api/v1/risk/plots", params=params).status_code == 200
    assert fake_repo.calls["plots"] == {
        "period_id": 2,
        "model_version": "rules-v1",
        "sector": "Sector 6",
        "per_sector": 3,
    }


def test_plots_endpoint_requires_period_id(client: TestClient, fake_repo: FakeRepository) -> None:
    assert client.get("/api/v1/risk/plots").status_code == 422
    assert fake_repo.call_counts["plots"] == 0


@pytest.mark.parametrize("per_sector", [0, 201])
def test_plots_endpoint_rejects_out_of_range_per_sector(
    client: TestClient, per_sector: int
) -> None:
    response = client.get("/api/v1/risk/plots", params={"period_id": 1, "per_sector": per_sector})
    assert response.status_code == 422


def test_plots_endpoint_is_cached(client: TestClient, fake_repo: FakeRepository) -> None:
    fake_repo.plots = [PLOT]
    first = client.get("/api/v1/risk/plots", params={"period_id": 1})
    second = client.get("/api/v1/risk/plots", params={"period_id": 1})
    assert first.headers["X-Cache"] == "MISS"
    assert second.headers["X-Cache"] == "HIT"
    assert second.json() == first.json()
    assert fake_repo.call_counts["plots"] == 1
