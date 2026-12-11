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

### D003 — Main ambrosia_score model: rf-v2 (Random Forest) (Issue #15)

- Date: 2026-12-07
- Decision: `rf-v2` is the main `ambrosia_score` model on the map; `rules-v1` stays as a fallback

#### Rationale

On the independent `ragweed_pts` (222 presence cells) `rf-v2` beats `rules-v1`: AUC 0.657 vs 0.504
and Boyce 0.269 vs −0.756. The result holds after excluding points within 250 m of any training
polygon (181 cells: AUC 0.656, Boyce 0.206; `rules-v1` 0.511 / −0.757). On the iNaturalist and
GBIF points (73 cells) all models are indistinguishable (AUC about 0.57).

#### Trade-offs

Skill is modest (AUC about 0.66). Validation points are from 2025–26 while the map is for 2023, and
the presence points are spatially clustered. Crops are scored as ragweed. The thresholds change
(`[0.1902, 0.6400]`) and the shared database needs one reload after the threshold update.

### 9.3 ambrosia_score (Random Forest, rf-v2)

Seasonal Sentinel-2 + Sentinel-1 signature per 10 m pixel, Random Forest, output probability
`ambrosia_score` ∈ [0, 1] that the pixel is ruderal land (ragweed habitat). Code:
`processing/skyhaler_processing/ambrosia_rf.py` and `processing/scripts/train_ambrosia_rf.py`.

- **Features (69).** Per Sentinel-2 dekad (9, 2023-07-01 to 09-30): NDVI, NDMI, MNDWI, BSI, B4,
  B8, B11. Per Sentinel-1 monthly composite (3): VV, VH. Gaps stay NaN (NaN-tolerant forest).
- **Target.** `ruderal` polygons are positive; every other D002 class is negative.
- **Training data.** 245 polygons from `training_polygons` (D002): ruderal 79, forest 39,
  bare_soil 35, lawn 27, crops 26, water 21, buildings 18. The D002 targets are not met (ruderal
  79 of 100). The polygons come from VHR images of 2019–2023.
- **Model.** `RandomForestClassifier`, 300 trees, `min_samples_leaf` 5, `max_features` sqrt,
  `class_weight` balanced_subsample, at most 500 pixels per polygon, seed 14.
- **Split.** The D002 spatial blocks of `training_polygons.split` (1000 m, 30% test); never a
  pixel-level split.
- **Output.** `score = seasonal probability × season weight` of the window (as `rules-v1`),
  written as `score.tif` per dekad (float32, nodata −9999). Parameters and metrics are saved in
  `model_runs` (`params.model`, `metrics.training`, `metrics.validation`).
- **Held-out polygons** (83, threshold 0.5): AUC 0.943, accuracy 0.867, precision 0.743, recall
  0.929, F1 0.825; confusion matrix tn 46, fp 9, fn 2, tp 26.
- **Independent validation** (`ragweed_pts`, window 2023-08-11 to 08-20): `rf-v2` AUC 0.657,
  Boyce 0.269; with points at least 250 m from any training polygon 0.656 / 0.206. `rules-v1`
  scores 0.504 / −0.756 (0.511 / −0.757). iNaturalist + GBIF: AUC about 0.57 for all models.
- **Limitations.** Validation points are from 2025–26, the map is for 2023; modest skill; 98.8% of
  the crop test pixels score above 0.5; many training polygons are from other years than 2023.
- **Thresholds for `rf-v2`** (`scripts/suggest_thresholds.py --model-version rf-v2`, p50 and p90,
  about 50/40/10%): `[0.1902, 0.6400]`, computed with the season-normalised NO₂ of 9.5 (the same
  `no2.tif` / `no2_normalized.tif` as `rules-v1`). A first run with the original 3-band NO₂ export
  gave `[0.2102, 0.6958]`. They replace the `rules-v1` thresholds of 9.5 when `rf-v2` is loaded as
  the main model.

### 9.4 Validation of ambrosia_score (rf-v2) (Issue #16)

**Held-out polygons.** The split is by polygon (1000 m spatial blocks, seed 14, 30% test), so no
polygon and no neighbouring block is in both training and test. The test set has 83 polygons
(28 `ruderal`). Positive class `ruderal`, threshold 0.5 on the seasonal probability.

| Level | n | Accuracy | Precision | Recall | F1 | AUC | Confusion (tn / fp / fn / tp) |
|---|---|---|---|---|---|---|---|
| Polygons | 83 | 0.867 | 0.743 | 0.929 | 0.825 | 0.943 | 46 / 9 / 2 / 26 |
| Pixels | 5272 | 0.811 | 0.796 | 0.731 | 0.762 | 0.912 | 2681 / 408 / 587 / 1596 |

Polygon level also: Brier 0.110, average precision 0.897. Recall is higher than precision: the
model prefers to flag a polygon as ruderal rather than miss one, which is the safe direction for
an allergy-risk map.

Share of test pixels with probability > 0.5, per true class:

| Class | Share > 0.5 |
|---|---|
| ruderal (target) | 0.731 |
| crops | 0.988 (only 5 of 9 test polygons gave pixels) |
| bare_soil | 0.314 |
| lawn | 0.226 |
| forest | 0.039 |
| buildings | 0.022 |
| water | 0.000 |

`crops` is almost always scored as `ruderal`: in the 9-dekad window the two look alike. This is the
main known error of rf-v2 (see limitations in 9.3).

**iNaturalist check.** rf-v2 is also scored against iNaturalist observations only (the GBIF points
are excluded, they are older than the 2023 map), on 100 m cells, window 2023-08-11 to 2023-08-20,
23887 background cells. AUC uses presence cells against background.

| Points | Presence cells | rf-v2 AUC / Boyce | rules-v1 AUC / Boyce |
|---|---|---|---|
| iNaturalist, all years | 20 | 0.621 / 0.388 | 0.589 / 0.664 |
| iNaturalist, 2023 or later | 17 | 0.624 / 0.491 | 0.618 / 0.686 |

Mean rf-v2 score is 0.365 at presences against 0.287 on background. With fewer than 30 presence
cells the figures are unstable, so this check shows no clear difference between rf-v2 and
rules-v1; it neither confirms nor contradicts the model. The independent `ragweed_pts` check in 9.3
is the stronger evidence (AUC 0.656 against 0.511 on the points at least 250 m from training polygons).

**rf-v2 against rules-v1 (Issue #28).** This compares the two `ambrosia_score` maps, not the
risk map shown in the app (that one is the score amplified by NO₂ with fixed thresholds). Same
cleaned `ragweed_pts` (249 points), same metrics (`validate_score.py`), same 2023 map window
(2023-08-11 to 2023-08-20). rf-v2 was not trained on these points, so no cross-validation is
needed. Most points are from 2025-26 while the map is 2023; this gap is the same for both
models, so it does not favour either.

| Points | Presence cells | rules-v1 AUC / Boyce | rf-v2 AUC / Boyce |
|---|---|---|---|
| high + medium | 222 | 0.504 / -0.756 | 0.657 / 0.269 |
| high only | 71 | 0.495 / -0.134 | 0.659 / 0.084 |
| >= 250 m from training polygons | 181 | 0.511 / -0.757 | 0.656 / 0.206 |

The rules separate presences from background no better than chance; rf-v2 reaches AUC about 0.66
in all rows. Boyce is noisy on 71 cells, so AUC is the figure to read. The About panel and the
slides use the last row (0.656 / 0.206 against 0.511 / -0.757), which leaves out points next to
the training polygons; quote this one pair everywhere.

*Agreement map of ambrosia_score* (`scripts/compare_models.py`): each model's cells are put into low, medium and high
by its own 50th and 90th percentile (a value equal to a threshold goes to the lower class), so the
comparison does not depend on how the thresholds were calibrated. Over 2 394 593 valid cells:
Spearman 0.326, class agreement 0.535, Cohen's kappa 0.177, overlap of the high class (Jaccard)
0.115. Both low 39.1%, both medium 12.3%, both high 2.1%, rf-v2 higher 31.5%, rules-v1 higher
15.0%. The models agree on what is clearly not ragweed habitat but disagree on where the risk is
highest. Because rules-v1 has no skill on the points, it is only a technical fallback.

**Reproducing the panel validation.** `ragweed_pts_far250` is `ragweed_pts.geojson` (field
ragweed observations, 222 presence cells) with the points closer than 250 m to a training
polygon removed, which leaves 204 points in 181 cells. The filter removes points that sit
next to the training data, so the check is not optimistic. The point files are data and are
not in git; ask the team for `ragweed_pts.geojson` and `validation_points.geojson`.

**Storage.** Everything is in `model_runs.metrics` of the `rf-v2` row: `training.test_polygon` and
`training.test_pixel` (held-out metrics), `validation` (panel, `ragweed_pts_far250`) and
`inaturalist_check` (this check, stored with `validate_score.py --metrics-key inaturalist_check`).
`GET /model/metrics` reads only `validation` and `limitations`.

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
k = 0.5, NO₂ normalised with the season percentiles): low < 0.0669, medium 0.0669-0.3872,
high ≥ 0.3872. This gives 50.0% low, 40.0%
medium and 10.0% high of the cells with a non-zero source score. The thresholds are fixed for
all windows so the classes stay comparable across the season.

Sensitivity of the class shares to k, with the thresholds above held fixed
(cells with `ambrosia_score > 0`):

| k    | low   | medium | high  |
| ---- | ----- | ------ | ----- |
| 0.0  | 53.7% | 39.4%  | 6.9%  |
| 0.25 | 51.6% | 39.9%  | 8.5%  |
| 0.5  | 50.0% | 40.0%  | 10.0% |
| 1.0  | 47.4% | 39.8%  | 12.8% |

The thresholds are calibrated for the rule-based `rules-v1` score
(`risk.thresholds_calibrated_for: multiplicative_amplifier`). They must be recalibrated with
`scripts/suggest_thresholds.py` when the model score replaces `rules-v1` (task #28).
