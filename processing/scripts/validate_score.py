"""Validează ambrosia_score față de punctele de prezență: AUC și indicele Boyce (#58, #28).

Scorul se agregă pe grila de 100 m a loader-ului. Fundalul sunt toate celulele valide din AOI;
prezențele sunt celulele cu cel puțin un punct (mai multe puncte în aceeași celulă contează o
dată). Metricile depind doar de ordinea scorurilor, iar toate ferestrele rules-v1 sunt
același scor înmulțit cu o greutate de sezon, așa că implicit se folosește fereastra cu
greutatea maximă.

Punctele: GeoJSON cu puncte în EPSG:4326, de exemplu ``ragweed_pts`` curățat, exportat
din Earth Engine, sau ``data/validation/validation_points.geojson`` (iNaturalist/GBIF, #12).

Utilizare (din processing/):

    python scripts/validate_score.py --points ../data/validation/ragweed_pts.geojson \
        --exclude confidence=low
    python scripts/validate_score.py --points ../data/validation/validation_points.geojson \
        --min-year 2023 --out ../data/validation/score_validation_inat.json

Cu ``--store-db``, rezultatul se scrie și în ``model_runs.metrics`` pentru ``--model-version``
(implicit rules-v1), de unde îl citește ``GET /api/v1/model/metrics`` pentru panoul
„About the data” (#25). O rulare nouă înlocuiește validarea salvată anterior:

    python scripts/validate_score.py --points ../data/validation/ragweed_pts.geojson \
        --exclude confidence=low --store-db --model-version rules-v1
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import date
from pathlib import Path

from skyhaler_processing.config import load_config
from skyhaler_processing.score_validation import (
    MIN_STABLE_PRESENCE,
    RESERVED_METRICS_KEYS,
    metrics_payload,
    payload_under_key,
    pick_window,
    read_points,
    store_metrics,
    validate,
)
from skyhaler_processing.validation_points import aoi_geometry

DEFAULT_DATA_DIR = Path("../data/ambrosia_score")
DEFAULT_OUT = Path("../data/validation/score_validation.json")
DEFAULT_MODEL_VERSION = "rules-v1"


def parse_exclude(items: list[str]) -> dict[str, set[str]]:
    exclude: dict[str, set[str]] = {}
    for item in items:
        key, sep, value = item.partition("=")
        if not sep or not key or not value:
            raise ValueError(f"--exclude așteaptă proprietate=valoare, nu «{item}»")
        exclude.setdefault(key, set()).add(value.lower())
    return exclude


def metrics_key(value: str) -> str:
    """argparse type: refuse the keys of model_runs.metrics that other steps write."""
    if value in RESERVED_METRICS_KEYS:
        raise argparse.ArgumentTypeError(f"«{value}» este rezervată (o scrie alt pas)")
    return value


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="AUC și indicele Boyce pentru ambrosia_score față de punctele de prezență."
    )
    parser.add_argument("--points", type=Path, required=True, help="GeoJSON cu punctele.")
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help=f"Folderul cu perioadele (implicit {DEFAULT_DATA_DIR}).",
    )
    parser.add_argument(
        "--window",
        default=None,
        help="Perioada de validat, ca <AAAA-LL-ZZ_AAAA-LL-ZZ>; implicit cea cu greutatea maximă.",
    )
    parser.add_argument(
        "--exclude",
        action="append",
        default=[],
        metavar="PROPRIETATE=VALOARE",
        help="Scoate punctele cu această valoare (se poate repeta), ex. confidence=low.",
    )
    parser.add_argument(
        "--min-year", type=int, default=None, help="Păstrează doar punctele din acest an încolo."
    )
    parser.add_argument(
        "--resolution",
        type=float,
        default=None,
        help="Mărimea celulei în metri (implicit risk.resolution_m din config.yaml).",
    )
    parser.add_argument(
        "--no-aoi", action="store_true", help="Nu limita fundalul la poligonul AOI."
    )
    parser.add_argument(
        "--out", type=Path, default=DEFAULT_OUT, help=f"Fișierul JSON (implicit {DEFAULT_OUT})."
    )
    parser.add_argument(
        "--store-db",
        action="store_true",
        help="Scrie rezultatul și în model_runs.metrics (pentru GET /model/metrics).",
    )
    parser.add_argument(
        "--model-version",
        default=DEFAULT_MODEL_VERSION,
        help=f"Versiunea din model_runs pentru --store-db (implicit {DEFAULT_MODEL_VERSION}).",
    )
    parser.add_argument(
        "--database-url",
        default=None,
        help="URL PostgreSQL pentru --store-db (implicit DATABASE_URL din mediu sau din .env).",
    )
    parser.add_argument(
        "--points-source",
        default=None,
        help="Numele sursei punctelor afișat în panou (implicit numele fișierului, fără extensie).",
    )
    parser.add_argument(
        "--metrics-key",
        type=metrics_key,
        default="validation",
        help=(
            "Cheia din model_runs.metrics pentru --store-db. Implicit «validation» (validarea "
            "din panou, cu limitations); alt nume (ex. inaturalist_check) salvează o verificare "
            "suplimentară fără să înlocuiască validarea."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = load_config()
    try:
        exclude = parse_exclude(args.exclude)
        if args.window:
            score_path = args.data_dir / args.window / "score.tif"
            if not score_path.exists():
                raise FileNotFoundError(f"Nu există {score_path}")
        else:
            score_path = pick_window(args.data_dir)
    except (FileNotFoundError, ValueError) as error:
        print(f"Eroare: {error}")
        return 1

    resolution = args.resolution or config.risk.resolution_m or 100.0
    points = read_points(args.points, exclude=exclude, min_year=args.min_year)
    geometry = None if args.no_aoi else aoi_geometry(config.aoi_geojson())
    result = validate(score_path, points, geometry, config.crs.metric, resolution)
    result["points_file"] = str(args.points)
    result["exclude"] = {key: sorted(values) for key, values in exclude.items()}
    result["min_year"] = args.min_year

    print(f"Fereastra {result['window']}, celule de {resolution:g} m.")
    print(
        f"Puncte: {result['points_read']} citite, {result['points_filtered_out']} scoase de "
        f"filtre, {result['points_outside_or_no_data']} în afara AOI sau fără scor; "
        f"{result['presence_cells']} celule cu prezență, {result['background_cells']} de fundal."
    )
    print(f"AUC {result['auc']:.3f}   Boyce {result['boyce']:.3f}")
    print(
        f"Scor mediu: {result['presence_mean_score']:.3f} la prezențe, "
        f"{result['background_mean_score']:.3f} pe fundal."
    )
    if result["presence_cells"] < MIN_STABLE_PRESENCE:
        print(f"Atenție: sub {MIN_STABLE_PRESENCE} de celule cu prezență, cifrele sunt instabile.")

    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Scris {args.out}")

    if args.store_db:
        payload = metrics_payload(
            result,
            points_source=args.points_source or args.points.stem,
            evaluated_at=date.today(),
            point_years=points.years,
        )
        payload = payload_under_key(payload, args.metrics_key)
        try:
            store_metrics(args.database_url, args.model_version, payload)
        except Exception as error:  # LookupError or a psycopg2 error
            print(f"Eroare la scrierea în baza de date: {error}")
            return 1
        print(f"Scris în model_runs.metrics pentru versiunea {args.model_version}.")
        for note in payload.get("limitations", []):
            print(f"Notă salvată: {note}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
