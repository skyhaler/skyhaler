"""Small PostGIS integration suite for sector/training loaders and the validation report.

Run Alembic first. These tests truncate only their tables and refuse every non-test database.
"""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path
from typing import Any

import pytest

fiona = pytest.importorskip("fiona")
psycopg2 = pytest.importorskip("psycopg2")
pytest.importorskip("pyproj")
pytest.importorskip("shapely")

from pyproj import Transformer  # noqa: E402
from shapely import wkb  # noqa: E402
from shapely.geometry import Polygon, mapping  # noqa: E402

from scripts import (  # noqa: E402
    load_sectors,
    load_training_polygons,
    validate_training_polygons,
)
from scripts.load_training_polygons import (  # noqa: E402
    PreparedPolygon,
    assign_splits,
    read_polygons,
)
from skyhaler_processing.loader import get_database_url  # noqa: E402

DATABASE_URL = os.getenv("SKYHALER_TEST_DATABASE_URL")
TEST_DB_NAME = (
    DATABASE_URL.replace("+psycopg2", "").rsplit("/", 1)[-1].split("?")[0] if DATABASE_URL else ""
)
pytestmark = [
    pytest.mark.skipif(not DATABASE_URL, reason="SKYHALER_TEST_DATABASE_URL is not set"),
    pytest.mark.skipif(
        not TEST_DB_NAME.endswith("_test"),
        reason="refusing to modify a database whose name does not end in _test",
    ),
]

PROPERTIES = {
    "label": "ruderal",
    "source_image": "integration-image",
    "acquired_on": "2023-07-01",
    "labelled_by": "integration-test",
}
SCHEMA = {
    "geometry": "Polygon",
    "properties": {
        "label": "str",
        "source_image": "str",
        "acquired_on": "str",
        "labelled_by": "str",
    },
}


def square(x: float, y: float, size: float = 10) -> Polygon:
    return Polygon([(x, y), (x + size, y), (x + size, y + size), (x, y + size)])


def prepared(
    feature_id: str,
    geometry: Polygon,
    label: str,
    split: str,
    current_block: str,
    source_dataset: str = "integration",
) -> PreparedPolygon:
    return PreparedPolygon(
        source_feature_id=feature_id,
        label=label,
        source_image="integration-image",
        acquired_on=date(2023, 7, 1),
        labelled_by="integration-test",
        block_id=current_block,
        geometry_wkb=wkb.dumps(geometry),
        split=split,
        source_dataset=source_dataset,
    )


@pytest.fixture(autouse=True)
def clean_tables():
    assert DATABASE_URL is not None
    with psycopg2.connect(get_database_url(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE training_polygons, sectors RESTART IDENTITY")


SECTOR_BASE_X = 419500
SECTOR_BASE_Y = 4924500
SECTOR_SIZE_M = 900
SECTOR_STEP_M = 1000


def metric_square_to_wgs84(x: float, y: float, size: float) -> Polygon:
    transformer = Transformer.from_crs(32635, 4326, always_xy=True)
    corners = [(x, y), (x + size, y), (x + size, y + size), (x, y + size), (x, y)]
    return Polygon([transformer.transform(px, py) for px, py in corners])


def training_gpkg(path: Path) -> list[PreparedPolygon]:
    with fiona.open(
        path,
        "w",
        driver="GPKG",
        layer="training_polygons",
        schema=SCHEMA,
        crs="EPSG:32635",
    ) as dst:
        for index in range(3):
            properties = dict(PROPERTIES)
            properties["label"] = "ruderal" if index % 2 else "lawn"
            dst.write(
                {
                    "geometry": mapping(
                        square(
                            SECTOR_BASE_X + 50 + index * SECTOR_STEP_M,
                            SECTOR_BASE_Y + 50,
                        )
                    ),
                    "properties": properties,
                }
            )
    polygons = read_polygons(path)
    assign_splits(polygons)
    return polygons


def stored_rows(url: str) -> list[tuple[Any, ...]]:
    with psycopg2.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT source_dataset, source_feature_id, label, split, block_id,
                       ST_AsEWKB(geom)
                FROM training_polygons
                ORDER BY source_dataset, source_feature_id
                """
            )
            return cur.fetchall()


def test_training_load_rebuilds_table_idempotently_and_atomically(tmp_path: Path, monkeypatch):
    assert DATABASE_URL is not None
    polygons = training_gpkg(tmp_path / "first.gpkg") + training_gpkg(tmp_path / "other.gpkg")
    url = get_database_url(DATABASE_URL)

    load_training_polygons.load_polygons(url, polygons)
    first_load = stored_rows(url)

    with psycopg2.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT source_dataset, count(*) FROM training_polygons
                GROUP BY source_dataset ORDER BY source_dataset
                """
            )
            assert cur.fetchall() == [("first", 3), ("other", 3)]
            cur.execute(
                """
                SELECT ST_X(ST_Centroid(geom)), ST_Y(ST_Centroid(geom))
                FROM training_polygons
                """
            )
            centroids = cur.fetchall()
            assert centroids
            for longitude, latitude in centroids:
                assert 25.9 < longitude < 26.3
                assert 44.3 < latitude < 44.6

    load_training_polygons.load_polygons(url, polygons, truncate=True)
    assert stored_rows(url) == first_load

    real_connect = psycopg2.connect

    class FailingCursor:
        def __init__(self, cursor: Any):
            self.cursor = cursor
            self.inserts = 0

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return self.cursor.__exit__(*args)

        def execute(self, query, params=None):
            if query.lstrip().startswith("INSERT INTO training_polygons"):
                self.inserts += 1
                if self.inserts == 2:
                    raise RuntimeError("injected mid-insert failure")
            return self.cursor.execute(query, params)

        def __getattr__(self, name):
            return getattr(self.cursor, name)

    class FailingConnection:
        def __init__(self, connection):
            self.connection = connection

        def cursor(self):
            return FailingCursor(self.connection.cursor())

        def close(self):
            return self.connection.close()

        def __getattr__(self, name):
            return getattr(self.connection, name)

    monkeypatch.setattr(
        load_training_polygons.psycopg2,
        "connect",
        lambda database_url: FailingConnection(real_connect(database_url)),
    )
    with pytest.raises(RuntimeError, match="injected"):
        load_training_polygons.load_polygons(url, polygons, truncate=True)
    monkeypatch.undo()

    assert stored_rows(url) == first_load


def test_training_load_empty_table_needs_no_truncate(tmp_path: Path):
    assert DATABASE_URL is not None
    url = get_database_url(DATABASE_URL)
    polygons = training_gpkg(tmp_path / "empty-start.gpkg")

    load_training_polygons.load_polygons(url, polygons, truncate=False)

    with psycopg2.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT source_dataset, count(*) FROM training_polygons "
                "GROUP BY source_dataset ORDER BY source_dataset"
            )
            assert cur.fetchall() == [("empty-start", 3)]


def test_training_load_refuses_non_empty_table_without_truncate(tmp_path: Path):
    assert DATABASE_URL is not None
    url = get_database_url(DATABASE_URL)
    first = training_gpkg(tmp_path / "first.gpkg")
    other = training_gpkg(tmp_path / "other.gpkg")

    load_training_polygons.load_polygons(url, first)
    before = stored_rows(url)

    with pytest.raises(ValueError) as error:
        load_training_polygons.load_polygons(url, other)

    message = str(error.value)
    assert "3" in message
    assert "first" in message
    assert "--truncate" in message
    assert stored_rows(url) == before


def test_training_load_with_truncate_reports_removed_and_loaded_datasets(tmp_path: Path, capsys):
    assert DATABASE_URL is not None
    url = get_database_url(DATABASE_URL)
    first = training_gpkg(tmp_path / "first.gpkg")
    other = training_gpkg(tmp_path / "other.gpkg")

    load_training_polygons.load_polygons(url, first)
    capsys.readouterr()

    load_training_polygons.load_polygons(url, other, truncate=True)
    output = capsys.readouterr().out

    assert "3" in output
    assert "first" in output
    assert "other" in output
    assert "pierdute" in output

    with psycopg2.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT source_dataset, count(*) FROM training_polygons "
                "GROUP BY source_dataset ORDER BY source_dataset"
            )
            assert cur.fetchall() == [("other", 3)]


def sector_geojson(path: Path) -> None:
    features = []
    for index in range(6):
        geometry = metric_square_to_wgs84(
            SECTOR_BASE_X + index * SECTOR_STEP_M,
            SECTOR_BASE_Y,
            SECTOR_SIZE_M,
        )
        features.append(
            {
                "type": "Feature",
                "properties": {"name": f"Sector {index + 1}"},
                "geometry": mapping(geometry),
            }
        )
    path.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}), encoding="utf-8"
    )


def seed_report_data(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    path = tmp_path / "sectors.geojson"
    sector_geojson(path)
    load_sectors.load(
        get_database_url(DATABASE_URL), load_sectors.read_sectors(path), truncate=True
    )
    shared_block = "1000m:419:4924"
    polygons = [
        prepared(
            "layer:1",
            square(SECTOR_BASE_X + 100, SECTOR_BASE_Y + 100),
            "ruderal",
            "train",
            shared_block,
            "bad",
        ),
        prepared(
            "layer:2",
            square(SECTOR_BASE_X + 105, SECTOR_BASE_Y + 105),
            "lawn",
            "test",
            shared_block,
            "bad",
        ),
        prepared("layer:3", square(0, 0), "forest", "train", "1000m:0:0", "bad"),
    ]
    load_training_polygons.load_polygons(get_database_url(DATABASE_URL), polygons)


def test_sectors_loader_loads_six_valid_multipolygons(tmp_path: Path):
    assert DATABASE_URL is not None
    path = tmp_path / "sectors.geojson"
    sector_geojson(path)
    sectors = load_sectors.read_sectors(path)
    load_sectors.validate(sectors, 6)
    load_sectors.load(get_database_url(DATABASE_URL), sectors, truncate=True)

    with psycopg2.connect(get_database_url(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT count(*), count(DISTINCT name),
                       sum((NOT ST_IsValid(geom) OR ST_IsEmpty(geom))::int),
                       count(*) FILTER (WHERE GeometryType(geom) = 'MULTIPOLYGON')
                FROM sectors
                """
            )
            assert cur.fetchone() == (6, 6, 0, 6)


def test_report_detects_overlap_block_leak_and_outside_sector(tmp_path: Path, capsys):
    assert DATABASE_URL is not None
    seed_report_data(tmp_path)
    capsys.readouterr()

    exit_code = validate_training_polygons.main(
        [
            "--database-url",
            DATABASE_URL,
            "--source-dataset",
            "bad",
            "--format",
            "json",
        ]
    )
    report = json.loads(capsys.readouterr().out)
    assert exit_code == 1
    assert report["failed"]
    assert len(report["checks"]["positive_negative_overlaps"]) == 1
    assert len(report["checks"]["block_split_leaks"]) == 1
    assert [row["label"] for row in report["outside_sectors"]] == ["forest"]

    exit_code = validate_training_polygons.main(
        ["--database-url", DATABASE_URL, "--source-dataset", "bad", "--format", "text"]
    )
    captured = capsys.readouterr()
    assert exit_code == 1
    assert "Poligoane totale: 3" in captured.out
    assert "error:" not in captured.err


def test_report_text_runs_without_source_dataset_filter(tmp_path: Path, capsys):
    assert DATABASE_URL is not None
    seed_report_data(tmp_path)
    capsys.readouterr()

    exit_code = validate_training_polygons.main(
        ["--database-url", DATABASE_URL, "--format", "text"]
    )
    captured = capsys.readouterr()
    assert exit_code == 1
    assert "Poligoane totale: 3" in captured.out
    assert "Poligoane în afara sectoarelor: 1" in captured.out
    assert "error:" not in captured.err
