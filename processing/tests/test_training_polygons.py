"""Unit tests for manual training-polygon ingestion and deterministic spatial splits."""

from __future__ import annotations

from pathlib import Path

import fiona
import pytest
from shapely.geometry import MultiPolygon, Polygon, mapping

from scripts.load_training_polygons import (
    PreparedPolygon,
    assign_splits,
    block_id,
    read_polygons,
)

PROPERTIES = {
    "label": "ruderal",
    "source_image": "test-image",
    "acquired_on": "2023-07-01",
    "labelled_by": "tester",
}
SCHEMA = {
    "geometry": "Unknown",
    "properties": {
        "label": "str",
        "source_image": "str",
        "acquired_on": "str",
        "labelled_by": "str",
    },
}


def write_gpkg(
    path: Path,
    features: list[tuple[object, dict[str, object]]],
    *,
    crs: str | None = "EPSG:32635",
) -> None:
    options = {"crs": crs} if crs is not None else {}
    with fiona.open(
        path,
        "w",
        driver="GPKG",
        layer="training_polygons",
        schema=SCHEMA,
        **options,
    ) as dst:
        for geometry, properties in features:
            dst.write({"geometry": mapping(geometry), "properties": properties})


def square(x: float, y: float, size: float = 10) -> Polygon:
    return Polygon([(x, y), (x + size, y), (x + size, y + size), (x, y + size)])


def test_wrong_or_missing_crs_is_rejected(tmp_path: Path):
    for crs, expected in [("EPSG:4326", "EPSG:4326"), (None, "no declared CRS")]:
        path = tmp_path / f"{crs or 'missing'}.gpkg"
        write_gpkg(path, [(square(420000, 4925000), PROPERTIES)], crs=crs)
        with pytest.raises(ValueError, match=expected):
            read_polygons(path)


def test_all_feature_validation_errors_are_reported_together(tmp_path: Path):
    path = tmp_path / "invalid.gpkg"
    bowtie = Polygon([(0, 0), (10, 10), (0, 10), (10, 0)])
    write_gpkg(
        path,
        [
            (
                bowtie,
                {
                    "label": "unknown",
                    "source_image": "",
                    "acquired_on": "not-a-date",
                    "labelled_by": "",
                },
            )
        ],
    )

    with pytest.raises(ValueError) as error:
        read_polygons(path)
    message = str(error.value)
    for expected in [
        "unknown label",
        "source_image",
        "labelled_by",
        "acquired_on",
        "Self-intersection",
    ]:
        assert expected in message


def test_block_ids_and_multipolygon_explosion_are_stable(tmp_path: Path):
    assert block_id(420100, 4925100, 1000) == "1000m:420:4925"
    path = tmp_path / "multi.gpkg"
    geometry = MultiPolygon([square(420000, 4925000), square(421200, 4926200)])
    write_gpkg(path, [(geometry, PROPERTIES)])

    first = read_polygons(path)
    second = read_polygons(path)
    assert [polygon.source_feature_id for polygon in first] == [
        "training_polygons:1:0",
        "training_polygons:1:1",
    ]
    assert [polygon.source_feature_id for polygon in second] == [
        polygon.source_feature_id for polygon in first
    ]
    assert len({polygon.block_id for polygon in first}) == 2


def split_by_image(polygons: list[PreparedPolygon]) -> dict[str, str | None]:
    return {polygon.source_image: polygon.split for polygon in polygons}


def test_spatial_split_is_deterministic_and_independent_of_feature_order(tmp_path: Path):
    features = []
    for index in range(12):
        properties = dict(PROPERTIES)
        properties["label"] = "ruderal" if index % 2 else "lawn"
        properties["source_image"] = f"image-{index}"
        features.append((square(420000 + index * 1100, 4925000), properties))

    forward = read_polygons(_dataset(tmp_path, "forward", features))
    reverse = read_polygons(_dataset(tmp_path, "reverse", list(reversed(features))))
    assign_splits(forward, seed=14)
    assign_splits(reverse, seed=14)

    assert split_by_image(forward) == split_by_image(reverse)
    assert split_by_image(forward) == split_by_image(_fresh_split(forward))
    block_splits = {(polygon.block_id, polygon.split) for polygon in forward}
    assert len({item[0] for item in block_splits}) == len(block_splits)


def _dataset(tmp_path: Path, name: str, features: list[tuple[object, dict[str, object]]]) -> Path:
    path = tmp_path / f"{name}.gpkg"
    write_gpkg(path, features)
    return path


def _fresh_split(polygons: list[PreparedPolygon]) -> list[PreparedPolygon]:
    fresh = [
        PreparedPolygon(
            source_feature_id=polygon.source_feature_id,
            label=polygon.label,
            source_image=polygon.source_image,
            acquired_on=polygon.acquired_on,
            labelled_by=polygon.labelled_by,
            block_id=polygon.block_id,
            geometry_wkb=polygon.geometry_wkb,
        )
        for polygon in polygons
    ]
    assign_splits(fresh, seed=14)
    return fresh
