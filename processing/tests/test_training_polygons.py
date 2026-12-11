"""Unit tests for manual training-polygon ingestion and deterministic spatial splits."""

from __future__ import annotations

import random
from collections import Counter, defaultdict
from datetime import date
from pathlib import Path

import pytest

fiona = pytest.importorskip("fiona")
pytest.importorskip("psycopg2")
pytest.importorskip("pyproj")
pytest.importorskip("shapely")

from shapely import wkb  # noqa: E402
from shapely.geometry import MultiPolygon, Polygon, mapping  # noqa: E402

from scripts.load_training_polygons import (  # noqa: E402
    PreparedPolygon,
    assign_splits,
    block_id,
    read_polygon_files,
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
    geometry_type: str = "Unknown",
) -> None:
    options = {"crs": crs} if crs is not None else {}
    schema = {**SCHEMA, "geometry": geometry_type}
    with fiona.open(
        path,
        "w",
        driver="GPKG",
        layer="training_polygons",
        schema=schema,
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
        "invalid.gpkg",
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
    assert all(str(path) not in polygon.source_feature_id for polygon in first)
    assert [polygon.source_feature_id for polygon in second] == [
        polygon.source_feature_id for polygon in first
    ]
    assert {polygon.block_id for polygon in first} == {"1000m:420:4925"}
    assert {polygon.source_dataset for polygon in first} == {"multi"}


def test_multipolygon_parts_share_one_block_and_split_regardless_of_order(tmp_path: Path):
    parts = [square(420000, 4925000), square(423000, 4928000)]
    assert len({block_id(part.centroid.x, part.centroid.y, 1000) for part in parts}) == 2

    forward_path = tmp_path / "forward-multi.gpkg"
    reverse_path = tmp_path / "reverse-multi.gpkg"
    write_gpkg(forward_path, [(MultiPolygon(parts), PROPERTIES)])
    write_gpkg(reverse_path, [(MultiPolygon(list(reversed(parts))), PROPERTIES)])

    forward = read_polygons(forward_path)
    reverse = read_polygons(reverse_path)
    assign_splits(forward)
    assign_splits(reverse)

    assert len(forward) == len(reverse) == 2
    assert len({polygon.block_id for polygon in forward}) == 1
    assert len({polygon.split for polygon in forward}) == 1
    assert {polygon.block_id for polygon in forward} == {polygon.block_id for polygon in reverse}
    assert {polygon.split for polygon in forward} == {polygon.split for polygon in reverse}


def test_3d_polygon_is_flattened_before_wkb(tmp_path: Path):
    path = tmp_path / "three-d.gpkg"
    geometry = Polygon([(0, 0, 5), (10, 0, 5), (10, 10, 5), (0, 10, 5)])
    write_gpkg(path, [(geometry, PROPERTIES)], geometry_type="3D Polygon")

    polygons = read_polygons(path)
    assert len(polygons) == 1
    loaded = wkb.loads(polygons[0].geometry_wkb)
    assert not loaded.has_z


def test_two_files_in_the_same_block_share_one_split(tmp_path: Path):
    left = _dataset(tmp_path, "left", [(square(420100, 4925100), PROPERTIES)])
    right = _dataset(tmp_path, "right", [(square(420200, 4925200), PROPERTIES)])

    polygons = read_polygon_files([left, right])
    assign_splits(polygons, seed=14)

    assert {polygon.source_dataset for polygon in polygons} == {"left", "right"}
    assert {polygon.block_id for polygon in polygons} == {"1000m:420:4925"}
    assert len({polygon.split for polygon in polygons}) == 1


def test_duplicate_geopackage_stems_are_rejected(tmp_path: Path):
    first = tmp_path / "first" / "labels.gpkg"
    second = tmp_path / "second" / "labels.gpkg"
    first.parent.mkdir()
    second.parent.mkdir()
    write_gpkg(first, [(square(420000, 4925000), PROPERTIES)])
    write_gpkg(second, [(square(421000, 4925000), PROPERTIES)])

    with pytest.raises(ValueError, match="duplicate GeoPackage stems"):
        read_polygon_files([first, second])


def test_errors_from_every_file_are_reported_together(tmp_path: Path):
    good = _dataset(tmp_path, "good", [(square(420000, 4925000), PROPERTIES)])
    bad_label = _dataset(
        tmp_path,
        "bad-label",
        [(square(420000, 4925000), {**PROPERTIES, "label": "mystery"})],
    )
    bad_crs = tmp_path / "bad-crs.gpkg"
    write_gpkg(bad_crs, [(square(420000, 4925000), PROPERTIES)], crs="EPSG:4326")
    missing = tmp_path / "missing.gpkg"

    with pytest.raises(ValueError) as error:
        read_polygon_files([good, bad_label, bad_crs, missing])
    message = str(error.value)
    assert "bad-label.gpkg" in message
    assert "unknown label" in message
    assert "bad-crs.gpkg" in message
    assert "EPSG:4326" in message
    assert "missing.gpkg" in message


def test_single_file_accepts_a_source_dataset_override(tmp_path: Path):
    path = _dataset(tmp_path, "one", [(square(420000, 4925000), PROPERTIES)])

    polygons = read_polygon_files([path], source_dataset="custom")

    assert {polygon.source_dataset for polygon in polygons} == {"custom"}


def test_source_dataset_override_is_rejected_for_multiple_files(tmp_path: Path):
    first = _dataset(tmp_path, "first", [(square(420000, 4925000), PROPERTIES)])
    second = _dataset(tmp_path, "second", [(square(421000, 4925000), PROPERTIES)])

    with pytest.raises(ValueError, match="only allowed with a single GeoPackage"):
        read_polygon_files([first, second], source_dataset="override")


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


def _synthetic_polygons() -> list[PreparedPolygon]:
    """338 polygons over 45 blocks whose sizes vary and whose labels are skewed."""
    rng = random.Random(0)
    labels = ["ruderal", "lawn", "crops", "bare_soil", "buildings", "forest", "water"]
    weights = [0.5, 0.2, 0.1, 0.08, 0.06, 0.04, 0.02]
    polygons = []
    index = 0
    for block_index in range(45):
        for _ in range(rng.randint(6, 9)):
            polygons.append(
                PreparedPolygon(
                    source_feature_id=f"synthetic:{index}",
                    label=rng.choices(labels, weights=weights)[0],
                    source_image="synthetic",
                    acquired_on=date(2023, 7, 1),
                    labelled_by="tester",
                    block_id=f"1000m:{block_index}:0",
                    geometry_wkb=b"",
                    source_dataset="synthetic",
                )
            )
            index += 1
    return polygons


def _legacy_splits(polygons: list[PreparedPolygon], *, seed: int = 14) -> None:
    """The previous rule, kept only to prove the cost-based rule is closer."""
    block_labels: dict[str, set[str]] = defaultdict(set)
    block_polygons: dict[str, list[PreparedPolygon]] = defaultdict(list)
    for polygon in polygons:
        block_labels[polygon.block_id].add(polygon.label)
        block_polygons[polygon.block_id].append(polygon)

    block_ids = sorted(block_polygons)
    random.Random(seed).shuffle(block_ids)
    totals: Counter[str] = Counter()
    tests: Counter[str] = Counter()
    for current_block in block_ids:
        assign_test = any(
            tests[label] / totals[label] < 0.30 if totals[label] else True
            for label in block_labels[current_block]
        )
        split = "test" if assign_test else "train"
        for polygon in block_polygons[current_block]:
            polygon.split = split
            totals[polygon.label] += 1
            if assign_test:
                tests[polygon.label] += 1


def _split_cost(polygons: list[PreparedPolygon], *, test_fraction: float = 0.30) -> float:
    totals: Counter[str] = Counter(polygon.label for polygon in polygons)
    tests: Counter[str] = Counter(polygon.label for polygon in polygons if polygon.split == "test")
    cost = 0.0
    for label, total in totals.items():
        target = test_fraction * total
        cost += ((tests[label] - target) / target) ** 2
    return cost


def test_cost_based_split_is_closer_to_targets_and_deterministic():
    cost_based = _synthetic_polygons()
    assign_splits(cost_based, seed=14)
    repeated = _synthetic_polygons()
    assign_splits(repeated, seed=14)
    legacy = _synthetic_polygons()
    _legacy_splits(legacy, seed=14)

    assert [(polygon.block_id, polygon.split) for polygon in cost_based] == [
        (polygon.block_id, polygon.split) for polygon in repeated
    ]
    assert _split_cost(cost_based) < _split_cost(legacy)

    block_labels: dict[str, set[str]] = defaultdict(set)
    block_splits = {(polygon.block_id, polygon.split) for polygon in cost_based}
    for polygon in cost_based:
        block_labels[polygon.block_id].add(polygon.label)
    assert len(block_labels) == 45
    assert min(len(labels) for labels in block_labels.values()) >= 2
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
            source_dataset=polygon.source_dataset,
        )
        for polygon in polygons
    ]
    assign_splits(fresh, seed=14)
    return fresh
