"""Small PostGIS integration suite for sector/training loaders and the validation report.

Run Alembic first. These tests truncate only their tables and refuse every non-test database.
"""

from __future__ import annotations

import json
import os
from datetime import date
from pathlib import Path
from typing import Any

import fiona
import psycopg2
import pytest
from pyproj import Transformer
from shapely import wkb
from shapely.geometry import Polygon, mapping

from scripts import load_sectors, load_training_polygons, validate_training_polygons
from scripts.load_training_polygons import PreparedPolygon, assign_splits, read_polygons
from skyhaler_processing.loader import get_database_url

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
    )


@pytest.fixture(autouse=True)
def clean_tables():
    assert DATABASE_URL is not None
    with psycopg2.connect(get_database_url(DATABASE_URL)) as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE TABLE training_polygons, sectors RESTART IDENTITY")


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
                    "geometry": mapping(square(420000 + index * 1100, 4925000)),
                    "properties": properties,
                }
            )
    polygons = read_polygons(path)
    assign_splits(polygons)
    return polygons


def test_training_load_is_idempotent_dataset_scoped_and_atomic(tmp_path: Path, monkeypatch):
    assert DATABASE_URL is not None
    polygons = training_gpkg(tmp_path / "training.gpkg")
    url = get_database_url(DATABASE_URL)
    load_training_polygons.load_polygons(url, polygons, source_dataset="first")
    load_training_polygons.load_polygons(url, polygons, source_dataset="other")
    load_training_polygons.load_polygons(url, polygons, source_dataset="first")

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
                SELECT source_feature_id, label, split, block_id, ST_AsEWKB(geom)
                FROM training_polygons WHERE source_dataset = 'first'
                ORDER BY source_feature_id
                """
            )
            before = cur.fetchall()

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
        load_training_polygons.load_polygons(url, polygons, source_dataset="first")
    monkeypatch.undo()

    with psycopg2.connect(url) as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT source_feature_id, label, split, block_id, ST_AsEWKB(geom)
                FROM training_polygons WHERE source_dataset = 'first'
                ORDER BY source_feature_id
                """
            )
            assert cur.fetchall() == before


def sector_geojson(path: Path) -> None:
    transformer = Transformer.from_crs(32635, 4326, always_xy=True)
    lon, lat = transformer.transform(420000, 4925000)
    features = []
    for index in range(6):
        x = lon + index * 0.01
        y = lat
        geometry = square(x, y, 0.009)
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
    path = tmp_path / "sectors.geojson"
    sector_geojson(path)
    load_sectors.load(
        get_database_url(DATABASE_URL), load_sectors.read_sectors(path), truncate=True
    )
    shared_block = "1000m:420:4925"
    polygons = [
        prepared("layer:1", square(420000, 4925000), "ruderal", "train", shared_block),
        prepared("layer:2", square(420005, 4925005), "lawn", "test", shared_block),
        prepared("layer:3", square(0, 0), "forest", "train", "1000m:0:0"),
    ]
    load_training_polygons.load_polygons(
        get_database_url(DATABASE_URL), polygons, source_dataset="bad"
    )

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
    assert len(report["outside_sectors"]) == 1
