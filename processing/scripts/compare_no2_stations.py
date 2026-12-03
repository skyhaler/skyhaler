from __future__ import annotations

import argparse
import csv
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any

from skyhaler_processing.config import Config, GeeConfigError, load_config
from skyhaler_processing.gee import explain_error, initialise
from skyhaler_processing.grid import asset_id
from skyhaler_processing.sentinel5p import SEASON, VALUE_BAND, planned_exports
from skyhaler_processing.stations import (
    SEASON_WINDOW,
    Pair,
    StationValue,
    read_station_csv,
    render_scatter_svg,
    render_summary,
    summarise,
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Compară NO2 Sentinel-5P cu stațiile calitateaer.ro."
    )
    parser.add_argument("stations_csv", type=Path, help="CSV: station,lat,lon,window,no2_ugm3")
    parser.add_argument(
        "--check", action="store_true", help="doar validează CSV-ul, fără Earth Engine"
    )
    return parser.parse_args(argv)


def asset_names_by_window(config: Config) -> dict[str, str]:
    names: dict[str, str] = {}
    for start, _end, name in planned_exports(config):
        key = SEASON_WINDOW if f"_{SEASON}_" in name else start.isoformat()
        names[key] = name
    return names


def group_by_window(
    records: list[StationValue], names: dict[str, str]
) -> dict[str, list[StationValue]]:
    unknown = sorted({r.window for r in records if r.window not in names})
    if unknown:
        raise ValueError(
            f"Ferestre necunoscute: {', '.join(unknown)}. "
            f"Valori acceptate: {', '.join(sorted(names))}."
        )
    grouped: dict[str, list[StationValue]] = defaultdict(list)
    for record in records:
        grouped[record.window].append(record)
    return dict(grouped)


def extract_values(info: dict[str, Any]) -> dict[str, float | None]:
    values: dict[str, float | None] = {}
    for feature in info["features"]:
        props = feature["properties"]
        raw = props.get("first", props.get(VALUE_BAND))
        values[props["station"]] = None if raw is None else float(raw)
    return values


def sample(
    ee: Any,
    config: Config,
    project: str,
    grouped: dict[str, list[StationValue]],
    names: dict[str, str],
) -> tuple[list[Pair], list[str]]:
    pairs: list[Pair] = []
    skipped: list[str] = []
    for window, records in grouped.items():
        image = ee.Image(asset_id(project, config.export.asset_folder, names[window]))
        points = ee.FeatureCollection(
            [ee.Feature(ee.Geometry.Point([r.lon, r.lat]), {"station": r.station}) for r in records]
        )
        info = (
            image.select(VALUE_BAND)
            .reduceRegions(collection=points, reducer=ee.Reducer.first())
            .getInfo()
        )
        values = extract_values(info)
        for record in records:
            value = values.get(record.station)
            if value is None:
                skipped.append(f"{record.station} ({window})")
            else:
                pairs.append(Pair(record.station, window, value, record.no2_ugm3))
    return pairs, skipped


def write_results(out_dir: Path, pairs: list[Pair], skipped: list[str], year: int) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    with (out_dir / "pairs.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["station", "window", "no2_s5p_mol_m2", "no2_station_ugm3"])
        writer.writerows([p.station, p.window, f"{p.satellite:.8f}", p.ground] for p in pairs)
    dekad_pairs = [p for p in pairs if p.window != SEASON_WINDOW] or pairs
    overall = summarise(dekad_pairs)
    by_window = {
        window: summarise([p for p in pairs if p.window == window])
        for window in sorted({p.window for p in pairs})
    }
    (out_dir / "summary.txt").write_text(
        render_summary(overall, by_window, year, skipped), encoding="utf-8"
    )
    (out_dir / "scatter.svg").write_text(
        render_scatter_svg(dekad_pairs, overall, year), encoding="utf-8"
    )


def _fail(message: str) -> int:
    print(f"EROARE: {message}", file=sys.stderr)
    return 1


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        config = load_config()
        records = read_station_csv(args.stations_csv)
        names = asset_names_by_window(config)
        grouped = group_by_window(records, names)
    except (OSError, ValueError) as exc:
        return _fail(str(exc))
    stations = {r.station for r in records}
    print(f"{len(records)} valori de la {len(stations)} stații, {len(grouped)} ferestre.")
    if args.check:
        print("CSV valid. Nu s-a folosit Earth Engine (--check).")
        return 0

    try:
        import ee
    except ImportError:
        return _fail(
            "Pachetul earthengine-api nu este instalat. "
            'Rulează în processing/: pip install -e ".[gee]"'
        )
    try:
        gee = config.require_gee()
    except GeeConfigError as exc:
        return _fail(f"Configurație Earth Engine incompletă: {exc}")
    assert gee.project is not None
    try:
        print(f"Autentificare: {initialise(ee, gee)}.")
        pairs, skipped = sample(ee, config, gee.project, grouped, names)
    except Exception as exc:  # noqa: BLE001 - EE and google-auth raise many exception types
        return _fail(explain_error(str(exc), gee.project))
    if not pairs:
        return _fail("Nicio pereche cu valoare satelitară; verifică exporturile și coordonatele.")

    out_dir = config.export.quicklook_dir / "no2_stations"
    write_results(out_dir, pairs, skipped, config.season.year)
    print((out_dir / "summary.txt").read_text(encoding="utf-8"))
    print(f"Rezultate în {out_dir}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
