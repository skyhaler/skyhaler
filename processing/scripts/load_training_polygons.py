#!/usr/bin/env python
"""Validate and load manually labelled training polygons from GeoPackage into PostGIS."""

from __future__ import annotations

import argparse
import math
import random
import sys
import warnings
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

import fiona
import psycopg2
from shapely import wkb
from shapely.geometry import shape
from shapely.validation import explain_validity

from skyhaler_processing.loader import get_database_url
from skyhaler_processing.training import ALLOWED_LABELS, LABEL_ORDER


@dataclass
class PreparedPolygon:
    source_feature_id: str
    label: str
    source_image: str
    acquired_on: date
    labelled_by: str
    block_id: str
    geometry_wkb: bytes
    split: str | None = None


def _property(properties: object, field: str) -> object:
    if properties is None:
        return None
    return properties.get(field)  # type: ignore[union-attr]


def _acquired_on(value: object) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return date.fromisoformat(str(value))


def block_id(centroid_x: float, centroid_y: float, block_size_m: int) -> str:
    """Return the stable metric-grid block identifier for a polygon centroid."""
    return (
        f"{block_size_m}m:{math.floor(centroid_x / block_size_m)}:"
        f"{math.floor(centroid_y / block_size_m)}"
    )


def read_polygons(
    path: Path,
    *,
    layer: str | None = None,
    label_field: str = "label",
    source_image_field: str = "source_image",
    acquired_on_field: str = "acquired_on",
    labelled_by_field: str = "labelled_by",
    block_size_m: int = 1000,
) -> list[PreparedPolygon]:
    """Read and validate every feature before any database connection is opened."""
    if block_size_m <= 0:
        raise ValueError("block size must be greater than zero")

    with fiona.open(path, layer=layer) as src:
        if not src.crs:
            raise ValueError(f"{path} has no declared CRS; EPSG:32635 is required")
        epsg = src.crs.to_epsg()
        if epsg != 32635:
            raise ValueError(f"{path} must use EPSG:32635, found EPSG:{epsg or 'unknown'}")
        layer_name = src.name
        features = sorted(src, key=lambda feature: str(feature.id))

    prepared: list[PreparedPolygon] = []
    errors: list[str] = []
    for feature in features:
        fid = str(feature.id)
        feature_id = f"{layer_name}:{fid}"
        properties = feature.get("properties")

        label_value = _property(properties, label_field)
        label = str(label_value).strip() if label_value is not None else ""
        if label not in ALLOWED_LABELS:
            errors.append(f"{feature_id}: unknown label {label!r}; allowed: {ALLOWED_LABELS}")

        image_value = _property(properties, source_image_field)
        source_image = str(image_value).strip() if image_value is not None else ""
        if not source_image:
            errors.append(f"{feature_id}: source_image must be non-empty")

        author_value = _property(properties, labelled_by_field)
        labelled_by = str(author_value).strip() if author_value is not None else ""
        if not labelled_by:
            errors.append(f"{feature_id}: labelled_by must be non-empty")

        try:
            acquired_on = _acquired_on(_property(properties, acquired_on_field))
        except (TypeError, ValueError):
            errors.append(f"{feature_id}: acquired_on must be a valid ISO date (YYYY-MM-DD)")
            acquired_on = None

        geometry_mapping = feature.get("geometry")
        if geometry_mapping is None:
            errors.append(f"{feature_id}: geometry is empty")
            continue
        try:
            geometry = shape(geometry_mapping)
        except Exception as exc:
            errors.append(f"{feature_id}: cannot read geometry: {exc}")
            continue
        if geometry.is_empty:
            errors.append(f"{feature_id}: geometry is empty")
            continue
        if geometry.geom_type not in {"Polygon", "MultiPolygon"}:
            errors.append(f"{feature_id}: expected Polygon/MultiPolygon, got {geometry.geom_type}")
            continue
        if not geometry.is_valid:
            errors.append(f"{feature_id}: invalid geometry: {explain_validity(geometry)}")
            continue

        is_multi = geometry.geom_type == "MultiPolygon"
        parts = list(geometry.geoms) if is_multi else [geometry]
        for part_index, part in enumerate(parts):
            part_id = f"{feature_id}:{part_index}" if is_multi else feature_id
            centroid = part.centroid
            prepared.append(
                PreparedPolygon(
                    source_feature_id=part_id,
                    label=label,
                    source_image=source_image,
                    acquired_on=acquired_on or date.min,
                    labelled_by=labelled_by,
                    block_id=block_id(centroid.x, centroid.y, block_size_m),
                    geometry_wkb=wkb.dumps(part),
                )
            )

    if errors:
        raise ValueError("training polygon validation failed:\n- " + "\n- ".join(errors))
    if not prepared:
        raise ValueError("no valid training polygons found")
    return sorted(prepared, key=lambda polygon: polygon.source_feature_id)


def assign_splits(
    polygons: list[PreparedPolygon], *, test_fraction: float = 0.30, seed: int = 14
) -> None:
    """Assign whole spatial blocks, using the deterministic D002 greedy rule."""
    if not 0.0 <= test_fraction <= 1.0:
        raise ValueError("test fraction must be between 0 and 1")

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
            tests[label] / totals[label] < test_fraction if totals[label] else True
            for label in block_labels[current_block]
        )
        split = "test" if assign_test else "train"
        for polygon in block_polygons[current_block]:
            polygon.split = split
            totals[polygon.label] += 1
            if assign_test:
                tests[polygon.label] += 1


def print_split_summary(polygons: list[PreparedPolygon]) -> None:
    counts: dict[str, Counter[str]] = defaultdict(Counter)
    for polygon in polygons:
        if polygon.split is not None:
            counts[polygon.label][polygon.split] += 1

    print("Clasă\ttrain\ttest\ttotal\tproporție test")
    for label in sorted(counts, key=LABEL_ORDER.__getitem__):
        train = counts[label]["train"]
        test = counts[label]["test"]
        total = train + test
        share = test / total if total else 0.0
        print(f"{label}\t{train}\t{test}\t{total}\t{share:.1%}")
        if not 0.20 <= share <= 0.40:
            warnings.warn(f"{label}: proporția test {share:.1%} este în afara 20–40%", stacklevel=2)
        if test < 5:
            warnings.warn(f"{label}: mai puțin de 5 poligoane test ({test})", stacklevel=2)
        if not train or not test:
            warnings.warn(f"{label}: clasa apare într-o singură împărțire", stacklevel=2)


def load_polygons(
    database_url: str,
    polygons: list[PreparedPolygon],
    *,
    source_dataset: str,
    truncate: bool = False,
) -> None:
    """Replace one dataset or the whole table in a single transaction."""
    with closing(psycopg2.connect(database_url)) as conn:
        try:
            with conn.cursor() as cur:
                if truncate:
                    cur.execute("TRUNCATE TABLE training_polygons RESTART IDENTITY")
                else:
                    cur.execute(
                        "DELETE FROM training_polygons WHERE source_dataset = %s",
                        (source_dataset,),
                    )
                for polygon in polygons:
                    cur.execute(
                        """
                        INSERT INTO training_polygons (
                            geom, label, source_image, acquired_on, labelled_by, split,
                            block_id, source_dataset, source_feature_id
                        )
                        VALUES (
                            ST_Transform(ST_SetSRID(ST_GeomFromWKB(%s), 32635), 4326),
                            %s, %s, %s, %s, %s, %s, %s, %s
                        )
                        """,
                        (
                            psycopg2.Binary(polygon.geometry_wkb),
                            polygon.label,
                            polygon.source_image,
                            polygon.acquired_on,
                            polygon.labelled_by,
                            polygon.split,
                            polygon.block_id,
                            source_dataset,
                            polygon.source_feature_id,
                        ),
                    )
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("geopackage", type=Path)
    parser.add_argument("--layer")
    parser.add_argument("--label-field", default="label")
    parser.add_argument("--source-image-field", default="source_image")
    parser.add_argument("--acquired-on-field", default="acquired_on")
    parser.add_argument("--labelled-by-field", default="labelled_by")
    parser.add_argument("--source-dataset")
    parser.add_argument("--block-size-m", type=int, default=1000)
    parser.add_argument("--test-fraction", type=float, default=0.30)
    parser.add_argument("--seed", type=int, default=14)
    parser.add_argument("--truncate", action="store_true")
    parser.add_argument("--database-url")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    source_dataset = args.source_dataset or args.geopackage.stem
    if not source_dataset.strip():
        print("error: source dataset must be non-empty", file=sys.stderr)
        return 1
    try:
        polygons = read_polygons(
            args.geopackage,
            layer=args.layer,
            label_field=args.label_field,
            source_image_field=args.source_image_field,
            acquired_on_field=args.acquired_on_field,
            labelled_by_field=args.labelled_by_field,
            block_size_m=args.block_size_m,
        )
        assign_splits(polygons, test_fraction=args.test_fraction, seed=args.seed)
        load_polygons(
            get_database_url(args.database_url),
            polygons,
            source_dataset=source_dataset,
            truncate=args.truncate,
        )
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print_split_summary(polygons)
    print(f"Au fost încărcate {len(polygons)} poligoane din {source_dataset!r}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
