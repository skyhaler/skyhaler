"""Independent validation points for Ambrosia artemisiifolia in Bucharest (task #12).

Downloads (or reads cached) iNaturalist observations and GBIF occurrences from allow-listed
survey datasets, filters every source with the same rules (confirmed quality, common
coordinate-precision rule, no obscured coordinates, inside the AOI polygon from config.yaml,
one point per 100 m cell), prints the counts per step, a clustering summary and the distance
between sources, and writes under data/validation/:

- validation_points.geojson         all kept points, with a ``source`` property
- harta_validation_points.html      interactive map: switch each source on/off

With --load the points replace the rows of the same sources in ``validation_points``.

Usage (from processing/):

    python scripts/fetch_validation_points.py                       # download both sources
    python scripts/fetch_validation_points.py --source inat         # only iNaturalist
    python scripts/fetch_validation_points.py --inat-input ../data/validation/inat_raw_<d>.json \
        --gbif-input ../data/validation/gbif_raw_<d>.json             # reuse cached downloads
    python scripts/fetch_validation_points.py --strict-accuracy     # robustness check
    python scripts/fetch_validation_points.py --min-year 2023
    python scripts/fetch_validation_points.py --load                # needs PostGIS

Output is in Romanian (project rule). Keep downloads in data/ (git-ignored).
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path
from typing import Any

from skyhaler_processing.config import load_config
from skyhaler_processing.validation_points import (
    GBIF_DATASETS,
    GBIF_MATCH_API,
    GBIF_OCCURRENCE_API,
    GBIF_SPECIES_NAME,
    INAT_API,
    INAT_SOURCE,
    INAT_TAXON_ID,
    FilterResult,
    aoi_bbox,
    aoi_geometry,
    distance_to_other,
    filter_points,
    from_gbif,
    from_inat,
    gbif_source,
    summary,
    to_geojson,
)

PROCESSING_DIR = Path(__file__).resolve().parents[1]
DEFAULT_OUT_DIR = PROCESSING_DIR.parent / "data" / "validation"
USER_AGENT = {"User-Agent": "skyhaler-processing (ROSPIN 2026)"}

CREDITS = {
    INAT_SOURCE: "observații iNaturalist (licențe per observație, majoritar CC BY-NC)",
    **{gbif_source(key): f"GBIF – {d.citation} (CC BY 4.0)" for key, d in GBIF_DATASETS.items()},
}
LABELS = {
    INAT_SOURCE: "iNaturalist (Research grade)",
    **{gbif_source(key): f"GBIF {d.name} – {d.description}" for key, d in GBIF_DATASETS.items()},
}
COLOURS = {INAT_SOURCE: "#d85a30", **{gbif_source(k): "#1d9e75" for k in GBIF_DATASETS}}


# ---------------------------------------------------------------------------- download


def _get_json(url: str) -> Any:
    request = urllib.request.Request(url, headers=USER_AGENT)
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


def download_inat(box: tuple[float, float, float, float]) -> list[dict[str, Any]]:
    minx, miny, maxx, maxy = box
    params = {
        "taxon_id": INAT_TAXON_ID,
        "swlat": miny,
        "swlng": minx,
        "nelat": maxy,
        "nelng": maxx,
        "per_page": 200,
        "order_by": "id",
        "order": "asc",
    }
    results: list[dict[str, Any]] = []
    page = 1
    while True:
        payload = _get_json(f"{INAT_API}?{urllib.parse.urlencode({**params, 'page': page})}")
        results.extend(payload["results"])
        if not payload["results"] or len(results) >= payload["total_results"]:
            return results
        page += 1
        time.sleep(1.1)  # iNaturalist asks for about one request per second


def gbif_taxon_key() -> int:
    match = _get_json(f"{GBIF_MATCH_API}?{urllib.parse.urlencode({'name': GBIF_SPECIES_NAME})}")
    if match.get("matchType") != "EXACT" or "usageKey" not in match:
        raise RuntimeError(f"GBIF nu a găsit exact specia {GBIF_SPECIES_NAME!r}: {match}")
    return int(match.get("acceptedUsageKey") or match["usageKey"])


def download_gbif(box: tuple[float, float, float, float]) -> list[dict[str, Any]]:
    minx, miny, maxx, maxy = box
    wkt = f"POLYGON(({minx} {miny},{maxx} {miny},{maxx} {maxy},{minx} {maxy},{minx} {miny}))"
    taxon = gbif_taxon_key()
    results: list[dict[str, Any]] = []
    for dataset_key in GBIF_DATASETS:
        offset = 0
        while True:
            params = {
                "taxonKey": taxon,
                "datasetKey": dataset_key,
                "geometry": wkt,
                "hasCoordinate": "true",
                "limit": 300,
                "offset": offset,
            }
            payload = _get_json(f"{GBIF_OCCURRENCE_API}?{urllib.parse.urlencode(params)}")
            results.extend(payload["results"])
            if payload.get("endOfRecords", True):
                break
            offset += 300
    return results


def _load_or_download(
    path: Path | None, name: str, out_dir: Path, fetch: Any
) -> list[dict[str, Any]]:
    if path:
        raw = json.loads(path.read_text(encoding="utf-8"))
        print(f"[{name}] citit {len(raw)} înregistrări din {path}")
        return raw
    raw = fetch()
    raw_path = out_dir / f"{name}_raw_{date.today().isoformat()}.json"
    raw_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
    print(f"[{name}] descărcat {len(raw)} înregistrări → {raw_path}")
    return raw


# ---------------------------------------------------------------------------- outputs


def html_map(results: list[FilterResult], aoi: dict[str, Any]) -> str:
    """Self-contained Leaflet map; each source is a layer that can be switched on/off."""
    layers = [
        {
            "label": f"{LABELS.get(r.source, r.source)} ({len(r.points)})",
            "colour": COLOURS.get(r.source, "#534ab7"),
            "data": to_geojson(r.points),
        }
        for r in results
    ]
    credits = "; ".join(CREDITS.get(r.source, r.source) for r in results)
    return (
        _HTML_TEMPLATE.replace("__AOI__", json.dumps(aoi_geometry(aoi)))
        .replace("__LAYERS__", json.dumps(layers, ensure_ascii=False))
        .replace("__CREDITS__", credits)
    )


_HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="ro"><head><meta charset="utf-8">
<title>Puncte de validare – ambrozie, București</title>
<meta name="viewport" content="width=device-width, initial-scale=1">
<link rel="stylesheet" href="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.css">
<script src="https://cdnjs.cloudflare.com/ajax/libs/leaflet/1.9.4/leaflet.min.js"></script>
<style>html,body,#map{height:100%;margin:0;font-family:system-ui,sans-serif}
.credit{position:absolute;bottom:0;left:0;z-index:1000;background:#fffd;font-size:11px;
padding:4px 8px;max-width:70%}</style></head><body><div id="map"></div>
<div class="credit">Date: __CREDITS__; contur municipiu © OpenStreetMap contributors (ODbL).</div>
<script>
const map = L.map('map');
L.tileLayer('https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',
  {maxZoom: 19, attribution: '© OpenStreetMap contributors'}).addTo(map);
const aoi = L.geoJSON(__AOI__, {style: {color: '#444441', weight: 2, fill: false}}).addTo(map);
map.fitBounds(aoi.getBounds());
const overlays = {};
for (const layer of __LAYERS__) {
  overlays[`<span style="color:${layer.colour}">●</span> ${layer.label}`] = L.geoJSON(layer.data, {
    pointToLayer: (f, ll) => L.circleMarker(ll, {radius: 6, color: '#fff', weight: 1,
      fillColor: layer.colour, fillOpacity: 0.9}),
    onEachFeature: (f, l) => { const p = f.properties; l.bindPopup(
      `<b>${p.source}</b><br>ID: ${p.external_id}<br>An: ${p.year ?? '?'}` +
      `<br>Precizie: ${p.coord_uncertainty_m ?? 'nedeclarată'} m` +
      `<br>Observator: ${p.user ?? '?'}<br><a href="${p.url}" target="_blank">sursa</a>`); }
  }).addTo(map);
}
L.control.layers(null, overlays, {collapsed: false}).addTo(map);
</script></body></html>
"""


def load_to_db(results: list[FilterResult], database_url: str | None) -> int:
    from contextlib import closing

    import psycopg2

    from skyhaler_processing.loader import get_database_url

    rows = [
        (
            json.dumps(feature["geometry"]),
            feature["properties"]["source"],
            feature["properties"]["external_id"],
            feature["properties"]["observed_on"],
            feature["properties"]["coord_uncertainty_m"],
        )
        for result in results
        for feature in to_geojson(result.points)["features"]
    ]
    sources = [result.source for result in results]
    with closing(psycopg2.connect(get_database_url(database_url))) as conn:
        with conn, conn.cursor() as cur:
            cur.execute("DELETE FROM validation_points WHERE source = ANY(%s)", (sources,))
            cur.executemany(
                "INSERT INTO validation_points "
                "(geom, source, external_id, observed_on, coord_uncertainty_m) "
                "VALUES (ST_SetSRID(ST_GeomFromGeoJSON(%s), 4326), %s, %s, %s, %s)",
                rows,
            )
    return len(rows)


# ---------------------------------------------------------------------------- report


def print_result(result: FilterResult, max_uncertainty: float, strict: bool) -> None:
    print(f"\n=== {LABELS.get(result.source, result.source)} ===")
    print("Filtrare (rămase / eliminate):")
    for step in result.steps:
        print(f"  {step.label:<48} {step.kept:>4}  (-{step.removed})")
    if result.kept_without_accuracy:
        print(
            f"  Notă: {result.kept_without_accuracy} puncte fără precizie declarată au fost "
            "păstrate (inventar de teren cu GPS); verifică robustețea cu --strict-accuracy."
        )
    if result.dropped_without_accuracy:
        reason = "--strict-accuracy" if strict else "nu provin dintr-un inventar cu GPS"
        print(
            f"  Notă: {result.dropped_without_accuracy} puncte fără precizie declarată au fost "
            f"eliminate ({reason}); --allow-missing-accuracy le păstrează."
        )
    stats = summary(result.points)
    print(f"  Puncte finale: {stats['n']} (din 2023 încoace: {stats['recent']})")
    print(f"  Pe ani: {stats['years']}")
    if stats["n"]:
        print(
            f"  Observatori distincți: {stats['users']}; cel mai activ ({stats['top_user']}) "
            f"are {stats['top_user_share']:.0%} din puncte"
        )
    if stats["nn_median_m"] is not None:
        print(
            f"  Distanța mediană până la cel mai apropiat alt punct: {stats['nn_median_m']:.0f} m;"
            f" {stats['nn_within_200m']} puncte au un vecin la < 200 m"
        )


def print_independence(results: list[FilterResult]) -> None:
    if len(results) < 2:
        return
    print("\n=== Independența între surse ===")
    for result in results:
        others = [p for r in results if r is not result for p in r.points]
        distances = distance_to_other(result.points, others)
        print(
            f"  {result.source}: {sum(d < 100 for d in distances)} puncte la < 100 m și "
            f"{sum(d < 500 for d in distances)} la < 500 m de cealaltă sursă"
        )


# ---------------------------------------------------------------------------- main


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Puncte de validare pentru ambrozie (#12)")
    parser.add_argument("--source", choices=["all", "inat", "gbif"], default="all")
    parser.add_argument("--inat-input", type=Path, help="JSON iNaturalist descărcat anterior")
    parser.add_argument("--gbif-input", type=Path, help="JSON GBIF descărcat anterior")
    parser.add_argument("--out-dir", type=Path, default=DEFAULT_OUT_DIR, help="folder de ieșire")
    parser.add_argument("--max-uncertainty", type=float, default=50.0, help="metri (implicit 50)")
    precision = parser.add_mutually_exclusive_group()
    precision.add_argument(
        "--allow-missing-accuracy",
        action="store_true",
        help="păstrează orice punct fără precizie declarată, din orice sursă",
    )
    precision.add_argument(
        "--strict-accuracy",
        action="store_true",
        help="elimină orice punct fără precizie declarată, inclusiv din inventare GPS",
    )
    parser.add_argument("--min-year", type=int, default=None, help="păstrează doar anii ≥ acesta")
    parser.add_argument("--cell", type=float, default=100.0, help="celula de deduplicare (m)")
    parser.add_argument("--load", action="store_true", help="încarcă în tabelul validation_points")
    parser.add_argument("--database-url", default=None, help="suprascrie DATABASE_URL")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    config = load_config()
    aoi = config.aoi_geojson()
    box = aoi_bbox(aoi)
    args.out_dir.mkdir(parents=True, exist_ok=True)

    grouped: dict[str, list] = {}
    if args.source in ("all", "inat"):
        raw = _load_or_download(args.inat_input, "inat", args.out_dir, lambda: download_inat(box))
        grouped[INAT_SOURCE] = [from_inat(r) for r in raw]
    if args.source in ("all", "gbif"):
        raw = _load_or_download(args.gbif_input, "gbif", args.out_dir, lambda: download_gbif(box))
        for point in (from_gbif(r) for r in raw):
            grouped.setdefault(point.source, []).append(point)

    results = [
        filter_points(
            points,
            aoi,
            config.crs.metric,
            max_uncertainty_m=args.max_uncertainty,
            allow_missing_accuracy=args.allow_missing_accuracy,
            strict_accuracy=args.strict_accuracy,
            min_year=args.min_year,
            cell_m=args.cell,
            source=source,
        )
        for source, points in grouped.items()
    ]
    for result in results:
        print_result(result, args.max_uncertainty, args.strict_accuracy)
    print_independence(results)

    all_points = [p for r in results for p in r.points]
    geojson_path = args.out_dir / "validation_points.geojson"
    geojson_path.write_text(
        json.dumps(to_geojson(all_points), ensure_ascii=False, indent=1), encoding="utf-8"
    )
    map_path = args.out_dir / "harta_validation_points.html"
    map_path.write_text(html_map(results, aoi), encoding="utf-8")
    print(f"\nTotal: {len(all_points)} puncte → {geojson_path}")
    print(f"Hartă interactivă (straturi pe surse) → {map_path}")

    if args.load:
        try:
            loaded = load_to_db(results, args.database_url)
        except Exception as error:  # noqa: BLE001 - report any DB problem in Romanian
            print(f"EROARE la încărcarea în baza de date: {error}", file=sys.stderr)
            return 1
        print(f"Încărcat {loaded} puncte în validation_points.")

    print("Surse: " + "; ".join(CREDITS.get(r.source, r.source) for r in results) + ".")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
