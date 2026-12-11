"""CLI to load ambrosia score and NO2 rasters into PostGIS."""

from __future__ import annotations

import argparse
from datetime import date
from pathlib import Path

from skyhaler_processing.config import load_config
from skyhaler_processing.loader import (
    PeriodInput,
    discover_periods_from_dir,
    discover_periods_from_manifest,
    run_loader,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Load ambrosia score and NO2 rasters into PostGIS (periods, risk_cells, no2_cells)."
        )
    )
    parser.add_argument(
        "--manifest",
        type=Path,
        help="Path to a YAML/JSON manifest listing periods and raster paths.",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        help="Directory containing <YYYY-MM-DD_YYYY-MM-DD>/{score.tif,no2.tif} subdirectories.",
    )
    parser.add_argument("--score", type=Path, help="Single-period ambrosia score GeoTIFF.")
    parser.add_argument("--no2", type=Path, help="Single-period NO2 GeoTIFF.")
    parser.add_argument("--no2-norm", type=Path, help="Optional normalized NO2 GeoTIFF.")
    parser.add_argument("--start-date", type=str, help="Period start date (YYYY-MM-DD).")
    parser.add_argument("--end-date", type=str, help="Period end date (YYYY-MM-DD).")
    parser.add_argument("--label", type=str, help="Period label (e.g. 2025-07-01_2025-07-10).")
    parser.add_argument(
        "--resolution",
        type=float,
        default=None,
        help=(
            "Target cell size in metres in EPSG:32635 "
            "(default: risk.resolution_m from config.yaml; 0 for native)."
        ),
    )
    parser.add_argument(
        "--model-version",
        type=str,
        default="v2",
        help="Model version stored in model_runs and risk_cells (default: v2).",
    )
    parser.add_argument(
        "--truncate",
        "--reset",
        action="store_true",
        dest="truncate",
        help="Truncate risk_cells, no2_cells, and periods before loading.",
    )
    parser.add_argument(
        "--database-url",
        type=str,
        default=None,
        help="Override DATABASE_URL (defaults to env / .env).",
    )
    parser.add_argument(
        "--allow-other-thresholds",
        action="store_true",
        help=(
            "Load even when --model-version differs from risk.thresholds_model in config.yaml "
            "(risk_level then uses another model's class breaks)."
        ),
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    config = load_config()

    thresholds_model = config.risk.thresholds_model
    if (
        thresholds_model is not None
        and args.model_version != thresholds_model
        and not args.allow_other_thresholds
    ):
        parser.error(
            f"--model-version {args.model_version} does not match risk.thresholds_model "
            f"'{thresholds_model}' in config.yaml: risk_level would use the class breaks of "
            "another model. Set risk.thresholds and risk.thresholds_model for this model "
            "(rules-v1: [0.0669, 0.3872]), or pass --allow-other-thresholds."
        )

    periods: list[PeriodInput]
    if args.manifest is not None:
        periods = discover_periods_from_manifest(args.manifest)
    elif args.data_dir is not None:
        periods = discover_periods_from_dir(args.data_dir, config)
    elif args.score is not None and args.no2 is not None:
        if not args.start_date or not args.end_date:
            parser.error("--start-date and --end-date are required with --score/--no2.")
        label = args.label or f"{args.start_date}_{args.end_date}"
        periods = [
            PeriodInput(
                start_date=date.fromisoformat(args.start_date),
                end_date=date.fromisoformat(args.end_date),
                label=label,
                score_raster=args.score,
                no2_raster=args.no2,
                no2_norm_raster=args.no2_norm,
            )
        ]
    else:
        parser.error("Provide --manifest, --data-dir, or --score and --no2.")

    if not periods:
        print("No periods found to load.")
        return 1

    target_res = args.resolution if args.resolution is not None else config.risk.resolution_m
    results = run_loader(
        periods=periods,
        config=config,
        target_resolution_m=target_res,
        model_version=args.model_version,
        truncate=args.truncate,
        database_url=args.database_url,
    )
    for period, (period_id, n_risk, n_no2) in zip(periods, results):
        print(
            f"Loaded period '{period.label}' (id={period_id}): "
            f"{n_risk} risk_cells, {n_no2} no2_cells."
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
