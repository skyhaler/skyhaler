# Requirements (draft, to be agreed by the team)

## Goal

Help people with allergies and asthma plan ahead by combining pollen sources (e.g. ragweed) and air quality.
Study area: Bucharest. Deadline: ROSPIN Demo Day, December 2026 (confirm date: 11 or 12 Dec).

## Data

| Source                             | Use                        | Notes                                             |
| ---------------------------------- | -------------------------- | ------------------------------------------------- |
| Sentinel-2 (GEE)                   | vegetation, NDVI, Red Edge | free                                              |
| Sentinel-5P (TROPOMI)              | NO2, aerosol, HCHO         | free, 3.5 x 5.5 km                                |
| PlanetScope (Planet Insights)      | 3 m time series            | SR change on 30 Nov 2026, keep periods consistent |
| KOMPSAT-3A / Pleiades Neo / SPOT 7 | VHR summer imagery         | masterclass licence, private only                 |
| Ragweed ground truth               | validation                 | to be collected                                   |

## Functional (TBD)

- Map with pollen-source layer and air quality layer.
- TBD: user input, alerts, time resolution.

## Non-functional

- No secrets or data in git.
- Licence: educational use only, private demo, credit lines on all outputs.
- Romanian labels in outputs.

## Validation

- Independent reference (ground truth), baseline, honest test split by area/time, uncertainty stated.

## Open questions

- Final study area (Pleiades 38 km2 vs a KOMPSAT-3A tile).
- Who owns which component.

## Decision log

### D001 — Mapping library: Leaflet vs. MapLibre (Issue #5)

- Date: 2026-11-25
- Decision: MapLibre GL JS

#### Comparison

| Criterion                   | Leaflet                             | MapLibre GL JS                         |
| --------------------------- | ----------------------------------- | -------------------------------------- |
| GeoJSON layers              | Native support                      | Native support                         |
| VHR raster/tile layers      | Native support                      | Native support                         |
| Legends                     | Custom controls                     | Custom controls                        |
| Geolocation                 | Built-in (`map.locate()`)           | Built-in (`GeolocateControl`)          |
| Rendering                   | SVG / Canvas                        | GPU-accelerated WebGL                  |
| Vector tiles                | Requires plugins                    | Native support                         |
| Performance with many cells | May require additional optimization | Better suited to large, tiled datasets |
| Implementation complexity   | Low                                 | Moderate                               |

#### Rationale

MapLibre GL JS was selected for its GPU-accelerated rendering,
native vector tile support and data-driven styling. These
features provide better scalability for visualizing large
numbers of pollen-risk cells, air quality layers and VHR imagery.

#### Implementation

- Use `maplibre-gl` with React and TypeScript.
- Use GeoJSON for initial risk and air quality layers.
- Use raster tiles for VHR imagery.
- Switch to vector tiles if performance becomes an issue.
- Implement custom legends and built-in geolocation.
- Serve licensed imagery and derived data locally.

#### Trade-offs

Higher implementation complexity and WebGL dependency.
Performance must be validated with actual project datasets.

#### References

- https://leafletjs.com/reference.html
- https://maplibre.org/maplibre-gl-js/docs/

### 9.5 Risk score, NO₂ amplification and levels

The final risk combines the ragweed source score with the NO₂ exposure:

    risk = ambrosia_score × (1 + k × no2_normalized)

`ambrosia_score` and `no2_normalized` are both in [0, 1], so `risk` lies in [0, 1 + k]. NO₂ is
normalised with the p5/p95 of the Sentinel-5P composite (`sentinel5p.normalise_percentiles`).
The NO₂ term only amplifies the source score; it cannot create risk where there is no ragweed
source (`ambrosia_score = 0` gives `risk = 0`).

**Choice of k = 0.5.** The multiplier is a design weight, not a fitted coefficient.
The literature supports the direction of the effect but not its size:

- Ragweed exposed to NO₂ produces pollen with more of the major allergen Amb a 1 (Zhao et al.
  2015), and roadside ragweed pollen is more allergenic (Ghiani et al. 2012; see also Frank &
  Ernst 2016, Front. Plant Sci. 7:91).
- Epidemiological estimates of the NO₂ effect on allergic outcomes are small: OR 1.08 per
  10 µg/m³ (Wang et al. 2024, J Asthma Allergy 17:349-359), +1.3% respiratory ER admissions per
  10 µg/m³ (PMC4974813), pooled RR 1.004 (EHP 2023;131:047003).

With k = 0.5 the maximum amplification is +50% of the source score, reached at the p95 NO₂
level. This is equivalent to an NO₂ contrast of about 53 µg/m³ at the 8% per 10 µg/m³ estimate,
or about 314 µg/m³ at the 1.3% per 10 µg/m³ estimate. k = 0.5 is therefore a generous weight
compared with the epidemiology; k = 0.25 is also defensible. The effect of k is documented
below so the value can be changed in `config.yaml` (`risk.k`) without touching the code.

**Levels.** Thresholds are the p50 and p90 of `risk_value` over the cells with
`ambrosia_score > 0` in all nine 2023 dekad windows (201 465 cell-windows, `rules-v1` score,
k = 0.5): low < 0.0745, medium 0.0745-0.4175, high ≥ 0.4175. This gives 50.0% low, 40.0%
medium and 10.0% high of the cells with a non-zero source score. The thresholds are fixed for
all windows so the classes stay comparable across the season.

Sensitivity of the class shares to k, with the thresholds above held fixed
(cells with `ambrosia_score > 0`):

| k    | low   | medium | high  |
| ---- | ----- | ------ | ----- |
| 0.0  | 56.1% | 38.0%  | 5.9%  |
| 0.25 | 52.8% | 39.3%  | 7.9%  |
| 0.5  | 50.0% | 40.0%  | 10.0% |
| 1.0  | 45.5% | 40.4%  | 14.0% |

The thresholds are calibrated for the rule-based `rules-v1` score
(`risk.thresholds_calibrated_for: multiplicative_amplifier`). They must be recalibrated with
`scripts/suggest_thresholds.py` when the model score replaces `rules-v1` (task #28).
