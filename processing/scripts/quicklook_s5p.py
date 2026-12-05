from __future__ import annotations

import argparse
import html
import sys
import urllib.request
from pathlib import Path
from typing import Any

from skyhaler_processing.config import GeeConfigError, load_config
from skyhaler_processing.gee import aoi_geometry, explain_error, initialise
from skyhaler_processing.grid import OBSERVATION_BAND
from skyhaler_processing.sentinel5p import (
    NATIVE_SCALE_M,
    NORMALISED_BAND,
    VALUE_BAND,
    build_composite,
    margin_m,
    planned_exports,
)

THUMB_PIXELS = 700  # longest side of the preview images
NORM_PALETTE = ["#2c7bb6", "#abd9e9", "#ffffbf", "#fdae61", "#d7191c"]
OBS_DISPLAY_MAX = 10  # n_obs value shown as the greenest colour
OBS_PALETTE = ["#d73027", "#fee08b", "#1a9850"]
UMOL = 1e6  # mol/m2 -> umol/m2, easier to read
SOURCE_CREDIT = (
    "Sursa datelor: Copernicus Sentinel-5P (ESA/KNMI), prin Google Earth Engine. "
    "Conține date Copernicus Sentinel modificate ({year})."
)


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Verificare vizuală a stratului NO2 Sentinel-5P.")
    parser.add_argument("--period", metavar="YYYY-MM-DD", help="doar ferestrele care încep la dată")
    return parser.parse_args(argv)


def render_html(rows: list[dict[str, Any]], year: int, bounds: tuple[float, float] | None) -> str:
    body = []
    for row in rows:
        previews = "".join(
            f'<td><img src="{html.escape(row["files"][kind])}" alt="{html.escape(kind)}"></td>'
            if kind in row["files"]
            else "<td>–</td>"
            for kind in ("norm", "nobs")
        )
        body.append(
            f"<tr><td><b>{html.escape(row['start'])} – {html.escape(row['end'])}</b><br>"
            f"{html.escape(row['name'])}<br>Orbite în fereastră: {row['n_scenes']}<br>"
            f"NO₂ mediu: {row['no2_mean'] * UMOL:.1f} µmol/m²<br>"
            f"Fără observații: {row['gap_fraction'] * 100:.1f}%<br>"
            f"Observații (medie): {row['mean_obs']:.1f}</td>{previews}</tr>"
        )
    scale = ""
    if bounds is not None:
        scale = (
            f"<p>Scala 0–1: percentila inferioară = {bounds[0] * UMOL:.1f} µmol/m², "
            f"percentila superioară = {bounds[1] * UMOL:.1f} µmol/m² (media sezonieră, "
            "aceleași valori pentru toate ferestrele).</p>"
        )
    credit = html.escape(SOURCE_CREDIT.format(year=year))
    return f"""<!doctype html>
<html lang="ro">
<head>
<meta charset="utf-8">
<title>NO₂ Sentinel-5P: verificare vizuală</title>
<style>
body {{ font-family: sans-serif; margin: 1.5rem; }}
table {{ border-collapse: collapse; }}
th, td {{ border: 1px solid #ccc; padding: 6px; vertical-align: top; }}
img {{ width: 340px; background: #e8e8e8; }}
</style>
</head>
<body>
<h1>NO₂ troposferic Sentinel-5P {year}: verificare vizuală</h1>
<p>Rezoluția reală este ~1 km (blocuri mari pe hartă). Albastru = NO₂ scăzut, roșu = ridicat,
după percentilele sezoniere. Ferestrele cu puține observații sunt mai zgomotoase.</p>
{scale}
<table>
<tr><th>Perioada</th><th>NO₂ normalizat (0–1)</th><th>Observații (roșu = niciuna)</th></tr>
{"".join(body)}
</table>
<p><small>{credit}</small></p>
</body>
</html>
"""


def _download(url: str, path: Path) -> None:
    with urllib.request.urlopen(url, timeout=180) as response:  # noqa: S310 - EE thumbnail URL
        path.write_bytes(response.read())


def _fail(message: str) -> int:
    print(f"EROARE: {message}", file=sys.stderr)
    return 1


def window_stats(ee: Any, composite: Any, aoi: Any) -> dict[str, float]:
    n_obs = composite.select(OBSERVATION_BAND)
    stats = (
        composite.select(VALUE_BAND)
        .addBands(n_obs.eq(0).rename("gap_fraction"))
        .addBands(n_obs.rename("mean_obs"))
        .reduceRegion(ee.Reducer.mean(), aoi, NATIVE_SCALE_M, maxPixels=1e9)
        .getInfo()
    )
    return {
        "no2_mean": float(stats.get(VALUE_BAND) or 0.0),
        "gap_fraction": float(stats.get("gap_fraction") or 0.0),
        "mean_obs": float(stats.get("mean_obs") or 0.0),
    }


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    try:
        import ee
    except ImportError:
        return _fail(
            "Pachetul earthengine-api nu este instalat. "
            'Rulează în processing/: pip install -e ".[gee]"'
        )
    try:
        config = load_config()
        gee = config.require_gee()
        plan = planned_exports(config)
    except (GeeConfigError, ValueError) as exc:
        return _fail(f"Configurație incompletă sau nevalidă: {exc}")
    assert gee.project is not None
    if args.period:
        plan = [item for item in plan if item[0].isoformat() == args.period]
        if not plan:
            return _fail(f"Nicio fereastră nu începe la {args.period}.")

    out_dir = config.export.quicklook_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    bounds: tuple[float, float] | None = None
    try:
        print(f"Autentificare: {initialise(ee, gee)}.")
        study_area = aoi_geometry(ee, config)
        region = study_area.buffer(margin_m(config)) if margin_m(config) > 0 else study_area
        thumb = {"region": region, "dimensions": THUMB_PIXELS, "format": "png", "crs": "EPSG:4326"}
        for start, end, name in plan:
            composite = build_composite(ee, config, region, start, end)
            stats = window_stats(ee, composite, study_area)
            previews = {
                "norm": composite.select(NORMALISED_BAND).visualize(
                    min=0, max=1, palette=NORM_PALETTE
                ),
                "nobs": composite.select(OBSERVATION_BAND).visualize(
                    min=0, max=OBS_DISPLAY_MAX, palette=OBS_PALETTE
                ),
            }
            files: dict[str, str] = {}
            for kind, image in previews.items():
                files[kind] = f"{name}_{kind}.png"
                _download(image.getThumbURL(thumb), out_dir / files[kind])
            n_scenes = int(composite.get("n_scenes").getInfo())
            if bounds is None:
                bounds = (
                    float(composite.get("no2_p_low").getInfo()),
                    float(composite.get("no2_p_high").getInfo()),
                )
            rows.append(
                {
                    "name": name,
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "n_scenes": n_scenes,
                    "files": files,
                    **stats,
                }
            )
            print(
                f"{name}: {n_scenes} orbite, NO2 mediu {stats['no2_mean'] * UMOL:.1f} µmol/m², "
                f"fără observații {stats['gap_fraction'] * 100:.1f}%"
            )
    except Exception as exc:  # noqa: BLE001 - EE and google-auth raise many exception types
        return _fail(explain_error(str(exc), gee.project))

    index = out_dir / "index_s5p.html"
    index.write_text(render_html(rows, config.season.year, bounds), encoding="utf-8")
    print(f"Gata. Deschide în browser: {index}")
    print(SOURCE_CREDIT.format(year=config.season.year))
    return 0


if __name__ == "__main__":
    sys.exit(main())
