"""Independent validation points for Ambrosia artemisiifolia (task #12).

Two sources, filtered with the same rules:

- **iNaturalist** observations (taxon 53587), community-confirmed ("Research grade").
- **GBIF** occurrences (taxon 8002952) from an allow-list of datasets. Only systematic field
  surveys are allowed; iNaturalist's own GBIF copy (duplicates), Pl@ntNet automatic
  identifications and pre-2015 records are left out on purpose (see ``GBIF_DATASETS``).

Pure logic, no network or database: normalise records, filter them step by step, summarise
spatial clustering and the distance between sources. ``scripts/fetch_validation_points.py``
does the download, writes GeoJSON + an HTML map and optionally loads ``validation_points``.

Coordinate precision rule (identical for every source): a point is kept when its declared
uncertainty is <= ``max_uncertainty_m``. A point *without* a declared uncertainty is kept only
when it comes from a dataset marked ``gps_survey`` (systematic field inventory recorded with
GPS by botanists) or when ``allow_missing_accuracy`` is set. ``strict_accuracy`` drops every
point without a declared uncertainty, survey or not, as a robustness check.
"""

from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass, replace
from datetime import date
from typing import Any

from skyhaler_processing.grid import utm_forward, utm_zone

INAT_TAXON_ID = 53587  # Ambrosia artemisiifolia on iNaturalist
INAT_API = "https://api.inaturalist.org/v1/observations"
INAT_SOURCE = "inaturalist"

GBIF_SPECIES_NAME = "Ambrosia artemisiifolia L."  # resolved with /species/match (key 8002952)
GBIF_MATCH_API = "https://api.gbif.org/v1/species/match"
GBIF_OCCURRENCE_API = "https://api.gbif.org/v1/occurrence/search"

ACCEPTED_QUALITY = {"research", "survey"}  # iNaturalist Research grade / allow-listed survey


@dataclass(frozen=True)
class GbifDataset:
    name: str  # short name, used in the source label "gbif:<name>"
    description: str  # Romanian, printed in the report and the map
    citation: str
    gps_survey: bool  # systematic field inventory with GPS -> missing uncertainty tolerated


GBIF_DATASETS: dict[str, GbifDataset] = {
    "ccfe7801-5c44-4df5-90e2-cdffb0d57352": GbifDataset(
        name="alien_plant_ro",
        description="inventar de teren al plantelor invazive, Universitatea din București",
        citation="Miu I V (2024). alien_plant_ro. Biodiversity Data Journal. "
        "https://doi.org/10.15468/zk9adu",
        gps_survey=True,
    ),
}
# Deliberately not allow-listed (Bucharest, 2026-12): iNaturalist Research-grade Observations
# (50c9509d-…, duplicates of the iNaturalist source), Pl@ntNet automatically identified
# occurrences (14d5676a-…, species guessed by the app), alien_plant_species_ro (9f51fefe-…,
# 1997–2014), Observation.org (8a863029-…, 2012), Pl@ntNet observations (7a3679ef-…, 5 points).


def gbif_source(dataset_key: str) -> str:
    dataset = GBIF_DATASETS.get(dataset_key)
    return f"gbif:{dataset.name}" if dataset else f"gbif:{dataset_key}"


GPS_SURVEY_SOURCES = {gbif_source(key) for key, d in GBIF_DATASETS.items() if d.gps_survey}


@dataclass(frozen=True)
class Observation:
    source: str
    external_id: str
    lon: float
    lat: float
    observed_on: date | None
    year: int | None
    quality: str
    coord_uncertainty_m: float | None
    obscured: bool
    user: str | None
    licence: str | None
    url: str | None
    x: float = math.nan  # metric (UTM) coordinates, filled by project()
    y: float = math.nan


@dataclass(frozen=True)
class FilterStep:
    label: str  # Romanian, printed in the report
    kept: int
    removed: int


@dataclass(frozen=True)
class FilterResult:
    source: str
    points: list[Observation]
    steps: list[FilterStep]
    kept_without_accuracy: int  # points kept although no uncertainty was declared
    dropped_without_accuracy: int  # points dropped only because no uncertainty was declared


def _parse_date(value: Any) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


# ---------------------------------------------------------------------------- parsers


def from_inat(record: dict[str, Any]) -> Observation:
    """An iNaturalist API result, or the compact cached form (id/q/d/acc/ob/loc/u/lic)."""
    location = record.get("location") or record.get("loc")
    if not location:
        raise ValueError(f"Observation {record.get('id')} has no location")
    lat_text, lon_text = str(location).split(",")
    accuracy = record.get("positional_accuracy", record.get("acc"))
    user = record.get("user")
    if isinstance(user, dict):
        user = user.get("login")
    elif user is None:
        user = record.get("u")
    observed = _parse_date(record.get("observed_on", record.get("d")))
    return Observation(
        source=INAT_SOURCE,
        external_id=str(record["id"]),
        lon=float(lon_text),
        lat=float(lat_text),
        observed_on=observed,
        year=observed.year if observed else None,
        quality=str(record.get("quality_grade", record.get("q", ""))),
        coord_uncertainty_m=float(accuracy) if accuracy is not None else None,
        obscured=bool(record.get("obscured", record.get("ob", False))),
        user=user,
        licence=record.get("license_code", record.get("lic")),
        url=f"https://www.inaturalist.org/observations/{record['id']}",
    )


def from_gbif(record: dict[str, Any]) -> Observation:
    """A GBIF occurrence search result. Only allow-listed datasets get quality 'survey'."""
    dataset_key = str(record.get("datasetKey", ""))
    uncertainty = record.get("coordinateUncertaintyInMeters")
    year = record.get("year")
    event_date = str(record.get("eventDate") or "")
    return Observation(
        source=gbif_source(dataset_key),
        external_id=str(record["key"]),
        lon=float(record["decimalLongitude"]),
        lat=float(record["decimalLatitude"]),
        observed_on=_parse_date(event_date) if len(event_date) >= 10 else None,  # often year only
        year=int(year) if year is not None else None,
        quality="survey" if dataset_key in GBIF_DATASETS else "unlisted",
        coord_uncertainty_m=float(uncertainty) if uncertainty is not None else None,
        obscured=False,  # GBIF publishes generalised coordinates with an uncertainty instead
        user=record.get("recordedBy"),
        licence=record.get("license"),
        url=f"https://www.gbif.org/occurrence/{record['key']}",
    )


# --------------------------------------------------------------------------- geometry


def _rings(geometry: dict[str, Any]) -> list[list[list[list[float]]]]:
    if geometry["type"] == "Polygon":
        return [geometry["coordinates"]]
    if geometry["type"] == "MultiPolygon":
        return list(geometry["coordinates"])
    raise ValueError(f"Unsupported AOI geometry type: {geometry['type']}")


def aoi_geometry(aoi: dict[str, Any]) -> dict[str, Any]:
    """The geometry of a GeoJSON FeatureCollection, Feature or bare geometry."""
    if aoi.get("type") == "FeatureCollection":
        return aoi["features"][0]["geometry"]
    if aoi.get("type") == "Feature":
        return aoi["geometry"]
    return aoi


def aoi_bbox(aoi: dict[str, Any]) -> tuple[float, float, float, float]:
    rings = [ring for polygon in _rings(aoi_geometry(aoi)) for ring in polygon]
    lons = [pt[0] for ring in rings for pt in ring]
    lats = [pt[1] for ring in rings for pt in ring]
    return min(lons), min(lats), max(lons), max(lats)


def _in_ring(lon: float, lat: float, ring: list[list[float]]) -> bool:
    inside = False
    j = len(ring) - 1
    for i in range(len(ring)):
        xi, yi = ring[i][0], ring[i][1]
        xj, yj = ring[j][0], ring[j][1]
        if (yi > lat) != (yj > lat) and lon < (xj - xi) * (lat - yi) / (yj - yi) + xi:
            inside = not inside
        j = i
    return inside


def point_in_aoi(lon: float, lat: float, geometry: dict[str, Any]) -> bool:
    for polygon in _rings(geometry):
        outer, holes = polygon[0], polygon[1:]
        if _in_ring(lon, lat, outer) and not any(_in_ring(lon, lat, hole) for hole in holes):
            return True
    return False


def project(points: list[Observation], metric_crs: str) -> list[Observation]:
    zone = utm_zone(metric_crs)
    projected = []
    for point in points:
        x, y = utm_forward(point.lon, point.lat, zone)
        projected.append(replace(point, x=x, y=y))
    return projected


# ---------------------------------------------------------------------------- filters


def precision_ok(
    point: Observation,
    max_uncertainty_m: float,
    allow_missing_accuracy: bool = False,
    strict_accuracy: bool = False,
) -> bool:
    """The coordinate-precision rule, identical for every source (see module docstring)."""
    if point.coord_uncertainty_m is not None:
        return point.coord_uncertainty_m <= max_uncertainty_m
    if strict_accuracy:
        return False
    return allow_missing_accuracy or point.source in GPS_SURVEY_SOURCES


def filter_points(
    points: list[Observation],
    aoi: dict[str, Any],
    metric_crs: str,
    max_uncertainty_m: float = 50.0,
    allow_missing_accuracy: bool = False,
    strict_accuracy: bool = False,
    min_year: int | None = None,
    cell_m: float = 100.0,
    source: str = "",
) -> FilterResult:
    """Apply the #12 filters in order and record how many points each step removes."""
    geometry = aoi_geometry(aoi)
    steps: list[FilterStep] = []
    current = list(points)

    def step(label: str, kept: list[Observation]) -> None:
        nonlocal current
        steps.append(FilterStep(label, len(kept), len(current) - len(kept)))
        current = kept

    steps.append(FilterStep("Înregistrări descărcate", len(current), 0))
    step(
        "Calitate confirmată (Research grade / inventar)",
        [p for p in current if p.quality in ACCEPTED_QUALITY],
    )
    no_accuracy = [p for p in current if p.coord_uncertainty_m is None]
    kept_precision = [
        p
        for p in current
        if precision_ok(p, max_uncertainty_m, allow_missing_accuracy, strict_accuracy)
    ]
    kept_without = sum(1 for p in kept_precision if p.coord_uncertainty_m is None)
    step(f"Precizie ≤ {max_uncertainty_m:g} m (regula comună)", kept_precision)
    step("Coordonate neascunse", [p for p in current if not p.obscured])
    if min_year is not None:
        step(f"Din {min_year} încoace", [p for p in current if p.year and p.year >= min_year])
    step("În interiorul municipiului", [p for p in current if point_in_aoi(p.lon, p.lat, geometry)])
    step(f"Un punct pe celulă de {cell_m:g} m", one_per_cell(project(current, metric_crs), cell_m))
    return FilterResult(
        source=source,
        points=current,
        steps=steps,
        kept_without_accuracy=kept_without,
        dropped_without_accuracy=len(no_accuracy) - kept_without,
    )


def one_per_cell(points: list[Observation], cell_m: float) -> list[Observation]:
    """Keep the most precise (then most recent, then lowest id) observation in each cell."""

    def rank(point: Observation) -> tuple[float, int, str]:
        uncertainty = point.coord_uncertainty_m
        recency = point.observed_on.toordinal() if point.observed_on else (point.year or 0)
        return (uncertainty if uncertainty is not None else math.inf, -recency, point.external_id)

    best: dict[tuple[int, int], Observation] = {}
    for point in points:
        cell = (math.floor(point.x / cell_m), math.floor(point.y / cell_m))
        if cell not in best or rank(point) < rank(best[cell]):
            best[cell] = point
    return sorted(best.values(), key=lambda p: (p.source, p.external_id))


# ---------------------------------------------------------------------------- summary


def nearest_neighbour_m(points: list[Observation]) -> list[float]:
    distances = []
    for i, a in enumerate(points):
        others = [math.hypot(a.x - b.x, a.y - b.y) for j, b in enumerate(points) if j != i]
        if others:
            distances.append(min(others))
    return distances


def distance_to_other(points: list[Observation], others: list[Observation]) -> list[float]:
    """For each point, the distance (m) to the nearest point of another set."""
    if not others:
        return [math.inf] * len(points)
    return [min(math.hypot(a.x - b.x, a.y - b.y) for b in others) for a in points]


def summary(points: list[Observation], recent_from: int = 2023) -> dict[str, Any]:
    distances = sorted(nearest_neighbour_m(points))
    users = Counter(p.user or "?" for p in points)
    years = Counter(p.year for p in points)
    median = distances[len(distances) // 2] if distances else None
    return {
        "n": len(points),
        "recent": sum(1 for p in points if p.year and p.year >= recent_from),
        "years": dict(sorted(years.items(), key=lambda kv: (kv[0] is None, kv[0]))),
        "users": len(users),
        "top_user_share": (users.most_common(1)[0][1] / len(points)) if points else 0.0,
        "top_user": users.most_common(1)[0][0] if points else None,
        "nn_median_m": median,
        "nn_within_200m": sum(1 for d in distances if d < 200),
    }


def to_geojson(points: list[Observation]) -> dict[str, Any]:
    return {
        "type": "FeatureCollection",
        "features": [
            {
                "type": "Feature",
                "geometry": {"type": "Point", "coordinates": [p.lon, p.lat]},
                "properties": {
                    "source": p.source,
                    "external_id": p.external_id,
                    "observed_on": p.observed_on.isoformat() if p.observed_on else None,
                    "year": p.year,
                    "coord_uncertainty_m": p.coord_uncertainty_m,
                    "user": p.user,
                    "licence": p.licence,
                    "url": p.url,
                },
            }
            for p in points
        ],
    }
