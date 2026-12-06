"""Pune no2.tif și no2_normalized.tif lângă fiecare score.tif, din exporturile Sentinel-5P (#58).

Exporturile S5P au trei benzi (NO2, NO2_norm, n_obs). Loader-ul are nevoie, în fiecare folder
de perioadă, de ``no2.tif`` (NO2, mol/m²) și de ``no2_normalized.tif`` (NO2_norm, normalizat cu
percentilele sezonului, ca toate decadele să aibă aceeași scară). Pixelii fără orbită validă
într-o decadă, sau decadele fără export, se completează din stratul pe tot sezonul.

Utilizare (din processing/):

    python scripts/stage_no2.py --s5p-dir <folder cu s5p_<an>_*.tif> --dry-run
    python scripts/stage_no2.py --s5p-dir <folder cu s5p_<an>_*.tif>
    python scripts/load_results.py --data-dir ../data/ambrosia_score --model-version rules-v1
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from skyhaler_processing.config import load_config
from skyhaler_processing.no2_staging import stage_all

DEFAULT_DATA_DIR = Path("../data/ambrosia_score")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "Scrie no2.tif și no2_normalized.tif în fiecare folder de perioadă care are "
            "score.tif, din exporturile Sentinel-5P."
        )
    )
    parser.add_argument(
        "--s5p-dir",
        type=Path,
        required=True,
        help="Folder cu exporturile S5P (s5p_<an>_dekad_<llzz>_<llzz>.tif și "
        "s5p_<an>_season_<llzz>_<llzz>.tif).",
    )
    parser.add_argument(
        "--data-dir",
        type=Path,
        default=DEFAULT_DATA_DIR,
        help=f"Folderul cu perioadele, scris de compute_ambrosia_score.py (implicit "
        f"{DEFAULT_DATA_DIR}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Doar arată ce s-ar folosi pentru fiecare perioadă; nu scrie nimic.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = load_config()
    try:
        results = stage_all(config, args.s5p_dir, args.data_dir, dry_run=args.dry_run)
    except (FileNotFoundError, ValueError) as error:
        print(f"Eroare: {error}")
        return 1

    staged = [r for r in results if r.source]
    print(f"Anul {config.season.year}: {len(staged)} din {len(results)} perioade cu score.tif.")
    for r in results:
        if not r.source:
            print(f"  {r.label}: sărit ({r.note})")
        elif r.note == "dry-run":
            print(f"  {r.label}: s-ar folosi {r.source}")
        else:
            print(
                f"  {r.label}: {r.source}, {r.valid_pixels} pixeli valizi, "
                f"{r.filled_pixels} luați din sezon"
            )
    if not staged:
        print("Nicio perioadă cu score.tif; rulează întâi compute_ambrosia_score.py.")
        return 1
    if not args.dry_run:
        print(
            "Gata. Urmează: python scripts/load_results.py "
            f"--data-dir {args.data_dir} --model-version rules-v1"
        )
    return 0


if __name__ == "__main__":
    sys.exit(main())
