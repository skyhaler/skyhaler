"""Antrenează clasificatorul Random Forest pentru ambrosia_score (issue #15).

Semnătura sezonieră Sentinel-2 + Sentinel-1 a fiecărui pixel de 10 m -> probabilitatea ca
pixelul să fie teren ruderal (clasa pozitivă din D002). Poligoanele vin din ``training_polygons``
(PostGIS; încărcate cu ``load_training_polygons.py``), cu împărțirea train/test pe blocuri
spațiale deja stabilită acolo.

Scrie:
- ``<out-dir>/<YYYY-MM-DD_YYYY-MM-DD>/score.tif`` pentru fiecare decadă (aranjamentul cerut de
  ``load_results.py``; ``no2.tif`` se adaugă separat, ca la ``compute_ambrosia_score.py``);
- ``<out-dir>/ambrosia_probability.tif`` (probabilitatea sezonieră, fără greutatea decadei);
- ``<out-dir>/ambrosia_rf.joblib`` (modelul antrenat + numele caracteristicilor);
- rândul ``model_runs`` (parametri, hiperparametri, metrici pe setul de test).

Apoi: load_results.py --data-dir <out-dir> --model-version rf-v2
"""

from __future__ import annotations

import argparse
import sys
from contextlib import closing
from dataclasses import replace
from datetime import date
from pathlib import Path

from skyhaler_processing import ambrosia_rf as rf
from skyhaler_processing import ambrosia_rules, sentinel1, sentinel2
from skyhaler_processing.config import load_config
from skyhaler_processing.loader import RISK_FORMULA, get_database_url

DEFAULT_OUT_DIR = Path("../data/ambrosia_rf")


def _csv(value: str) -> tuple[str, ...]:
    return tuple(part.strip() for part in value.split(",") if part.strip())


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--s2-dir", type=Path, required=True, help="Compozite Sentinel-2 (.tif).")
    parser.add_argument("--s1-dir", type=Path, default=None, help="Compozite Sentinel-1 (.tif).")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR)
    parser.add_argument("--model-version", default=rf.MODEL_VERSION)
    parser.add_argument("--s2-features", type=_csv, default=rf.DEFAULT_S2_FEATURES)
    parser.add_argument("--s1-features", type=_csv, default=rf.DEFAULT_S1_FEATURES)
    parser.add_argument("--n-estimators", type=int, default=300)
    parser.add_argument("--min-samples-leaf", type=int, default=5)
    parser.add_argument("--max-pixels-per-polygon", type=int, default=500)
    parser.add_argument("--min-valid-share", type=float, default=0.5)
    parser.add_argument("--seed", type=int, default=14)
    parser.add_argument(
        "--acquired-from",
        type=date.fromisoformat,
        default=None,
        help="Doar poligoanele desenate pe imagini din această dată încolo (ex. 2023-01-01).",
    )
    parser.add_argument(
        "--refit-all",
        action="store_true",
        help="Reantrenează pe train+test pentru raster (metricile rămân cele de test).",
    )
    parser.add_argument(
        "--no-season-weight",
        action="store_true",
        help="score.tif = probabilitatea sezonieră, fără greutatea decadei (implicit ca rules-v1).",
    )
    parser.add_argument("--no-db-save", action="store_true", help="Nu scrie în model_runs.")
    parser.add_argument("--database-url", default=None)
    parser.add_argument("--dry-run", action="store_true", help="Doar verifică fișierele și datele.")
    return parser


def _windows(args: argparse.Namespace, config) -> list[rf.WindowInput]:
    composite = config.season.composite
    windows: list[rf.WindowInput] = []
    for start, end in config.periods():
        s2 = args.s2_dir / f"{sentinel2.composite_name(start, end, composite)}.tif"
        if s2.exists():
            windows.append(rf.WindowInput(start, end, s2))
        else:
            print(f"  {start} – {end}: lipsește {s2.name}, decada este omisă")
    return windows


def _print_counts(polygons: list[rf.TrainingPolygon], data: rf.TrainingData) -> None:
    print("Clasă\tpoligoane train/test\tpixeli train/test")
    for label in sorted({p.label for p in polygons}):
        ids = {i for i, p in enumerate(polygons) if p.label == label}
        in_class = [i in ids for i in data.polygon]
        n_poly = {
            s: sum(p.label == label and p.split == s for p in polygons) for s in ("train", "test")
        }
        n_pix = {
            s: sum(1 for flag, sp in zip(in_class, data.split) if flag and sp == s)
            for s in ("train", "test")
        }
        print(f"{label}\t{n_poly['train']}/{n_poly['test']}\t{n_pix['train']}/{n_pix['test']}")


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = load_config()
    params = rf.RfParams(
        n_estimators=args.n_estimators,
        min_samples_leaf=args.min_samples_leaf,
        max_pixels_per_polygon=args.max_pixels_per_polygon,
        min_valid_share=args.min_valid_share,
        random_state=args.seed,
    )
    spec = rf.FeatureSpec(
        s2_features=tuple(args.s2_features),
        s1_features=tuple(args.s1_features),
        s1_composites=tuple(
            rf.find_s1_composites(args.s1_dir, config.season.year) if args.s1_dir else []
        ),
        s2_order=(*sentinel2.REFLECTANCE_BANDS, *config.sentinel2.indices, "n_obs"),
        s1_order=tuple(sentinel1.output_bands(config.sentinel1.polarisations)),
    )

    windows = _windows(args, config)
    if not windows:
        print("Nu am găsit niciun compozit Sentinel-2; verifică --s2-dir și anul din config.yaml.")
        return 1
    n_s1 = len(spec.s1_composites)
    if n_s1 == 0:
        print("Nu există compozite Sentinel-1; antrenez doar cu Sentinel-2.")
        spec = replace(spec, s1_features=())
    grid = rf.check_same_grid(windows, spec)
    names = rf.feature_names(windows, spec)
    print(
        f"Anul {config.season.year}: {len(windows)} decade Sentinel-2, {n_s1} compozite "
        f"Sentinel-1 ({', '.join(f'{c.start:%m%d}-{c.end:%m%d}' for c in spec.s1_composites)}), "
        f"{len(names)} caracteristici, grilă {grid.width}x{grid.height}."
    )

    import psycopg2

    with closing(psycopg2.connect(get_database_url(args.database_url))) as conn:
        metric_epsg = int(config.crs.metric.split(":")[1])
        polygons = rf.fetch_training_polygons(conn, metric_epsg, args.acquired_from)
        if not polygons:
            print(
                "Tabelul training_polygons este gol; rulează mai întâi load_training_polygons.py."
            )
            return 1
        print(f"{len(polygons)} poligoane de antrenare din PostGIS.")
        data = rf.collect_training_data(windows, spec, polygons, grid, params)
        _print_counts(polygons, data)

        train = data.split == "train"
        if not train.any() or not (data.split == "test").any():
            print("Lipsesc pixeli în setul train sau test; verifică acoperirea poligoanelor.")
            return 1
        if args.dry_run:
            return 0

        model = rf.fit_model(data.X[train], data.y[train], params)
        evaluation = rf.evaluate(model, data, polygons)
        print(f"Test, poligoane: {evaluation.polygon}")
        print(f"Test, pixeli: {evaluation.pixel}")
        for label, stats in evaluation.per_class.items():
            print(f"  {label}: {stats}")
        importances = rf.top_features(model, names)

        if args.refit_all:
            model = rf.fit_model(data.X, data.y, params)
            print("Model reantrenat pe train+test pentru raster.")

        probability = rf.predict_probability(model, windows, spec, grid, params)
        weight_for = (lambda s, e: 1.0) if args.no_season_weight else ambrosia_rules.season_weight
        written = rf.write_score_rasters(
            probability, grid, windows, args.out_dir, weight_for, args.model_version
        )

        import joblib

        args.out_dir.mkdir(parents=True, exist_ok=True)
        joblib.dump(
            {"model": model, "feature_names": names, "params": params.as_dict()},
            args.out_dir / "ambrosia_rf.joblib",
        )

        if not args.no_db_save:
            model_params = {
                "risk_formula": RISK_FORMULA,
                "k": config.risk.k,
                "model": {
                    "type": "RandomForestClassifier",
                    "task": "15",
                    "positive_class": rf.POSITIVE_LABEL,
                    "hyperparameters": params.as_dict(),
                    "features": {
                        "s2": list(spec.s2_features),
                        "s1": list(spec.s1_features),
                        "windows": [w.label for w in windows],
                        "s1_windows": [f"{c.start}_{c.end}" for c in spec.s1_composites],
                        "n_features": len(names),
                    },
                    "split": "training_polygons.split (D002 spatial blocks)",
                    "season_weight": not args.no_season_weight,
                    "refit_all": bool(args.refit_all),
                    "acquired_from": args.acquired_from.isoformat() if args.acquired_from else None,
                    "resolution_m": int(abs(grid.transform.a)),
                    "year": config.season.year,
                },
            }
            model_metrics = {
                "training": {
                    "evaluated_at": date.today().isoformat(),
                    "n_polygons": len(polygons),
                    "n_pixels_train": int(train.sum()),
                    "n_pixels_test": int((~train).sum()),
                    "test_polygon": evaluation.polygon,
                    "test_pixel": evaluation.pixel,
                    "per_class": evaluation.per_class,
                    "top_features": importances,
                }
            }
            rf.save_model_run(conn, args.model_version, config.risk.k, model_params, model_metrics)
            conn.commit()
            print(f"model_runs: versiunea '{args.model_version}' salvată.")

    print(f"Gata. {len(written)} rastere score.tif în {args.out_dir}.")
    print(
        "Pasul următor: copiază no2.tif lângă fiecare score.tif, apoi "
        f"load_results.py --data-dir {args.out_dir} --model-version {args.model_version} "
        "și recalibrează pragurile (suggest_thresholds.py)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
