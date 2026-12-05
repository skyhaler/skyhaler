"""Prepare the VHR imagery (issue #13): reproject, clip to Bucharest, COG + overviews, mosaics.

Reads ``vhr.source_dir`` and writes to ``vhr.output_dir`` (both in config.yaml, under the
git-ignored data/ folder). Licensed imagery: never commit, upload or host the outputs.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import rasterio
from rasterio.warp import transform_bounds

from skyhaler_processing.config import load_config
from skyhaler_processing.vhr import (
    MANIFEST_NAME,
    aoi_geometry,
    check_output,
    discover_sources,
    geometry_bounds,
    run,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Pregătește imaginile VHR: reproiectare în crs.metric, decupare pe zona de studiu, "
            "COG cu overviews și mozaicuri VRT pe dată."
        )
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Doar listează imaginile găsite și dacă acoperă zona de studiu; nu scrie nimic.",
    )
    parser.add_argument(
        "--overwrite", action="store_true", help="Reprocesează și imaginile deja procesate."
    )
    parser.add_argument(
        "--only", type=str, default=None, help="Procesează doar fișierele care conțin acest text."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verifică rezultatele existente (CRS, COG, overviews, mască, credit); nu procesează.",
    )
    return parser


def _dry_run(config) -> int:
    vhr = config.require_vhr()
    sources = discover_sources(vhr.source_dir, vhr.sensors)
    if not sources:
        print(f"Nu am găsit imagini VHR ({', '.join(vhr.sensors)}) în {vhr.source_dir}")
        return 1
    aoi = aoi_geometry(config.aoi_geojson())
    aoi_box = geometry_bounds(aoi)
    print(f"Zona de studiu (WGS84): {tuple(round(v, 4) for v in aoi_box)}")
    for source in sources:
        with rasterio.open(source.path) as src:
            if src.crs is None:
                print(f"  {source.path.name}: FĂRĂ CRS, nu poate fi procesat")
                continue
            box = transform_bounds(src.crs, "EPSG:4326", *src.bounds, densify_pts=21)
            overlaps = not (
                box[2] <= aoi_box[0]
                or box[0] >= aoi_box[2]
                or box[3] <= aoi_box[1]
                or box[1] >= aoi_box[3]
            )
            print(
                f"  {source.path.name}: {src.width}x{src.height} px, {src.count} benzi "
                f"{src.dtypes[0]}, CRS {src.crs.to_string()}, pixel {src.res[0]:.3g}, "
                f"nodata {src.nodata}, "
                + (f"-> {source.stem}.tif" if overlaps else "în afara zonei de studiu")
            )
    return 0


def _check(config) -> int:
    vhr = config.require_vhr()
    outputs = sorted(vhr.output_dir.glob("*.tif"))
    outputs = [p for p in outputs if not p.name.endswith(".tmp.tif")]
    if not outputs:
        print(f"Nu există rezultate în {vhr.output_dir}")
        return 1
    failed = 0
    for path in outputs:
        checks = check_output(path, config.crs.metric)
        bad = [name for name, ok in checks.items() if not ok]
        failed += bool(bad)
        print(f"  {'OK  ' if not bad else 'EROARE'} {path.name}" + (f": {bad}" if bad else ""))
    for vrt in sorted(vhr.output_dir.glob("*.vrt")):
        with rasterio.open(vrt) as ds:
            print(f"  OK   {vrt.name}: {ds.width}x{ds.height} px, {ds.count} benzi")
    print(f"{len(outputs) - failed}/{len(outputs)} imagini trec toate verificările.")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = load_config()
    if args.dry_run:
        return _dry_run(config)
    if args.check:
        return _check(config)
    result = run(config, overwrite=args.overwrite, only=args.only)
    print(
        f"Gata: {len(result.outputs)} imagini, {len(result.mosaics)} mozaicuri, "
        f"{len(result.skipped_outside_aoi)} în afara zonei, "
        f"{len(result.skipped_existing)} deja procesate. "
        f"Vezi {Path(config.require_vhr().output_dir) / MANIFEST_NAME}"
    )
    return _check(config)


if __name__ == "__main__":
    sys.exit(main())
