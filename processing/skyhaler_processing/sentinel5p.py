from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from skyhaler_processing import team_assets
from skyhaler_processing.config import Config
from skyhaler_processing.gee import aoi_geometry
from skyhaler_processing.grid import (
    MAX_PIXELS,
    OBSERVATION_BAND,
    Grid,
    grid_from_degrees,
    window_name,
)

SOURCE_BAND = "tropospheric_NO2_column_number_density"  # mol/m2
VALUE_BAND = "NO2"  # mean tropospheric column, mol/m2
NORMALISED_BAND = "NO2_norm"  # 0..1, season percentiles
OUTPUT_BANDS = [VALUE_BAND, NORMALISED_BAND, OBSERVATION_BAND]

QA_APPLIED_AT_INGESTION = 0.75  # qa_value threshold already applied by the L3 ingestion
NATIVE_CRS = "EPSG:4326"
NATIVE_RES_DEG = 0.01  # pixel size of the L3 products
NATIVE_SCALE_M = 1113.2  # nominal pixel size in metres, for reducers
SEASON = "season"  # composite label of the whole-season window


def check_quality_setting(config: Config) -> None:
    qa_min = config.sentinel5p.qa_min
    if qa_min > QA_APPLIED_AT_INGESTION:
        raise ValueError(
            f"sentinel5p.qa_min={qa_min:g} nu poate fi respectat: colecția L3 din Earth Engine "
            f"conține doar pixeli cu qa_value >= {QA_APPLIED_AT_INGESTION:g} și nu are bandă "
            "qa_value. Setează qa_min la cel mult 0.75."
        )


def season_window(config: Config) -> tuple[date, date]:
    return config.season.start_date, config.season.end_date


def planned_exports(config: Config) -> list[tuple[date, date, str]]:
    check_quality_setting(config)
    if team_assets.use_assets(config):
        team_assets.check_s5p_season(config)
    start, end = season_window(config)
    plan = [(start, end, window_name("s5p", start, end, SEASON))]
    plan += [(s, e, window_name("s5p", s, e, config.season.composite)) for s, e in config.periods()]
    return plan


def margin_m(config: Config) -> float:
    return config.sentinel5p.buffer_m


def grid_label(config: Config) -> str:
    return f"{NATIVE_RES_DEG:g}° (grila nativă S5P, ~1,1 km), {NATIVE_CRS}"


def native_grid(ee: Any, config: Config, region: Any) -> Grid:
    return grid_from_degrees(region.getInfo(), NATIVE_RES_DEG)


def no2_collection(ee: Any, config: Config, region: Any, start: date, end: date) -> Any:
    last_exclusive = (end + timedelta(days=1)).isoformat()  # filterDate end is exclusive
    return (
        ee.ImageCollection(config.sentinel5p.collection)
        .filterBounds(region)
        .filterDate(start.isoformat(), last_exclusive)
        .select(SOURCE_BAND)
    )


def percentile_bounds(ee: Any, config: Config, region: Any) -> tuple[Any, Any]:
    start, end = season_window(config)
    if team_assets.use_assets(config):
        season_mean = team_assets.s5p_image(ee, config, team_assets.S5P_SEASON_LABEL).select(
            VALUE_BAND
        )
    else:
        season_mean = no2_collection(ee, config, region, start, end).mean().rename(VALUE_BAND)
    study_area = aoi_geometry(ee, config)

    def percentile(p: float) -> Any:
        result = season_mean.reduceRegion(
            reducer=ee.Reducer.percentile([p]),
            geometry=study_area,
            scale=NATIVE_SCALE_M,
            maxPixels=MAX_PIXELS,
        )
        # one band, one percentile: a single value, whatever the key is called
        return ee.Number(ee.Dictionary(result).values().get(0))

    low, high = config.sentinel5p.normalise_percentiles
    return percentile(low), percentile(high)


def build_composite(ee: Any, config: Config, region: Any, start: date, end: date) -> Any:
    check_quality_setting(config)
    if team_assets.use_assets(config):
        # the assets hold the finished mean and count; n_images is the number of orbit images
        image = team_assets.s5p_image(ee, config, team_assets.s5p_label(config, start, end))
        value = image.select(VALUE_BAND)
        observations = image.select(OBSERVATION_BAND).unmask(0)
        origin: dict[str, Any] = {"source": "assets"}
        n_scenes = image.get("n_images")
    else:
        scenes = no2_collection(ee, config, region, start, end)
        value = scenes.mean().rename(VALUE_BAND)
        observations = scenes.count().unmask(0).rename(OBSERVATION_BAND)
        origin = {"source": "gee", "qa_applied": QA_APPLIED_AT_INGESTION}
        n_scenes = scenes.size()

    low, high = percentile_bounds(ee, config, region)
    span = high.subtract(low).max(1e-12)  # guards against a constant season mean
    normalised = value.subtract(low).divide(span).clamp(0, 1).rename(NORMALISED_BAND)

    is_season = (start, end) == season_window(config)
    return (
        value.addBands(normalised)
        .addBands(observations)
        .toFloat()
        .clip(region)
        .set(
            {
                "system:time_start": ee.Date(start.isoformat()).millis(),
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "composite": SEASON if is_season else config.season.composite,
                **origin,
                "percentiles": list(config.sentinel5p.normalise_percentiles),
                "no2_p_low": low,
                "no2_p_high": high,
                "n_scenes": n_scenes,
            }
        )
    )
