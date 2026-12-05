# Requirements (draft, to be agreed by the team)

## Goal
Help people with allergies and asthma plan ahead by combining pollen sources (e.g. ragweed) and air quality.
Study area: Bucharest. Deadline: ROSPIN Demo Day, December 2026 (confirm date: 11 or 12 Dec).

## Data
| Source | Use | Notes |
| --- | --- | --- |
| Sentinel-2 (GEE) | vegetation, NDVI, Red Edge | free |
| Sentinel-5P (TROPOMI) | NO2, aerosol, HCHO | free, 3.5 x 5.5 km |
| PlanetScope (Planet Insights) | 3 m time series | SR change on 30 Nov 2026, keep periods consistent |
| KOMPSAT-3A / Pleiades Neo / SPOT 7 | VHR summer imagery | masterclass licence, private only |
| Ragweed ground truth | validation | to be collected |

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

| Criterion | Leaflet | MapLibre GL JS |
| --- | --- | --- |
| GeoJSON layers | Native support | Native support |
| VHR raster/tile layers | Native support | Native support |
| Legends | Custom controls | Custom controls |
| Geolocation | Built-in (`map.locate()`) | Built-in (`GeolocateControl`) |
| Rendering | SVG / Canvas | GPU-accelerated WebGL |
| Vector tiles | Requires plugins | Native support |
| Performance with many cells | May require additional optimization | Better suited to large, tiled datasets |
| Implementation complexity | Low | Moderate |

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

### D002 — Training-polygon labels, collection targets and spatial split (Issue #14)

- Date: 2026-12-05
- Decision: Seven manual classes, spatially blocked train/test assignment, and sector/coverage-aware reporting

#### Classes and targets

The positive class is `ruderal`. The negative classes are `lawn`, `crops`, `bare_soil`,
`buildings`, `forest` and `water`. The loader rejects every other label. `class_group`
(`positive` or `negative`) is derived in code and is not stored.

Collect at least 100 `ruderal` polygons (ideally 120–150) and at least 180 negative polygons
in total. Minimum negative sub-class counts are 40 each for `lawn`, `crops` and `bare_soil`,
and 20 each for `buildings`, `forest` and `water`. The first three are the classes most easily
confused with ruderal.

#### Split

Use polygon centroids in EPSG:32635 to assign polygons to 1000 m spatial blocks. Compute the
split over the **union of every labeller's GeoPackage loaded in the same run**, never per file.
Assign each whole block to train or test with target test fraction 0.30 and deterministic seed 14;
never split polygons from one block between train and test. Precompute the per-label test target
(`0.30 × label total`), order blocks by descending polygon count with the seed-14 shuffle breaking
ties, and assign a block to test only when that lowers the total squared relative deviation from
the per-label targets. Although labels are attached to individual polygons, evaluation remains
honest by area rather than by an independent polygon-wise split. Polygons close to either side of a
1000 m block border can land in different splits, so spatial autocorrelation is not fully removed
and the test estimate is slightly optimistic; a buffer between blocks is a possible later
refinement.

#### Sectors, provenance and independent review

Load Bucharest sectors 1–6 from OpenStreetMap (ODbL). VHR imagery covers only about 62% of the
AOI (union of Pleiades 2023, KOMPSAT-3A 2021-07-29 and 2021-08-25, and SPOT7 2021-08-20;
Pleiades alone covers about 16%). Judge sector spread against VHR-covered area and allow an
explicit, documented waiver for a sector with very little coverage.

Every polygon records `label`, `source_image`, `acquired_on` and `labelled_by`. Reports count
polygons per `source_image` to expose sensor/year confounding. All labellers' files must be loaded
together in one run so block ids and the split see the union. A reload refuses a non-empty table
unless `--truncate` is passed; with it, the loader reports the existing rows and datasets, including
any dataset that would be dropped, before replacing the table. Independent second labelling of
approximately 10% of polygons remains a separate review file; it is not loaded into
`training_polygons` and is outside this tooling.

#### Rationale

A fixed class vocabulary prevents ambiguous training data. Minimum counts focus effort on
confusable negative classes, while deterministic spatial blocks reduce spatial leakage and make
loads reproducible. Source and sector breakdowns reveal coverage and sensor biases that a single
overall accuracy would hide.

#### Trade-offs

Whole-block splitting cannot guarantee exact class proportions, especially for spatially
clustered or rare classes. Coverage is incomplete and differs by sensor and year, so sector and
source balances are diagnostic targets rather than proof of representativeness. Manual review
and second labelling are still required; the tooling does not create or validate semantic labels.