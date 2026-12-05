#!/usr/bin/env python
"""Load the Bucharest sector boundaries (GeoJSON, EPSG:4326) into the `sectors` table.

Usage (from the repo root):
    python processing/scripts/load_sectors.py processing/aoi/sectors.geojson --truncate

The whole run is one transaction: any error leaves the database untouched.
Re-running without --truncate replaces sectors with the same name.

Source of the GeoJSON: OpenStreetMap contributors, ODbL 1.0 (same as the AOI).
"""

from __future__ import annotations

import argparse
import json
import sys
from contextlib import closing
from pathlib import Path

import psycopg2

from skyhaler_processing.loader import get_database_url

POLYGONAL = {"Polygon", "MultiPolygon"}
EXPECTED_SECTORS = 6


def read_sectors(path: Path) -> list[tuple[str, str]]:
    """Return [(name, geometry_json)] for every polygonal feature, sorted by name."""
    data = json.loads(path.read_text(encoding="utf-8"))
    if data.get("type") != "FeatureCollection":
        raise ValueError(f"{path} is not a GeoJSON FeatureCollection")

    crs = data.get("crs")
    if crs is not None:
        crs_name = str(crs.get("properties", {}).get("name", "")).upper()
        if not ("4326" in crs_name or "CRS84" in crs_name):
            raise ValueError(f"{path} must use EPSG:4326, found {crs_name or 'unknown CRS'}")

    sectors: list[tuple[str, str]] = []
    for feature in data.get("features", []):
        geometry = feature.get("geometry") or {}
        if geometry.get("type") not in POLYGONAL:
            continue  # overpass-turbo also exports label nodes; ignore them
        props = feature.get("properties") or {}
        tags = props.get("tags") or {}
        name = props.get("name") or tags.get("name")
        if not name or not str(name).strip():
            raise ValueError("a polygon feature has no name")
        sectors.append((str(name).strip(), json.dumps(geometry)))

    sectors.sort(key=lambda item: item[0])
    return sectors


def validate(sectors: list[tuple[str, str]], expected: int) -> None:
    names = [name for name, _ in sectors]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise ValueError(f"duplicate sector names: {duplicates}")
    if expected and len(sectors) != expected:
        raise ValueError(
            f"expected {expected} sectors, found {len(sectors)}: {names}. "
            "Fix the GeoJSON or pass --expected 0 to skip this check."
        )


def load(database_url: str, sectors: list[tuple[str, str]], truncate: bool) -> None:
    with closing(psycopg2.connect(database_url)) as conn:
        try:
            with conn.cursor() as cur:
                if truncate:
                    # No CASCADE on purpose: fail loudly if something references sectors.
                    cur.execute("TRUNCATE TABLE sectors RESTART IDENTITY")
                for name, geometry_json in sectors:
                    if not truncate:
                        cur.execute("DELETE FROM sectors WHERE name = %s", (name,))
                    cur.execute(
                        """
                        INSERT INTO sectors (name, geom)
                        VALUES (
                            %s,
                            ST_Multi(
                                ST_CollectionExtract(
                                    ST_MakeValid(ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326)),
                                    3
                                )
                            )
                        )
                        RETURNING ST_IsValid(geom), ST_IsEmpty(geom)
                        """,
                        (name, geometry_json),
                    )
                    valid, empty = cur.fetchone()
                    if not valid or empty:
                        raise ValueError(f"sector {name!r} is invalid or empty after loading")
            conn.commit()
        except Exception:
            conn.rollback()
            raise


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("geojson", type=Path, help="GeoJSON with the sector polygons (EPSG:4326)")
    parser.add_argument("--truncate", action="store_true", help="empty the sectors table first")
    parser.add_argument(
        "--expected",
        type=int,
        default=EXPECTED_SECTORS,
        help="expected number of sectors (0 disables the check)",
    )
    parser.add_argument("--database-url", default=None)
    args = parser.parse_args(argv)

    try:
        sectors = read_sectors(args.geojson)
        validate(sectors, args.expected)
        load(get_database_url(args.database_url), sectors, args.truncate)
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    print(f"Loaded {len(sectors)} sectors: {', '.join(name for name, _ in sectors)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
