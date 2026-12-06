# processing

Satellite data processing for Skyhaler (Sentinel-1/2/5P via Google Earth Engine, risk index).

## Configuration

`config.yaml` is the single source of truth for every non-secret processing parameter. Scripts must
read values from it and never hard-code dates, area, thresholds or `k`.

| Section                    | Holds                                                                                          |
| -------------------------- | ---------------------------------------------------------------------------------------------- |
| `aoi`                      | Study area file (`aoi/bucharest.geojson`, Municipiul București from OSM, EPSG:4326) and buffer |
| `season`                   | Analysis year, season start/end (`MM-DD`) and composite windows (`dekad` or `month`)           |
| `crs`                      | Storage CRS (EPSG:4326) and metric CRS (EPSG:32635, UTM 35N)                                   |
| `grid_resolution_m`        | Analysis grid cell size                                                                        |
| `sentinel2`                | GEE collection, Cloud Score+ collection/band/threshold, spectral `indices`                     |
| `sentinel1` / `sentinel5p` | GEE collections, QA filters, polarisations, NO2 scaling                                        |
| `export`                   | Export `destination` (`asset` or `drive`), `asset_folder`, `drive_folder`, `quicklook_dir`     |
| `risk`                     | Weight `k`, low/medium/high class thresholds and the DB loader `resolution_m`                  |
| `vhr`                      | VHR folders (`source_dir`, `output_dir`), `sensors`, resampling, AOI mask, COG tile size       |

Secrets and per-person values come from environment variables (or the repo-root `.env`, see
`.env.example`), never from `config.yaml`:

- `GEE_PROJECT` (required for GEE scripts): Google Cloud project used for Earth Engine
- `GEE_SERVICE_ACCOUNT_KEY` (optional): path to a service account JSON key file, kept outside
  git. Leave it empty to use your personal Google account: run `earthengine authenticate` once.

## Usage

```python
from skyhaler_processing import load_config

config = load_config()  # processing/config.yaml + repo-root .env
config.periods()  # dekads: [(date(2023, 7, 1), date(2023, 7, 10)), ...] inclusive
config.aoi_geojson()  # parsed AOI GeoJSON
gee = config.require_gee()  # raises GeeConfigError if GEE_PROJECT is missing
```

Invalid values (reversed season, negative `k`, unsorted thresholds, missing AOI file, ...) raise a
`pydantic.ValidationError` at load time.

## Earth Engine setup

The team shares one noncommercial Earth Engine project, `skyhaler` (Contributor tier). Everyone
signs in with their own Google account; no service account key is needed.

1. **Ask for access.** Ask the owner of the `skyhaler` Google Cloud project (the assignee of
   issue #7, `vlasinmarian17` on GitHub) to add your Google account in IAM with these two roles:
   - **Earth Engine Resource Writer** (`roles/earthengine.writer`)
   - **Service Usage Consumer** (`roles/serviceusage.serviceUsageConsumer`)
2. **Install the Earth Engine extra** (kept out of the core dependencies so tests and CI run
   without it):

   ```bash
   cd processing
   pip install -e ".[dev,gee]"
   ```

3. **Authenticate once** with your Google account:

   ```bash
   earthengine authenticate
   ```

4. **Set the project.** Copy `GEE_PROJECT=skyhaler` from `.env.example` into the repo-root `.env`.
   Leave `GEE_SERVICE_ACCOUNT_KEY` empty unless you were explicitly given a service account key.
5. **Run the check** from `processing/`:

   ```bash
   python scripts/check_gee.py
   ```

   On success it prints `OK: ...` and the number of Sentinel-2 images over the study area for the
   configured season. On failure it says what to fix: not authenticated, a missing IAM role, or a
   wrong/unregistered project.

**Never commit a key file or credentials.** Keep any service account JSON key outside the repo
and only point to it with `GEE_SERVICE_ACCOUNT_KEY` in your local `.env`.

## Sentinel-2 composites (task #9)

Cloud-masked median composites, one per window in `season` (9 dekads, Jul–Sep). Each composite has
10 reflectance bands (`B2`..`B12`, scaled to 0–1), the indices listed in `sentinel2.indices`
(NDVI, NDRE, NDMI, MNDWI, BSI) and `n_obs` (number of clear observations per pixel; 0 = gap).

- **Mask:** Cloud Score+ `cs_cdf >= sentinel2.cloud_score_threshold` (0.6).
- **Grid:** fixed 10 m grid in EPSG:32635, snapped to multiples of 10 m, so every composite (and
  later the Sentinel-1 / risk layers) lines up pixel for pixel.
- **Names:** `s2_<year>_dekad_<MMDD>_<MMDD>`, under `projects/<GEE_PROJECT>/assets/<export.asset_folder>/`.

Decide `season.year` in `config.yaml` before the first export (it must match the VHR imagery year
you validate against).

With `inputs.source: assets` (the default, see "Input source" below) the scenes come from the team's
cloud-masked mosaics instead of Cloud Score+. A window without any mosaic is still exported: all
bands are masked and `n_obs` is 0 everywhere, so the loader can fill it from another layer.

```bash
cd processing
python scripts/export_s2_composites.py --dry-run             # list what would be exported, no GEE needed
python scripts/export_s2_composites.py --period 2023-07-01 --wait   # one window as a test
python scripts/quicklook_s2.py                               # RGB / NDVI / n_obs thumbnails + index.html
python scripts/export_s2_composites.py                       # all windows (existing assets are skipped)
```

Options of the export script: `--overwrite` (replace existing assets), `--wait` (poll until the
tasks finish), `--poll-seconds N`. Set `export.destination: drive` to write GeoTIFFs to the Drive
folder `export.drive_folder` instead of Earth Engine assets.

Quick-look output goes to `export.quicklook_dir` (`../data/quicklook`, outside git): open
`index.html`, check each window for cloud artefacts and large gaps (gap fraction is printed too).

Data: contains modified Copernicus Sentinel-2 data (ESA), processed with Google Earth Engine; cloud
mask Cloud Score+ (Google). Keep exports and thumbnails private (no public hosting).

## Sentinel-1 composites (task #10)

Median SAR backscatter composites on the same windows and the same 10 m grid as the Sentinel-2
composites, so the layers line up pixel by pixel (shared code in `skyhaler_processing/grid.py`).
Each composite has `VV` and `VH` in dB, `VH_VV` (VH - VV in dB, cross-polarisation ratio) and
`n_obs` (number of observations per pixel; 0 = gap).

- **Scenes:** `COPERNICUS/S1_GRD` (already calibrated, noise-removed and terrain corrected),
  `sentinel1.instrument_mode` (IW) and one `sentinel1.orbit_pass` (DESCENDING by default; use one
  pass so the incidence angle stays comparable, or `BOTH` to get more observations).
- **Mask:** backscatter below `sentinel1.noise_floor_db` (-30 dB) is treated as noise / scene border.
  There is no cloud mask: radar sees through clouds.
- **Names:** `s1_<year>_dekad_<MMDD>_<MMDD>`, in the same asset folder as the Sentinel-2 composites.
  With `inputs.source: assets` the windows are **monthly** (`s1_<year>_month_<MMDD>_<MMDD>`, see
  "Input source" below).

```bash
cd processing
python scripts/export_s1_composites.py --dry-run                    # list the windows, no GEE needed
python scripts/export_s1_composites.py --period 2023-07-01 --wait   # one window as a test
python scripts/quicklook_s1.py                                      # VV / VH / n_obs previews + index_s1.html
python scripts/export_s1_composites.py --wait                       # all windows (existing assets skipped)
```

Same options as the Sentinel-2 export (`--overwrite`, `--wait`, `--poll-seconds`). Data: contains
modified Copernicus Sentinel-1 data (ESA), processed with Google Earth Engine; keep exports and
thumbnails private.

## Rule-based ambrosia score (task #17)
`scripts/compute_ambrosia_score.py` builds a fallback score from 0 to 1 with expert rules
(`skyhaler_processing/ambrosia_rules.py`): vacant or abandoned land, high late-season NDVI and no
mowing signal in Sentinel-1. It is the baseline for the comparison in #28 and has the format of the
model output, so it can replace it in the pipeline.

`score = greenness * not_water * not_bare * not_woody * no_mowing * moisture`, scaled for each
window by `season_weight`.
- **greenness**: mean NDVI of the August-September windows is high, but below the dense canopy of forest;
- **not_water** (MNDWI), **not_bare** (BSI: bare soil and built-up);
- **not_woody**: mean Sentinel-1 VH backscatter is low (high over trees and buildings);
- **no_mowing**: VH hardly changes between the Sentinel-1 composites (cutting makes it jump by several dB);
- **moisture**: NDMI, ruderal plants stay green in a dry summer (a minor term);
- **season_weight**: 0.3 in early July, 1.0 from mid-August to mid-September, 0.8 at the end of September.

The rules for VH and mowing are skipped without Sentinel-1 (mowing needs at least two composites).
The thresholds are priors listed in `RuleParams`, not fitted: check them against the training
polygons of #14. Cells without a valid late NDVI, MNDWI or BSI are written as nodata.

```bash
cd processing
python scripts/compute_ambrosia_score.py --s2-dir <S2 GeoTIFFs> --s1-dir <S1 GeoTIFFs> --dry-run
python scripts/compute_ambrosia_score.py --s2-dir <S2 GeoTIFFs> --s1-dir <S1 GeoTIFFs>
python scripts/stage_no2.py --s5p-dir <S5P GeoTIFFs>        # no2.tif + no2_normalized.tif per window
python scripts/load_results.py --data-dir ../data/ambrosia_score --model-version rules-v1
```

The composites must be exported as GeoTIFF (`export.destination: drive`). Run the commands from
`processing/`: `--out-dir` is relative to the current folder. The script writes
`../data/ambrosia_score/<YYYY-MM-DD_YYYY-MM-DD>/score.tif`. Only the Sentinel-1 composites that overlap
`season.start`..`season.end` are used for the VH and mowing rules.

### Known limitations

- Harvested cereal fields (e.g. wheat), where ragweed often grows, can be penalised: BSI and MNDWI are
  averaged over the whole season, including early July, and a large VH difference between months is read
  as mowing. In the urban AOI (buffer 0) this matters little, but it is not verified.
- The forest threshold (`ndvi_dense`, NDVI about 0.78-0.90 gives score 0) can cut a dense, healthy ragweed
  stand at the end of August. Check it on the validation points (#12) and the polygons of #14.
- The thresholds are not calibrated yet (see above).

### Full run and validation (task #58)

1. **Score:** `compute_ambrosia_score.py` on the season's S2/S1 GeoTIFFs (9 dekads, July-September).
2. **NO₂:** `scripts/stage_no2.py --s5p-dir <S5P GeoTIFFs>` writes, next to every `score.tif`,
   `no2.tif` (band `NO2`, mol/m²) and `no2_normalized.tif` (band `NO2_norm`). The Sentinel-5P
   exports have three bands; copying them as `no2.tif` would make the loader normalise each window
   with its own percentiles, while `NO2_norm` uses the season percentiles shared by all dekads. A
   dekad pixel without a valid orbit, or a dekad without an export, is filled from the season layer
   (`s5p_<year>_season_<MMDD>_<MMDD>.tif`, required). `--dry-run` lists what each window would use.
3. **Load:**
   `load_results.py --data-dir ../data/ambrosia_score --model-version rules-v1 --truncate`.
4. **Validate:** `scripts/validate_score.py --points <GeoJSON>` aggregates the score on the 100 m
   grid and reports **AUC** (presence vs. background) and the continuous **Boyce index**:
   - background: every valid cell inside the AOI; presences: cells with at least one point (one per
     cell, which also absorbs the 20-100 m geocoding error of `ragweed_pts`);
   - both metrics only depend on the ranking, and every `rules-v1` window is the same score times a
     season weight, so they are computed once, on the window with the highest weight (`--window`
     picks another);
   - filters: `--exclude confidence=low` (repeatable), `--min-year 2023`; the figures go to
     `../data/validation/score_validation.json` (`--out`).

```bash
python scripts/validate_score.py --points ../data/validation/ragweed_pts.geojson \
    --exclude confidence=low
python scripts/validate_score.py --points ../data/validation/validation_points.geojson \
    --out ../data/validation/score_validation_inat_gbif.json
```

`ragweed_pts` is an Earth Engine asset: export the cleaned table as GeoJSON (Code Editor,
`Export.table.toDrive({collection: pts, fileFormat: 'GeoJSON'})`) into `data/validation/`. Its
points are from 2025-2026 while the map is 2023, so the figures measure how well the 2023 habitat
predicts later reports. With presence-background data the AUC ceiling is below 1; fewer than ~30
presence cells give unstable figures (the script warns).

**Show the figures in the app (task #25).** `--store-db` also writes the result into
`model_runs.metrics` of `--model-version` (default `rules-v1`), where `GET /api/v1/model/metrics`
reads it for the "About the data" panel. The database comes from `--database-url`, or
`DATABASE_URL` from the environment or `.env`; the version must already be loaded
(`load_results.py`). The `validation` and `limitations` keys are replaced on every run, so the
panel shows the last validation stored. `--points-source` names the points in the panel (default:
the file name without extension). When the points have a `year` property, a note such as
"Validation points are from 2025–2026; the map is for 2023." is stored with the figures.

```bash
python scripts/validate_score.py --points ../data/validation/ragweed_pts.geojson \
    --exclude confidence=low --store-db --model-version rules-v1
```

## PostGIS loader (task #18)

`scripts/load_results.py` reads the score/NO2 rasters, reprojects them onto the shared, snapped
metric grid, and loads `periods`, `model_runs`, `risk_cells` and `no2_cells`. NO2 is scaled with
`sentinel5p.normalise_percentiles`; the Drive fill value `-9999` is masked. Risk is computed as
`score * (1 + k * no2_norm)` (range `[0, 1 + k]`), so NO2 amplifies pollen risk instead of creating
it: a cell with no ambrosia has no risk. Cells without valid NO2 store `no2_normalized = NULL` and
keep `risk = score`. A pre-computed `risk.tif` is ignored (it used the old formula) with a warning.
The whole load runs in a single transaction, so `--truncate` is safe to repeat.

`scripts/suggest_thresholds.py` reads `risk_cells` and prints the p50/p75/p90/p95 of `risk_value`
over cells with `ambrosia_score > 0` across all periods, then proposes the low/medium and
medium/high breaks; set `risk.thresholds` from it and update `risk.thresholds_calibrated_for`.
The thresholds in `config.yaml` are the p50 and p90 of `risk_value` over the nine windows of the
`rules-v1` score (about 50% low, 40% medium, 10% high of the cells with `ambrosia_score > 0`), fixed
for every window so the classes stay comparable across the season; recalibrate them when the model
score replaces `rules-v1`. The choice of `k` (0.5, a design weight) is justified in
`docs/REQUIREMENTS.md` section 9.5.

```bash
pip install -e ".[loader]"
python scripts/load_results.py --data-dir ../data/results --truncate
```

See the repo-root `README.md` for the data layout, flags and the PostGIS integration test. The
processing CI job installs the `loader` extra so the raster path is exercised too.

## Training-polygon labelling and validation (issue #14)

Humans label training polygons manually in QGIS on summer VHR imagery; the tooling never creates
labels. Label well inside objects, leaving an inner buffer of 3–5 m from object edges. Spread work
across sectors where VHR coverage allows, and avoid mixing incompatible seasons. Fill every
`label`, `source_image`, `acquired_on` and `labelled_by` field. Allowed labels are `ruderal`,
`lawn`, `crops`, `bare_soil`, `buildings`, `forest` and `water`; see D002 in
`docs/REQUIREMENTS.md` for collection targets and the deterministic cost-based 1000 m
spatial-block split.

Keep GeoPackages and all other imagery-derived data under the git-ignored `data/` directory.
Export the six sector boundaries privately as described in `processing/aoi/README.md`, then run
these commands from the repository root:

```bash
python processing/scripts/load_sectors.py processing/aoi/sectors.geojson --truncate
python processing/scripts/load_training_polygons.py data/labelling/*.gpkg --truncate
python processing/scripts/validate_training_polygons.py
```

The training loader accepts one or more GeoPackages. **Load every labeller's file together in the
same run:** `source_dataset` is the file stem (duplicate stems are refused), and the 1000 m blocks
plus the train/test split are computed over the union of all files, never per file. Each run
rebuilds `training_polygons` from exactly the files given in one transaction. A non-empty table is
refused unless `--truncate` is passed; with it, the loader prints the existing row count and
datasets, warns about any datasets that would be dropped, and then replaces the table. Always pass
the full set even when only one file changed. `--source-dataset` is allowed only with a single file.
The independent ~10% second-labelling file is a review artefact and must **not** be passed to this
loader, so keep it outside `data/labelling/` or exclude it from the glob.

The loader requires EPSG:32635, flattens 3D geometries to 2D, and validates every feature before
connecting to the database. The report is read-only; use `--format json` for machine-readable output
and `--strict-targets` to fail on collection-target shortfalls or unwaived empty sectors. Use
`--waive-sector NAME` only with an explicit coverage-based justification.

All maps, figures and slides must show: **"Data © AIM Space, provided for educational use in the
ROSPIN Satellite Data Processing Masterclass 2026"** plus the relevant dataset source credit.
Sector/AOI outputs must also credit **OpenStreetMap contributors, ODbL 1.0**. Keep all licensed
imagery and derived data private.

## VHR imagery (task #13)

`scripts/prepare_vhr.py` turns the visual GeoTIFFs made in Colab from the AIM Space archives into
layers for labelling in QGIS (issue #14) and for the map tile layer (issue #24).

**Inputs.** Download the files from the team's `vizual` Drive folder into `vhr.source_dir`
(`../data/vhr/raw`), keeping their names: `<SENSOR>_<YYYYMMDD>[_<scene>]_<PRODUCT>.tif`, e.g.
`KOMPSAT3A_20220719_00067946_PAN.tif`, `PLEIADESNEO_20230802_RGB.tif`. Only the sensors in
`vhr.sensors` are used (KOMPSAT-3A, Pléiades Neo, SPOT 7); KOMPSAT-2 (Sighișoara) and Landsat
(30 m) are ignored.

**Without downloading by hand:** install Google Drive for desktop, add a shortcut to the `vizual`
folder in "My Drive" and point `VHR_SOURCE_DIR` in the repo-root `.env` at it, e.g.
`VHR_SOURCE_DIR=G:\My Drive\vizual`. It overrides `vhr.source_dir`; Drive fetches each file when the
script reads it. Outputs still go to `vhr.output_dir`, on the local disk.

**What it does**, per image that meets the study area:

1. reprojects to `crs.metric` (UTM 35N) at the native pixel size rounded to centimetres (0.55 m PAN,
   2.2 m colour for KOMPSAT-3A; 0.3 m for Pléiades Neo), on a grid snapped to multiples of that
   size, so tiles of the same product line up pixel for pixel;
2. crops to the AOI bounding box and marks as invalid, in an internal mask, the pixels outside
   the AOI polygon (`vhr.mask_outside_aoi`), the fill frame around the scene (0 on every band and
   connected to the image border) and alpha-transparent pixels. There is no nodata value: pixel
   values stay as in the source, so a band at 0 in dark vegetation or a deep shadow inside the
   scene is not hidden;
3. writes a Cloud Optimized GeoTIFF to `vhr.output_dir` (`../data/vhr/cog`): DEFLATE, 512 px tiles,
   internal overviews, with `SENSOR`, `ACQUISITION_DATE`, `SOURCE_FILE` and `CREDIT` tags;
4. builds a VRT mosaic per sensor, date and product when a date has several tiles
   (`kompsat3a_20220719_pan_mozaic.vrt`);
5. writes `manifest.json`: date, sensor, product, resolution, bounds and the share of the AOI each
   image covers. Issue #14 takes `source_image` and `acquired_on` from it.

```bash
cd processing
pip install -e ".[dev,loader]"                 # rasterio + numpy
python scripts/prepare_vhr.py --dry-run         # list inputs, CRS, size and AOI overlap; writes nothing
python scripts/prepare_vhr.py --only PLEIADES   # one product as a test
python scripts/prepare_vhr.py                   # everything (already processed images are skipped)
python scripts/prepare_vhr.py --check           # re-check outputs: CRS, COG layout, overviews, mask, credit
```

`--overwrite` reprocesses existing outputs. In QGIS, drag the `.tif` or `_mozaic.vrt` files from
`data/vhr/cog` onto the map; for labelling use PAN (0.55 m) with the colour image on top, or the
Pléiades Neo RGB.

**Licence.** Data © AIM Space, provided for educational use in the ROSPIN Satellite Data Processing
Masterclass 2026 (plus KOMPSAT-3A © KARI, Pléiades Neo / SPOT 7 © Airbus DS). Educational use only:
never commit, upload or host the imagery or anything derived from it, and delete all copies by
31 January 2027. Everything stays under the git-ignored `data/` folder.

## Development

```bash
cd processing
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,loader]"
ruff check . && ruff format --check .
pytest -v
```

AOI boundary: © OpenStreetMap contributors, ODbL 1.0.

## Sentinel-5P NO2 (task #11)

Tropospheric NO2 column (mol/m2) from TROPOMI: one mean over the whole season plus one mean per
window, each with `NO2`, `NO2_norm` (0..1) and `n_obs` (number of valid orbits; 0 = gap).

- **Quality:** the Earth Engine L3 collection has **no `qa_value` band**; its pixels are already
  filtered at `qa_value` >= 0.75 on ingestion. So nothing can be filtered again in Earth Engine,
  and `sentinel5p.qa_min` above 0.75 is rejected with an error. With `inputs.source: assets` the
  filtering is whatever was done when the team's S5P assets were made (to be confirmed with the
  author); the assets keep only orbit images with cloud fraction <= 0.3.
- **Grid:** the native 0.01 degree graticule of the products (~1.1 km north-south, ~0.8 km
  east-west), EPSG:4326, exported without resampling. The real TROPOMI footprint is coarser
  (about 3.5 x 5.5 km), so neighbouring cells are not independent. A 100 m grid would repeat
  every value ~100 times. The area is widened by `sentinel5p.buffer_m` (10 km, on top of
  `aoi.buffer_m`) so cells at the city edge have neighbours.
- **Normalisation:** `NO2_norm = clamp((NO2 - p_low) / (p_high - p_low), 0, 1)`, with the 5th and
  95th percentile (`sentinel5p.normalise_percentiles`) of the _season_ mean over the study area.
  Every window uses the same two numbers (stored as `no2_p_low`, `no2_p_high` on each asset), so
  the dekads stay comparable. A dekad without a valid orbit stays a gap; `scripts/stage_no2.py` fills
  it from the season layer when it prepares the loader's inputs (see "Full run and validation").
- **Names:** `s5p_<year>_season_<MMDD>_<MMDD>` and `s5p_<year>_dekad_<MMDD>_<MMDD>`, in the same
  asset folder as the Sentinel-1/2 composites.

```bash
cd processing
python scripts/export_s5p_composites.py --dry-run                  # the 10 layers, no GEE needed
python scripts/export_s5p_composites.py --period 2023-07-01 --wait  # season + first dekad as a test
python scripts/quicklook_s5p.py                                    # previews + index_s5p.html
python scripts/export_s5p_composites.py --wait                     # all layers (existing skipped)
```

**Station comparison (calitateaer.ro).** Prepare `stations.csv` from the station data
(`station,lat,lon,window,no2_ugm3`; `window` is `season` or the start date of a dekad; take the
coordinates from the station pages, do not guess them), then:

```bash
python scripts/compare_no2_stations.py stations.csv --check   # validate the CSV, no GEE needed
python scripts/compare_no2_stations.py stations.csv           # writes data/quicklook/no2_stations/
```

The result is `pairs.csv`, `summary.txt` (Pearson and Spearman correlation, in Romanian) and
`scatter.svg`. A satellite column and a surface concentration measure different things, so read the
correlation as a plausibility check on the ranking and the trend, not as a validation of the values.
Stations outside the exported area (or on a cell without observations) are listed in the summary
and left out of the correlation. A single station with a strong local source can dominate the
result, so check the scatter plot and report the correlation with and without such outliers.

Data: contains modified Copernicus Sentinel-5P data (ESA/KNMI), processed with Google Earth
Engine; station data from the National Air Quality Monitoring Network (calitateaer.ro).

## Input source: the team's assets (`inputs.source`)

`config.yaml` selects where the composites are built from:

- `inputs.source: gee`: the public Earth Engine collections (Sentinel-2 SR + Cloud Score+,
  `COPERNICUS/S1_GRD`, `COPERNICUS/S5P/OFFL/L3_NO2`), any year.
- `inputs.source: assets` (the default in `config.yaml`): the team's own exports in the GEE project,
  for May-September of **2023-2025** (2026 has no monthly Sentinel-2 collections). The export
  scripts and quicklooks keep the same output names and bands, so later steps do not change.

| Layer       | Asset                                                                                                 | How it is used                                                                                                                    |
| ----------- | ----------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------- |
| Sentinel-2  | `S2_Bucuresti_<luna>_<an>`: cloud-masked mosaic per date, B2..B12 (0..10000)                          | median per dekad (`s2_<year>_dekad_*`), indices and `n_obs` as before                                                             |
| Sentinel-1  | `S1_Bucuresti_<ASC\|DESC>_lunar`: monthly composite, bands `VV_dB, VH_dB, VHVV_dB, RVI, VH_std_dB, n` | **monthly** windows (`s1_<year>_month_*`) with `VV, VH, VH_VV, n_obs`; pass from `sentinel1.orbit_pass` (`BOTH` averages the two) |
| Sentinel-5P | `S5P_NO2_Bucuresti_<an>`: images `D1..D9` and `sezon`, bands `NO2`, `n_obs`                           | same 10 layers as before, `NO2_norm` computed from the `sezon` image, native 0.01° grid                                           |

Why Sentinel-1 is monthly: one orbit pass revisits every 12 days, so a dekad often holds 0 or 1
scene. Notes: the descending composites mix relative orbits 109 and 7 (slightly different incidence
angles); the 10 m Sentinel-5P assets are resampled from ~1 km cells, so the export samples them back
on the native graticule; the Sentinel-5P assets also keep only orbit images with cloud fraction <= 0.3 (stricter than
`gee`); the cloud mask of the Sentinel-2 assets was applied when they were made
(see `clear_pct` on each image). Other years: change `season.year`, nothing is re-exported from raw
data. The year must match the VHR imagery.
