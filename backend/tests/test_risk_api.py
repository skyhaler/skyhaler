"""Tests for risk API endpoints and BBox validation."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.api.v1.risk import get_repository
from app.main import app
from app.schemas.risk import BBoxQuery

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


class FakeRepository:
    """Repository stub returning deterministic features, recording call arguments."""

    def __init__(self) -> None:
        self.calls: dict[str, Any] = {}
        self.risk_features: list[dict[str, Any]] = []
        self.no2_features: list[dict[str, Any]] = []

    def get_periods(self):
        return []

    def get_risk_features(self, **kwargs) -> list[dict[str, Any]]:
        self.calls["risk"] = kwargs
        return self.risk_features

    def get_no2_features(self, **kwargs) -> list[dict[str, Any]]:
        self.calls["no2"] = kwargs
        return self.no2_features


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


def test_periods_endpoint(client: TestClient) -> None:
    response = client.get("/api/v1/risk/periods")
    assert response.status_code == 200
    assert response.json() == {"periods": []}


def test_layers_endpoint(client: TestClient) -> None:
    response = client.get("/api/v1/risk/layers")
    assert response.status_code == 200
    layer_ids = {layer["id"] for layer in response.json()["layers"]}
    assert layer_ids == {"risk", "no2"}


def test_risk_endpoint_requires_bbox(client: TestClient) -> None:
    assert client.get("/api/v1/risk/").status_code == 422


def test_risk_endpoint_returns_geojson(client: TestClient, fake_repo: FakeRepository) -> None:
    fake_repo.risk_features = [RISK_FEATURE]
    response = client.get(
        "/api/v1/risk/",
        params={"minx": 26.0, "miny": 44.4, "maxx": 26.2, "maxy": 44.5},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["type"] == "FeatureCollection"
    assert data["count"] == 1
    assert data["features"][0] == RISK_FEATURE
    assert data["features"][0]["geometry"]["type"] == "Polygon"


def test_risk_endpoint_passes_filters_to_repository(
    client: TestClient, fake_repo: FakeRepository
) -> None:
    response = client.get(
        "/api/v1/risk/",
        params={
            "minx": 26.0,
            "miny": 44.4,
            "maxx": 26.2,
            "maxy": 44.5,
            "start_date": "2025-07-01",
            "end_date": "2025-07-31",
            "model_version": "v2",
            "limit": 500,
        },
    )
    assert response.status_code == 200
    assert fake_repo.calls["risk"] == {
        "bbox": (26.0, 44.4, 26.2, 44.5),
        "start_date": date(2025, 7, 1),
        "end_date": date(2025, 7, 31),
        "model_version": "v2",
        "limit": 500,
    }


def test_risk_endpoint_empty_result(client: TestClient) -> None:
    response = client.get(
        "/api/v1/risk/",
        params={"minx": 26.0, "miny": 44.4, "maxx": 26.2, "maxy": 44.5},
    )
    assert response.status_code == 200
    assert response.json() == {"type": "FeatureCollection", "features": [], "count": 0}


def test_no2_endpoint_requires_bbox(client: TestClient) -> None:
    assert client.get("/api/v1/risk/no2").status_code == 422


def test_no2_endpoint_returns_geojson(client: TestClient, fake_repo: FakeRepository) -> None:
    fake_repo.no2_features = [NO2_FEATURE]
    response = client.get(
        "/api/v1/risk/no2",
        params={"minx": 26.0, "miny": 44.4, "maxx": 26.2, "maxy": 44.5},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 1
    assert data["features"][0] == NO2_FEATURE


@pytest.mark.parametrize(
    ("params", "detail"),
    [
        (
            {"minx": 26.2, "miny": 44.4, "maxx": 26.0, "maxy": 44.5},
            "minx must be less than maxx",
        ),
        (
            {"minx": 26.0, "miny": 44.5, "maxx": 26.2, "maxy": 44.4},
            "miny must be less than maxy",
        ),
    ],
)
def test_risk_endpoint_invalid_bbox(client: TestClient, params: dict, detail: str) -> None:
    response = client.get("/api/v1/risk/", params=params)
    assert response.status_code == 422
    assert detail in response.json()["detail"]


@pytest.mark.parametrize("limit", [0, 50001])
def test_risk_endpoint_rejects_out_of_range_limit(client: TestClient, limit: int) -> None:
    response = client.get(
        "/api/v1/risk/",
        params={"minx": 26.0, "miny": 44.4, "maxx": 26.2, "maxy": 44.5, "limit": limit},
    )
    assert response.status_code == 422


@pytest.mark.parametrize("limit", [1, 50000])
def test_risk_endpoint_accepts_limit_boundaries(client: TestClient, limit: int) -> None:
    response = client.get(
        "/api/v1/risk/",
        params={"minx": 26.0, "miny": 44.4, "maxx": 26.2, "maxy": 44.5, "limit": limit},
    )
    assert response.status_code == 200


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
