from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import numpy as np
import rasterio

from skyhaler_processing.model_comparison import (
    A_HIGHER,
    B_HIGHER,
    SAME_HIGH,
    SAME_LOW,
    SAME_MEDIUM,
    agreement_codes,
    agreement_stats,
    risk_classes,
)

NODATA = -9999.0
REPO_ROOT = Path(__file__).resolve().parents[2]
COLORS = {
    0: "#ffffff",
    SAME_LOW: "#d1d5db",
    SAME_MEDIUM: "#fbbf24",
    SAME_HIGH: "#b91c1c",
    B_HIGHER: "#2563eb",
    A_HIGHER: "#16a34a",
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Harta de concordanță între două modele ambrosia_score (#28)."
    )
    parser.add_argument("--window", required=True, help="Fereastra, ex. 2023-08-11_2023-08-20.")
    parser.add_argument("--a-dir", type=Path, required=True, help="Directorul modelului A.")
    parser.add_argument("--a-name", default="rules-v1", help="Numele modelului A.")
    parser.add_argument("--b-dir", type=Path, required=True, help="Directorul modelului B.")
    parser.add_argument("--b-name", default="rf-v2", help="Numele modelului B.")
    parser.add_argument(
        "--out-dir", type=Path, default=None, help="Implicit <repo>/data/comparison/<fereastră>."
    )
    parser.add_argument(
        "--low-pct", type=float, default=50.0, help="Percentila pragului scăzut/mediu."
    )
    parser.add_argument(
        "--high-pct", type=float, default=90.0, help="Percentila pragului mediu/ridicat."
    )
    return parser


def read_score(path: Path) -> tuple[np.ndarray, np.ndarray, dict]:
    with rasterio.open(path) as src:
        score = src.read(1).astype("float64")
        nodata = src.nodata if src.nodata is not None else NODATA
        profile = {
            "driver": "GTiff",
            "height": src.height,
            "width": src.width,
            "count": 1,
            "dtype": "uint8",
            "crs": src.crs,
            "transform": src.transform,
            "nodata": 0,
            "compress": "lzw",
        }
    return score, np.isfinite(score) & (score != nodata), profile


def write_png(codes: np.ndarray, path: Path, labels: dict[int, str], title: str) -> None:
    try:
        import matplotlib

        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        from matplotlib.colors import ListedColormap
        from matplotlib.patches import Patch
    except ImportError:
        print("matplotlib lipsește, sar peste PNG (pip install matplotlib)")
        return
    fig, ax = plt.subplots(figsize=(8, 7))
    ax.imshow(
        codes,
        cmap=ListedColormap([COLORS[i] for i in range(6)]),
        vmin=0,
        vmax=5,
        interpolation="nearest",
    )
    ax.set_axis_off()
    ax.set_title(title)
    ax.legend(
        handles=[Patch(color=COLORS[c], label=labels[c]) for c in labels],
        loc="lower left",
        fontsize=8,
    )
    fig.savefig(path, dpi=150, bbox_inches="tight")
    plt.close(fig)


def main() -> None:
    args = build_parser().parse_args()
    a_path = args.a_dir / args.window / "score.tif"
    b_path = args.b_dir / args.window / "score.tif"
    for path in (a_path, b_path):
        if not path.is_file():
            sys.exit(f"Lipsește {path}")
    a_score, a_valid, profile = read_score(a_path)
    b_score, b_valid, b_profile = read_score(b_path)
    if (profile["transform"], profile["crs"], a_score.shape) != (
        b_profile["transform"],
        b_profile["crs"],
        b_score.shape,
    ):
        sys.exit("Cele două hărți nu au aceeași grilă.")

    valid = a_valid & b_valid
    if not valid.any():
        sys.exit("Nicio celulă validă comună celor două hărți.")
    a_classes = risk_classes(a_score, valid, args.low_pct, args.high_pct)
    b_classes = risk_classes(b_score, valid, args.low_pct, args.high_pct)
    codes = agreement_codes(a_classes, b_classes)
    stats = agreement_stats(a_score, b_score, a_classes, b_classes)

    a, b = args.a_name, args.b_name
    labels = {
        SAME_LOW: "ambele: scăzut",
        SAME_MEDIUM: "ambele: mediu",
        SAME_HIGH: "ambele: ridicat",
        B_HIGHER: f"{b} mai sus",
        A_HIGHER: f"{a} mai sus",
    }
    stats["shares"] = {
        labels[c]: round(float((codes == c).sum() / stats["n_cells"]), 3) for c in labels
    }
    stats.update(window=args.window, a=a, b=b, percentiles=[args.low_pct, args.high_pct])

    out_dir = args.out_dir or REPO_ROOT / "data" / "comparison" / args.window
    out_dir.mkdir(parents=True, exist_ok=True)
    with rasterio.open(out_dir / "agreement.tif", "w", **profile) as dst:
        dst.write(codes, 1)
    write_png(codes, out_dir / "agreement.png", labels, f"{a} vs {b}, {args.window}")
    (out_dir / "comparison.json").write_text(
        json.dumps(stats, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    print(f"{a} vs {b}, {args.window}: {stats['n_cells']} celule")
    print(
        f"Spearman {stats['spearman']}   concordanță {stats['agreement']}   "
        f"kappa {stats['kappa']}   suprapunere «ridicat» {stats['high_overlap']}"
    )
    for label, share in stats["shares"].items():
        print(f"  {label}: {share:.1%}")
    print(f"Scris {out_dir}")


if __name__ == "__main__":
    main()
