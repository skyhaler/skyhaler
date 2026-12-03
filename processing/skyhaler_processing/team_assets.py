from __future__ import annotations

from datetime import date
from typing import Any

from skyhaler_processing.config import Config

ASSET_MONTHS: dict[int, str] = {5: "mai", 6: "iunie", 7: "iulie", 8: "august", 9: "septembrie"}
ASSET_YEARS = (2023, 2024, 2025)  # 2026 has no monthly Sentinel-2 collections

S2_COLLECTION = "S2_Bucuresti_{month}_{year}"
S1_IMAGE = "S1_Bucuresti_{orbit}_lunar/S1_{orbit}_Buc_lunar_{year}{month:02d}"
S5P_IMAGE = "S5P_NO2_Bucuresti_{year}/S5P_NO2_{year}_{label}"
S5P_SEASON_LABEL = "sezon"
S5P_DEKADS = 9  # D1..D9 = the nine dekads of 1 July - 30 September

S1_BANDS = {"VV_dB": "VV", "VH_dB": "VH", "VHVV_dB": "VH_VV", "n": "n_obs"}
S1_ORBITS = {"ASCENDING": "ASC", "DESCENDING": "DESC"}


def use_assets(config: Config) -> bool:
    return config.inputs.source == "assets"


def check_season(config: Config) -> None:
    year = config.season.year
    if year not in ASSET_YEARS:
        raise ValueError(
            f"Asset-urile echipei acoperă anii {ASSET_YEARS[0]}–{ASSET_YEARS[-1]}, nu {year} "
            "(pentru 2026 lipsesc colecțiile lunare Sentinel-2). Schimbă season.year."
        )
    first, last = config.season.start_date.month, config.season.end_date.month
    if first < min(ASSET_MONTHS) or last > max(ASSET_MONTHS):
        raise ValueError(
            f"Asset-urile echipei acoperă lunile {min(ASSET_MONTHS)}–{max(ASSET_MONTHS)} "
            f"(mai–septembrie); sezonul configurat are lunile {first}–{last}."
        )


def check_s5p_season(config: Config) -> None:
    check_season(config)
    season = config.season
    if season.composite != "dekad" or (season.start, season.end) != ("07-01", "09-30"):
        raise ValueError(
            "Imaginile S5P D1–D9 din asset-uri acoperă doar decadele 1 iulie – 30 septembrie: "
            "setează season.composite: dekad și sezonul 07-01 … 09-30 sau folosește "
            "inputs.source: gee."
        )


def asset_path(config: Config, relative: str) -> str:
    return f"projects/{config.require_gee().project}/assets/{relative}"


def months_between(start: date, end: date) -> list[tuple[int, int]]:
    months: list[tuple[int, int]] = []
    year, month = start.year, start.month
    while (year, month) <= (end.year, end.month):
        months.append((year, month))
        year, month = (year + 1, 1) if month == 12 else (year, month + 1)
    return months


def month_windows(config: Config) -> list[tuple[date, date]]:
    monthly = config.season.model_copy(update={"composite": "month"})
    return config.model_copy(update={"season": monthly}).periods()


# ----------------------------------------------------------------------------- Sentinel-2


def s2_scenes(ee: Any, config: Config, start: date, end: date) -> Any:
    collections = [
        ee.ImageCollection(
            asset_path(config, S2_COLLECTION.format(month=ASSET_MONTHS[month], year=year))
        )
        for year, month in months_between(start, end)
    ]
    merged = collections[0]
    for extra in collections[1:]:
        merged = merged.merge(extra)

    def add_day_number(image: Any) -> Any:
        digits = ee.String(image.get("date")).replace("-", "", "g")
        return image.set("day_number", ee.Number.parse(digits))

    return (
        merged.map(add_day_number)
        .filter(ee.Filter.gte("day_number", int(f"{start:%Y%m%d}")))
        .filter(ee.Filter.lte("day_number", int(f"{end:%Y%m%d}")))
    )


def pad_empty(ee: Any, scenes: Any, bands: list[str]) -> Any:
    placeholder = ee.Image.constant([0] * len(bands)).rename(bands).updateMask(ee.Image.constant(0))
    return scenes.select(bands).merge(ee.ImageCollection([placeholder]))


# ----------------------------------------------------------------------------- Sentinel-1


def s1_month_image(ee: Any, config: Config, year: int, month: int) -> Any:
    orbits = (
        list(S1_ORBITS.values())
        if config.sentinel1.orbit_pass == "BOTH"
        else [S1_ORBITS[config.sentinel1.orbit_pass]]
    )
    images = [
        ee.Image(asset_path(config, S1_IMAGE.format(orbit=orbit, year=year, month=month))).select(
            list(S1_BANDS), list(S1_BANDS.values())
        )
        for orbit in orbits
    ]
    values = [name for name in S1_BANDS.values() if name != "n_obs"]
    observations = images[0].select("n_obs").unmask(0)
    n_scenes = ee.Number(images[0].get("n_scenes"))
    if len(images) == 1:
        backscatter = images[0].select(values)
    else:
        backscatter = ee.ImageCollection([image.select(values) for image in images]).mean()
        for image in images[1:]:
            observations = observations.add(image.select("n_obs").unmask(0))
            n_scenes = n_scenes.add(ee.Number(image.get("n_scenes")))
    return backscatter.addBands(observations).set("n_scenes", n_scenes)


# ----------------------------------------------------------------------------- Sentinel-5P


def s5p_label(config: Config, start: date, end: date) -> str:
    if (start, end) == (config.season.start_date, config.season.end_date):
        return S5P_SEASON_LABEL
    windows = config.periods()
    if (start, end) not in windows:
        raise ValueError(f"Fereastra {start} – {end} nu este o decadă a sezonului configurat.")
    return f"D{windows.index((start, end)) + 1}"


def s5p_image(ee: Any, config: Config, label: str) -> Any:
    year = config.season.year
    return ee.Image(asset_path(config, S5P_IMAGE.format(year=year, label=label))).select(
        ["NO2", "n_obs"]
    )
