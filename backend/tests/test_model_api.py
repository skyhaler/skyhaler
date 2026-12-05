"""Tests for ``GET /model/metrics`` (issue #25) with a stub repository.

The response shape is the contract agreed with the frontend ("About the data" panel);
``test_response_matches_frontend_contract`` pins it field by field.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from types import SimpleNamespace
from typing import Any, Optional

import pytest
from fastapi.testclient import TestClient

from app.api.v1.model import get_model_repository
from app.core.model_info import (
    LIMITATION_FEW_PRESENCES,
    LIMITATION_MEDICAL,
    LIMITATION_NOT_VALIDATED,
    LIMITATION_PRESENCE_BACKGROUND,
    MIN_STABLE_PRESENCE,
    Coverage,
    build_model_metrics,
)
from app.main import app

CREATED_AT = datetime(2026, 12, 5, 16, 0, tzinfo=timezone.utc)

PARAMS = {
    "risk_formula": "multiplicative_amplifier",
    "k": 0.5,
    "resolution_m": 100,
    "crs": "EPSG:32635",
    "storage_crs": "EPSG:4326",
    "thresholds": [0.33, 0.66],
    "normalise_percentiles": [5, 95],
}

VALIDATION = {
    "auc": 0.71,
    "boyce": 0.84,
    "n_presence": 42,
    "n_background": 22000,
    "points_source": "ragweed_pts",
    "evaluated_at": "2026-12-06",
}

COVERAGE = Coverage(
    periods=9, start_date=date(2023, 7, 1), end_date=date(2023, 9, 30), risk_cells=23000
)


def _run(
    version: str = "rules-v1",
    params: Optional[dict[str, Any]] = None,
    metrics: Optional[dict[str, Any]] = None,
    k: float = 0.5,
) -> SimpleNamespace:
    """Stand-in for a ``ModelRun`` ORM row."""
    return SimpleNamespace(
        version=version,
        created_at=CREATED_AT,
        params=PARAMS if params is None else params,
        k=k,
        metrics={} if metrics is None else metrics,
    )


class FakeModelRepository:
    def __init__(self) -> None:
        self.runs: dict[str, SimpleNamespace] = {}
        self.latest: Optional[str] = None
        self.coverage = COVERAGE
        self.calls: list[tuple[str, Any]] = []

    def get_model_run(self, version: Optional[str] = None):
        self.calls.append(("run", version))
        if version is None:
            return self.runs.get(self.latest) if self.latest else None
        return self.runs.get(version)

    def get_coverage(self, version: str) -> Coverage:
        self.calls.append(("coverage", version))
        return self.coverage

    def add(self, run: SimpleNamespace, latest: bool = True) -> None:
        self.runs[run.version] = run
        if latest:
            self.latest = run.version


@pytest.fixture
def fake_repo() -> FakeModelRepository:
    return FakeModelRepository()


@pytest.fixture
def client(fake_repo: FakeModelRepository) -> TestClient:
    app.dependency_overrides[get_model_repository] = lambda: fake_repo
    yield TestClient(app)
    app.dependency_overrides.clear()


# ------------------------------------------------------------------------ the contract


def test_response_matches_frontend_contract(
    client: TestClient, fake_repo: FakeModelRepository
) -> None:
    fake_repo.add(_run(metrics={"validation": VALIDATION}))
    response = client.get("/api/v1/model/metrics")
    assert response.status_code == 200
    data = response.json()

    assert list(data) == [
        "model_version",
        "created_at",
        "formula",
        "sources",
        "coverage",
        "validation",
        "limitations",
    ]
    assert data["model_version"] == "rules-v1"
    assert data["created_at"].startswith("2026-12-05T16:00:00")
    assert data["formula"] == {
        "name": "multiplicative_amplifier",
        "expression": "risk = score × (1 + k · NO2_norm)",
        "k": 0.5,
        "thresholds": [0.33, 0.66],
        "levels": ["low", "medium", "high"],
    }
    assert data["sources"] == [
        {"id": "s2", "name": "Sentinel-2", "resolution_m": 10, "role": "vegetation indices"},
        {"id": "s1", "name": "Sentinel-1", "resolution_m": 10, "role": "radar backscatter"},
        {"id": "s5p", "name": "Sentinel-5P", "resolution_m": 1100, "role": "NO2"},
        {"id": "grid", "name": "Risk grid", "resolution_m": 100, "role": "output cells"},
    ]
    assert data["coverage"] == {
        "periods": 9,
        "start_date": "2023-07-01",
        "end_date": "2023-09-30",
        "risk_cells": 23000,
    }
    assert data["validation"] == VALIDATION
    assert isinstance(data["limitations"], list)
    assert all(isinstance(item, str) for item in data["limitations"])
    assert data["limitations"][-1] == LIMITATION_MEDICAL


def test_resolutions_are_json_integers(client: TestClient, fake_repo: FakeModelRepository):
    fake_repo.add(_run())
    raw = client.get("/api/v1/model/metrics").text
    assert '"resolution_m":10,' in raw
    assert '"resolution_m":1100,' in raw
    assert '"resolution_m":100,' in raw


# --------------------------------------------------------------------- version choice


def test_default_is_latest_version(client: TestClient, fake_repo: FakeModelRepository) -> None:
    fake_repo.add(_run("v2"), latest=False)
    fake_repo.add(_run("rules-v1"))
    response = client.get("/api/v1/model/metrics")
    assert response.status_code == 200
    assert response.json()["model_version"] == "rules-v1"
    assert ("run", None) in fake_repo.calls
    assert ("coverage", "rules-v1") in fake_repo.calls


def test_explicit_version(client: TestClient, fake_repo: FakeModelRepository) -> None:
    fake_repo.add(_run("v2"), latest=False)
    fake_repo.add(_run("rules-v1"))
    response = client.get("/api/v1/model/metrics", params={"model_version": "v2"})
    assert response.status_code == 200
    assert response.json()["model_version"] == "v2"
    assert ("coverage", "v2") in fake_repo.calls


def test_unknown_version_is_404(client: TestClient, fake_repo: FakeModelRepository) -> None:
    fake_repo.add(_run())
    response = client.get("/api/v1/model/metrics", params={"model_version": "nope"})
    assert response.status_code == 404
    assert "nope" in response.json()["detail"]


def test_no_model_run_is_404(client: TestClient) -> None:
    response = client.get("/api/v1/model/metrics")
    assert response.status_code == 404


# ------------------------------------------------------------------------- validation


def test_validation_null_before_validate_score(
    client: TestClient, fake_repo: FakeModelRepository
) -> None:
    fake_repo.add(_run(metrics={}))
    data = client.get("/api/v1/model/metrics").json()
    assert data["validation"] is None
    assert LIMITATION_NOT_VALIDATED in data["limitations"]
    assert LIMITATION_PRESENCE_BACKGROUND not in data["limitations"]


def test_validated_model_limitations(client: TestClient, fake_repo: FakeModelRepository):
    fake_repo.add(_run(metrics={"validation": VALIDATION}))
    limitations = client.get("/api/v1/model/metrics").json()["limitations"]
    assert LIMITATION_NOT_VALIDATED not in limitations
    assert LIMITATION_PRESENCE_BACKGROUND in limitations
    few = LIMITATION_FEW_PRESENCES.format(n=MIN_STABLE_PRESENCE)
    assert few not in limitations  # 42 presence cells


def test_few_presences_warns(client: TestClient, fake_repo: FakeModelRepository) -> None:
    fake_repo.add(_run(metrics={"validation": {**VALIDATION, "n_presence": 12}}))
    limitations = client.get("/api/v1/model/metrics").json()["limitations"]
    assert LIMITATION_FEW_PRESENCES.format(n=MIN_STABLE_PRESENCE) in limitations


@pytest.mark.parametrize("bad", [None, "NaN", float("nan"), float("inf")])
def test_undefined_boyce_is_null(bad: Any) -> None:
    result = build_model_metrics(
        version="rules-v1",
        created_at=CREATED_AT,
        params=PARAMS,
        k=0.5,
        metrics={"validation": {**VALIDATION, "boyce": bad}},
        coverage=COVERAGE,
    )
    assert result.validation is not None
    assert result.validation.boyce is None
    assert result.validation.auc == 0.71


@pytest.mark.parametrize(
    "validation",
    [
        "not a dict",
        {"auc": 0.7},  # missing counts, source and date
        {**VALIDATION, "n_presence": "many"},
        {**VALIDATION, "evaluated_at": "yesterday"},
    ],
)
def test_malformed_validation_is_null(validation: Any) -> None:
    result = build_model_metrics(
        version="rules-v1",
        created_at=CREATED_AT,
        params=PARAMS,
        k=0.5,
        metrics={"validation": validation},
        coverage=COVERAGE,
    )
    assert result.validation is None
    assert LIMITATION_NOT_VALIDATED in result.limitations


def test_extra_limitations_from_metrics() -> None:
    note = "Validation points are from 2025–2026; the map is for 2023."
    result = build_model_metrics(
        version="rules-v1",
        created_at=CREATED_AT,
        params=PARAMS,
        k=0.5,
        metrics={"validation": VALIDATION, "limitations": [note, "", 3]},
        coverage=COVERAGE,
    )
    assert note in result.limitations
    assert "" not in result.limitations
    assert result.limitations[-1] == LIMITATION_MEDICAL


# ---------------------------------------------------------------------- formula / grid


def test_additive_formula_expression() -> None:
    result = build_model_metrics(
        version="v1",
        created_at=CREATED_AT,
        params={**PARAMS, "risk_formula": "additive"},
        k=0.3,
        metrics={},
        coverage=COVERAGE,
    )
    assert result.formula.expression == "risk = score + k · NO2_norm"
    assert result.formula.k == 0.3


def test_unknown_formula_falls_back_to_its_name() -> None:
    result = build_model_metrics(
        version="old",
        created_at=CREATED_AT,
        params={},
        k=0.5,
        metrics=None,
        coverage=COVERAGE,
    )
    assert result.formula.name == "unknown"
    assert result.formula.expression == "unknown"
    assert result.formula.thresholds == []
    assert result.sources[-1].resolution_m == 10  # no resolution_m: native S2 grid


def test_k_comes_from_the_column_not_params() -> None:
    result = build_model_metrics(
        version="rules-v1",
        created_at=CREATED_AT,
        params={**PARAMS, "k": 9.0},
        k=0.5,
        metrics={},
        coverage=COVERAGE,
    )
    assert result.formula.k == 0.5


@pytest.mark.parametrize("resolution, expected", [(None, 10), (0, 10), (100, 100), (250.0, 250)])
def test_grid_resolution(resolution: Any, expected: int) -> None:
    result = build_model_metrics(
        version="rules-v1",
        created_at=CREATED_AT,
        params={**PARAMS, "resolution_m": resolution},
        k=0.5,
        metrics={},
        coverage=COVERAGE,
    )
    grid = result.sources[-1]
    assert grid.id == "grid"
    assert grid.resolution_m == expected
    assert isinstance(grid.resolution_m, int)


def test_thresholds_calibration_mismatch_is_a_limitation() -> None:
    result = build_model_metrics(
        version="rules-v1",
        created_at=CREATED_AT,
        params={**PARAMS, "thresholds_calibrated_for": "additive"},
        k=0.5,
        metrics={},
        coverage=COVERAGE,
    )
    assert any("calibrated for the 'additive' formula" in item for item in result.limitations)


def test_empty_coverage() -> None:
    result = build_model_metrics(
        version="rules-v1",
        created_at=CREATED_AT,
        params=PARAMS,
        k=0.5,
        metrics={},
        coverage=Coverage(periods=0, start_date=None, end_date=None, risk_cells=0),
    )
    dumped = result.model_dump(mode="json")
    assert dumped["coverage"] == {
        "periods": 0,
        "start_date": None,
        "end_date": None,
        "risk_cells": 0,
    }
