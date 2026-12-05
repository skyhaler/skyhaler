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
from shapely import force_2d, wkb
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
    source_dataset: str | None = None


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
    source_dataset: str | None = None,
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

    dataset = source_dataset or path.stem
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
        error_id = f"{path}: {feature_id}"
        properties = feature.get("properties")

        label_value = _property(properties, label_field)
        label = str(label_value).strip() if label_value is not None else ""
        if label not in ALLOWED_LABELS:
            errors.append(f"{error_id}: unknown label {label!r}; allowed: {ALLOWED_LABELS}")

        image_value = _property(properties, source_image_field)
        source_image = str(image_value).strip() if image_value is not None else ""
        if not source_image:
            errors.append(f"{error_id}: source_image must be non-empty")

        author_value = _property(properties, labelled_by_field)
        labelled_by = str(author_value).strip() if author_value is not None else ""
        if not labelled_by:
            errors.append(f"{error_id}: labelled_by must be non-empty")

        try:
            acquired_on = _acquired_on(_property(properties, acquired_on_field))
        except (TypeError, ValueError):
            errors.append(f"{error_id}: acquired_on must be a valid ISO date (YYYY-MM-DD)")
            acquired_on = None

        geometry_mapping = feature.get("geometry")
        if geometry_mapping is None:
            errors.append(f"{error_id}: geometry is empty")
            continue
        try:
            geometry = shape(geometry_mapping)
        except Exception as exc:
            errors.append(f"{error_id}: cannot read geometry: {exc}")
            continue
        geometry = force_2d(geometry)
        if geometry.is_empty:
            errors.append(f"{error_id}: geometry is empty")
            continue
        if geometry.geom_type not in {"Polygon", "MultiPolygon"}:
            errors.append(f"{error_id}: expected Polygon/MultiPolygon, got {geometry.geom_type}")
            continue
        if not geometry.is_valid:
            errors.append(f"{error_id}: invalid geometry: {explain_validity(geometry)}")
            continue

        is_multi = geometry.geom_type == "MultiPolygon"
        parts = list(geometry.geoms) if is_multi else [geometry]
        feature_centroid = geometry.centroid
        feature_block_id = block_id(feature_centroid.x, feature_centroid.y, block_size_m)
        for part_index, part in enumerate(parts):
            part_id = f"{feature_id}:{part_index}" if is_multi else feature_id
            prepared.append(
                PreparedPolygon(
                    source_feature_id=part_id,
                    label=label,
                    source_image=source_image,
                    acquired_on=acquired_on or date.min,
                    labelled_by=labelled_by,
                    block_id=feature_block_id,
                    geometry_wkb=wkb.dumps(part),
                    source_dataset=dataset,
                )
            )

    if errors:
        raise ValueError("training polygon validation failed:\n- " + "\n- ".join(errors))
    if not prepared:
        raise ValueError(f"{path}: no valid training polygons found")
    return sorted(prepared, key=lambda polygon: polygon.source_feature_id)


def read_polygon_files(
    paths: list[Path],
    *,
    source_dataset: str | None = None,
    **kwargs: object,
) -> list[PreparedPolygon]:
    """Read every file first, then raise one error that names each failing file."""
    if source_dataset is not None:
        if not source_dataset.strip():
            raise ValueError("source dataset must be non-empty")
        if len(paths) != 1:
            raise ValueError("--source-dataset is only allowed with a single GeoPackage")

    by_stem: dict[str, list[Path]] = defaultdict(list)
    for path in paths:
        by_stem[path.stem].append(path)
    duplicates = {stem: files for stem, files in by_stem.items() if len(files) > 1}
    if duplicates:
        details = "; ".join(
            f"{stem}: {', '.join(str(path) for path in files)}"
            for stem, files in sorted(duplicates.items())
        )
        raise ValueError(f"duplicate GeoPackage stems: {details}")

    polygons: list[PreparedPolygon] = []
    errors: list[str] = []
    for path in paths:
        try:
            polygons.extend(
                read_polygons(path, source_dataset=source_dataset or path.stem, **kwargs)
            )
        except Exception as exc:
            message = str(exc)
            errors.append(message if str(path) in message else f"{path}: {message}")
    if errors:
        raise ValueError("\n".join(errors))
    return sorted(
        polygons, key=lambda polygon: (polygon.source_dataset or "", polygon.source_feature_id)
    )


def _relative_deviation(count: int, target: float) -> float:
    if target <= 0:
        return 0.0 if count == 0 else math.inf
    deviation = (count - target) / target
    return deviation * deviation


def assign_splits(
    polygons: list[PreparedPolygon], *, test_fraction: float = 0.30, seed: int = 14
) -> None:
    """Assign whole spatial blocks with a deterministic cost-based D002 greedy rule."""
    if not 0.0 <= test_fraction <= 1.0:
        raise ValueError("test fraction must be between 0 and 1")

    block_polygons: dict[str, list[PreparedPolygon]] = defaultdict(list)
    for polygon in polygons:
        block_polygons[polygon.block_id].append(polygon)

    totals: Counter[str] = Counter(polygon.label for polygon in polygons)
    targets = {label: test_fraction * total for label, total in totals.items()}

    shuffled = sorted(block_polygons)
    random.Random(seed).shuffle(shuffled)
    shuffle_order = {current_block: index for index, current_block in enumerate(shuffled)}
    block_ids = sorted(
        block_polygons,
        key=lambda current_block: (
            -len(block_polygons[current_block]),
            shuffle_order[current_block],
        ),
    )

    tests: Counter[str] = Counter()
    cost = sum(_relative_deviation(0, targets[label]) for label in totals)
    for current_block in block_ids:
        block_counts = Counter(polygon.label for polygon in block_polygons[current_block])
        candidate_cost = cost
        for label, increment in block_counts.items():
            candidate_cost -= _relative_deviation(tests[label], targets[label])
            candidate_cost += _relative_deviation(tests[label] + increment, targets[label])

        assign_test = candidate_cost < cost
        split = "test" if assign_test else "train"
        if assign_test:
            cost = candidate_cost
            tests.update(block_counts)
        for polygon in block_polygons[current_block]:
            polygon.split = split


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


def _table_contents(cur) -> tuple[int, list[str]]:
    cur.execute("SELECT count(*) FROM training_polygons")
    row_count = cur.fetchone()[0]
    cur.execute(
        """
        SELECT DISTINCT COALESCE(source_dataset, '(fără source_dataset)')
        FROM training_polygons
        ORDER BY 1
        """
    )
    return row_count, [row[0] for row in cur.fetchall()]


def load_polygons(
    database_url: str,
    polygons: list[PreparedPolygon],
    *,
    truncate: bool = False,
) -> None:
    """Replace the table only when explicitly allowed; never truncate silently."""
    missing = [polygon.source_feature_id for polygon in polygons if not polygon.source_dataset]
    if missing:
        raise ValueError(f"polygons without source_dataset: {', '.join(missing)}")

    incoming_datasets = sorted({polygon.source_dataset or "" for polygon in polygons})
    with closing(psycopg2.connect(database_url)) as conn:
        try:
            with conn.cursor() as cur:
                existing_count, existing_datasets = _table_contents(cur)
                if existing_count and not truncate:
                    raise ValueError(
                        f"tabelul training_polygons conține deja {existing_count} rânduri "
                        f"din seturile: {', '.join(existing_datasets)}. "
                        "Toate fișierele etichetatorilor trebuie încărcate împreună într-o "
                        "singură rulare; adaugă --truncate pentru a înlocui tabelul."
                    )

                if truncate:
                    if existing_count:
                        print(
                            f"Se elimină {existing_count} rânduri din seturile: "
                            f"{', '.join(existing_datasets)}."
                        )
                    else:
                        print("Tabelul training_polygons este gol; nu se elimină nimic.")
                    print(
                        f"Se încarcă {len(polygons)} poligoane din seturile: "
                        f"{', '.join(incoming_datasets)}."
                    )
                    lost = sorted(set(existing_datasets) - set(incoming_datasets))
                    if lost:
                        print(
                            "Atenție: seturile existente care nu apar în fișierele noi "
                            f"vor fi pierdute: {', '.join(lost)}."
                        )
                    cur.execute("TRUNCATE TABLE training_polygons RESTART IDENTITY")
                elif not existing_count:
                    print(
                        f"Tabelul training_polygons este gol; se încarcă {len(polygons)} "
                        f"poligoane din seturile: {', '.join(incoming_datasets)}."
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
                            polygon.source_dataset,
                            polygon.source_feature_id,
                        ),
                    )
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("geopackages", type=Path, nargs="+")
    parser.add_argument("--layer")
    parser.add_argument("--label-field", default="label")
    parser.add_argument("--source-image-field", default="source_image")
    parser.add_argument("--acquired-on-field", default="acquired_on")
    parser.add_argument("--labelled-by-field", default="labelled_by")
    parser.add_argument("--source-dataset")
    parser.add_argument("--block-size-m", type=int, default=1000)
    parser.add_argument("--test-fraction", type=float, default=0.30)
    parser.add_argument("--seed", type=int, default=14)
    parser.add_argument(
        "--truncate",
        action="store_true",
        help=("înlocuiește toate rândurile existente; obligatoriu când tabelul nu este gol"),
    )
    parser.add_argument("--database-url")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.source_dataset is not None:
        if not args.source_dataset.strip():
            print("error: source dataset must be non-empty", file=sys.stderr)
            return 1
        if len(args.geopackages) != 1:
            print(
                "error: --source-dataset is only allowed with a single GeoPackage",
                file=sys.stderr,
            )
            return 1
    try:
        polygons = read_polygon_files(
            args.geopackages,
            source_dataset=args.source_dataset,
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
            truncate=args.truncate,
        )
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    datasets = sorted({polygon.source_dataset or "" for polygon in polygons})
    print_split_summary(polygons)
    print(
        f"Au fost încărcate {len(polygons)} poligoane din {len(datasets)} fișier(e): "
        f"{', '.join(datasets)}."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
