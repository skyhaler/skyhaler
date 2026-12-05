"""Calculează ambrosia_score pe bază de reguli (issue #17) pentru tot sezonul.

Regulile: teren virgin/abandonat, NDVI mare la sfârșitul sezonului și niciun semnal de cosire
în Sentinel-1. Citește compozitele Sentinel-2 (și, opțional, Sentinel-1) exportate ca GeoTIFF
și scrie ``<out-dir>/<YYYY-MM-DD_YYYY-MM-DD>/score.tif`` pentru fiecare decadă, adică
aranjamentul pe care îl așteaptă ``scripts/load_results.py --data-dir`` (are nevoie și de
``no2.tif`` în fiecare folder, de adăugat separat); rezultatul poate
înlocui ieșirea modelului (``--model-version rules-v1``). Pragurile sunt valori de pornire (vezi
``skyhaler_processing/ambrosia_rules.py``), de verificat cu poligoanele din #14.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from skyhaler_processing import ambrosia_rules, sentinel1, sentinel2
from skyhaler_processing.config import load_config

DEFAULT_OUT_DIR = Path("../data/ambrosia_score")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Calculează ambrosia_score (0..1) din compozitele Sentinel-2 și Sentinel-1, "
            "cu reguli; scrie score.tif pentru fiecare decadă a sezonului."
        )
    )
    parser.add_argument(
        "--s2-dir",
        type=Path,
        required=True,
        help="Folder cu compozitele Sentinel-2 (s2_<an>_<tip>_<llzz>_<llzz>.tif).",
    )
    parser.add_argument(
        "--s1-dir",
        type=Path,
        default=None,
        help="Folder cu compozitele Sentinel-1 (s1_<an>_<tip>_<llzz>_<llzz>.tif); opțional.",
    )
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help=f"Unde se scriu rezultatele (implicit {DEFAULT_OUT_DIR}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Doar listează fișierele găsite și lipsă; nu scrie nimic.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = load_config()
    composite = config.season.composite
    windows = config.periods()

    s2_files = []
    for start, end in windows:
        path = args.s2_dir / f"{sentinel2.composite_name(start, end, composite)}.tif"
        if path.exists():
            s2_files.append((start, end, path))
        else:
            print(f"  {start} – {end}: lipsește {path.name}")
    s1_files = (
        ambrosia_rules.list_s1_composites(args.s1_dir, config.season.year)
        if args.s1_dir is not None
        else []
    )

    late = sum(ambrosia_rules.is_late_season(start) for start, _, _ in s2_files)
    print(
        f"Anul {config.season.year}: {len(s2_files)} din {len(windows)} compozite Sentinel-2 "
        f"({late} la sfârșitul sezonului), {len(s1_files)} compozite Sentinel-1."
    )
    if not s2_files:
        print("Nu am găsit niciun compozit Sentinel-2; verifică --s2-dir și anul din config.yaml.")
        return 1
    if not s1_files:
        print("Atenție: fără Sentinel-1 regulile pentru VH și cosire sunt omise.")
    elif len(s1_files) < 2:
        print("Atenție: un singur compozit Sentinel-1, semnalul de cosire nu se poate calcula.")
    if not late:
        print("Atenție: nicio fereastră de la sfârșitul sezonului; folosesc tot sezonul.")

    for start, end, _ in s2_files:
        weight = ambrosia_rules.season_weight(start, end)
        print(f"  {start} – {end}: greutate de sezon {weight:.2f}")
    if args.dry_run:
        return 0

    s2_order = [*sentinel2.REFLECTANCE_BANDS, *config.sentinel2.indices, "n_obs"]
    s1_order = sentinel1.output_bands(config.sentinel1.polarisations)
    stats = ambrosia_rules.compute_season(
        s2_files, s1_files, args.out_dir, s2_order=s2_order, s1_order=s1_order
    )
    print(
        f"Celule valide {stats['valid_share']:.1%}, scor mediu {stats['mean']:.3f}, "
        f"p90 {stats['p90']:.3f}, scor > 0 în {stats['positive_share']:.1%} din celule."
    )
    for label, weight, path in stats["windows"]:
        print(f"  {label}: greutate {weight:.2f} -> {path}")
    print(
        f"Gata ({ambrosia_rules.RULES_VERSION}). Pentru încărcare, copiază exportul S5P "
        f"ca no2.tif lângă fiecare score.tif din {args.out_dir} (loader-ul cere ambele "
        f"fișiere în fiecare folder de perioadă), apoi rulează: load_results.py "
        f"--data-dir {args.out_dir} --model-version {ambrosia_rules.RULES_VERSION}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
