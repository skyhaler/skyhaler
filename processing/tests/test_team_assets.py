from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
import yaml
from conftest import config_raw

from skyhaler_processing import sentinel1, sentinel2, sentinel5p, team_assets
from skyhaler_processing.config import ENV_GEE_PROJECT, Config, load_config


def _config(tmp_path: Path, source: str = "assets", **sections: dict[str, Any]) -> Config:
    raw = config_raw(source)
    for name, changes in sections.items():
        raw[name].update(changes)
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return load_config(path, dotenv_path=None)


@pytest.fixture
def config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Config:
    monkeypatch.setenv(ENV_GEE_PROJECT, "skyhaler")
    return _config(tmp_path)


# ------------------------------------------------------------------------------ config


def test_real_config_selects_the_team_assets() -> None:
    raw = yaml.safe_load(
        (Path(__file__).resolve().parent.parent / "config.yaml").read_text(encoding="utf-8")
    )
    assert raw["inputs"]["source"] == "assets"


def test_source_defaults_to_gee_and_rejects_unknown_values(tmp_path: Path) -> None:
    raw = config_raw()
    del raw["inputs"]
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    assert load_config(path, dotenv_path=None).inputs.source == "gee"
    with pytest.raises(ValueError):
        _config(tmp_path, inputs={"source": "ftp"})


# ------------------------------------------------------------------------------ checks


@pytest.mark.parametrize("year", [2023, 2024, 2025])
def test_covered_years_are_accepted(tmp_path: Path, year: int) -> None:
    team_assets.check_season(_config(tmp_path, season={"year": year}))


def test_2026_is_rejected_because_s2_months_are_missing(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="2026"):
        team_assets.check_season(_config(tmp_path, season={"year": 2026}))


def test_season_outside_may_to_september_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="mai–septembrie"):
        team_assets.check_season(_config(tmp_path, season={"start": "04-15"}))
    with pytest.raises(ValueError, match="mai–septembrie"):
        team_assets.check_season(_config(tmp_path, season={"end": "10-15"}))


def test_s5p_assets_need_the_july_september_dekads(tmp_path: Path) -> None:
    team_assets.check_s5p_season(_config(tmp_path))
    with pytest.raises(ValueError, match="D1–D9"):
        team_assets.check_s5p_season(_config(tmp_path, season={"composite": "month"}))
    with pytest.raises(ValueError, match="D1–D9"):
        team_assets.check_s5p_season(_config(tmp_path, season={"start": "06-01"}))


def test_months_between_crosses_month_and_year_boundaries() -> None:
    assert team_assets.months_between(date(2025, 7, 11), date(2025, 7, 20)) == [(2025, 7)]
    assert team_assets.months_between(date(2025, 7, 1), date(2025, 9, 30)) == [
        (2025, 7),
        (2025, 8),
        (2025, 9),
    ]
    assert team_assets.months_between(date(2024, 12, 20), date(2025, 1, 5)) == [
        (2024, 12),
        (2025, 1),
    ]


def test_month_windows_ignore_the_dekad_setting(config: Config) -> None:
    assert config.season.composite == "dekad"
    assert team_assets.month_windows(config) == [
        (date(2025, 7, 1), date(2025, 7, 31)),
        (date(2025, 8, 1), date(2025, 8, 31)),
        (date(2025, 9, 1), date(2025, 9, 30)),
    ]
    assert config.season.composite == "dekad"  # the config itself is untouched


# ------------------------------------------------------------------------- Sentinel-2


def test_s2_scenes_merge_the_month_collections_and_filter_by_date(config: Config) -> None:
    ee = MagicMock()
    team_assets.s2_scenes(ee, config, date(2025, 7, 1), date(2025, 8, 10))

    assert [c.args[0] for c in ee.ImageCollection.call_args_list] == [
        "projects/skyhaler/assets/S2_Bucuresti_iulie_2025",
        "projects/skyhaler/assets/S2_Bucuresti_august_2025",
    ]
    ee.ImageCollection.return_value.merge.assert_called_once()
    ee.Filter.gte.assert_called_once_with("day_number", 20250701)
    ee.Filter.lte.assert_called_once_with("day_number", 20250810)


def test_s2_composite_uses_the_assets_and_drops_the_cloud_score_metadata(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    scenes = MagicMock()
    monkeypatch.setattr(team_assets, "s2_scenes", lambda *args: scenes)
    monkeypatch.setattr(team_assets, "pad_empty", lambda ee, collection, bands: collection)
    gee_mask = MagicMock(side_effect=AssertionError("Cloud Score+ must not be used"))
    monkeypatch.setattr(sentinel2, "cloud_masked_collection", gee_mask)

    sentinel2.build_composite(MagicMock(), config, MagicMock(), date(2025, 7, 1), date(2025, 7, 10))

    scenes.select.assert_any_call(sentinel2.REFLECTANCE_BANDS)
    scenes.select.assert_any_call("B4")
    scenes.select.return_value.median.return_value.divide.assert_called_once_with(10_000)


def test_s2_plan_is_checked_and_still_dekadal(tmp_path: Path) -> None:
    plan = sentinel2.planned_exports(_config(tmp_path))
    assert len(plan) == 9 and plan[0][2] == "s2_2025_dekad_0701_0710"
    with pytest.raises(ValueError, match="2026"):
        sentinel2.planned_exports(_config(tmp_path, season={"year": 2026}))


def test_pad_empty_adds_a_masked_placeholder_with_every_band() -> None:
    ee = MagicMock()
    scenes = MagicMock()
    bands = ["B4", "B8"]

    padded = team_assets.pad_empty(ee, scenes, bands)

    assert ee.Image.constant.call_args_list[0].args == ([0, 0],)  # one zero per band
    assert ee.Image.constant.call_args_list[1].args == (0,)  # the all-zero mask
    values = ee.Image.constant.return_value.rename
    values.assert_called_once_with(bands)
    placeholder = values.return_value.updateMask.return_value
    ee.ImageCollection.assert_called_once_with([placeholder])
    scenes.select.assert_called_once_with(bands)
    scenes.select.return_value.merge.assert_called_once_with(ee.ImageCollection.return_value)
    assert padded is scenes.select.return_value.merge.return_value


def test_s2_composite_pads_an_empty_window_and_counts_only_real_scenes(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    scenes = MagicMock()
    padded = MagicMock()
    monkeypatch.setattr(team_assets, "s2_scenes", lambda *args: scenes)
    monkeypatch.setattr(team_assets, "pad_empty", lambda ee, collection, bands: padded)

    sentinel2.build_composite(MagicMock(), config, MagicMock(), date(2025, 9, 1), date(2025, 9, 10))

    padded.select.assert_any_call("B4")  # the counter and the median read the padded collection
    scenes.size.assert_called_once()  # n_scenes comes from the real scenes only


# ------------------------------------------------------------------------- Sentinel-1


def test_s1_plan_is_monthly_in_assets_mode_and_dekadal_otherwise(tmp_path: Path) -> None:
    assets = sentinel1.planned_exports(_config(tmp_path))
    assert [name for _, _, name in assets] == [
        "s1_2025_month_0701_0731",
        "s1_2025_month_0801_0831",
        "s1_2025_month_0901_0930",
    ]
    gee = sentinel1.planned_exports(_config(tmp_path, source="gee"))
    assert len(gee) == 9 and gee[0][2] == "s1_2025_dekad_0701_0710"


def test_s1_month_image_reads_the_lunar_asset_for_the_configured_pass(config: Config) -> None:
    ee = MagicMock()
    team_assets.s1_month_image(ee, config, 2025, 7)  # default pass: DESCENDING
    ee.Image.assert_called_once_with(
        "projects/skyhaler/assets/S1_Bucuresti_DESC_lunar/S1_DESC_Buc_lunar_202507"
    )
    ee.Image.return_value.select.assert_called_once_with(
        ["VV_dB", "VH_dB", "VHVV_dB", "n"], ["VV", "VH", "VH_VV", "n_obs"]
    )


def test_s1_month_image_averages_both_passes_and_adds_the_counts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_GEE_PROJECT, "skyhaler")
    config = _config(tmp_path, sentinel1={"orbit_pass": "BOTH"})
    ee = MagicMock()
    team_assets.s1_month_image(ee, config, 2025, 8)
    assert [c.args[0] for c in ee.Image.call_args_list] == [
        "projects/skyhaler/assets/S1_Bucuresti_ASC_lunar/S1_ASC_Buc_lunar_202508",
        "projects/skyhaler/assets/S1_Bucuresti_DESC_lunar/S1_DESC_Buc_lunar_202508",
    ]
    ee.ImageCollection.return_value.mean.assert_called_once()


def test_s1_composite_has_the_same_bands_as_the_gee_path(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    month = MagicMock()
    monkeypatch.setattr(team_assets, "s1_month_image", lambda *args: month)
    ee = MagicMock()
    aoi = MagicMock()

    sentinel1.build_composite(ee, config, aoi, date(2025, 7, 1), date(2025, 7, 31))

    month.select.assert_called_once_with(["VV", "VH", "VH_VV", "n_obs"])
    final = month.select.return_value.toFloat.return_value.clip
    final.assert_called_once_with(aoi)
    properties = final.return_value.set.call_args.args[0]
    assert properties["composite"] == "month" and properties["source"] == "assets"
    assert properties["period_start"] == "2025-07-01"
    assert properties["period_end"] == "2025-07-31"


def test_s1_assets_reject_polarisations_they_do_not_hold(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_GEE_PROJECT, "skyhaler")
    config = _config(tmp_path, sentinel1={"polarisations": ["VV", "HH"]})
    with pytest.raises(ValueError, match="HH"):
        sentinel1.build_composite(
            MagicMock(), config, MagicMock(), date(2025, 7, 1), date(2025, 7, 31)
        )


# ------------------------------------------------------------------------- Sentinel-5P


def test_s5p_label_maps_windows_to_the_asset_images(config: Config) -> None:
    assert team_assets.s5p_label(config, date(2025, 7, 1), date(2025, 9, 30)) == "sezon"
    assert team_assets.s5p_label(config, date(2025, 7, 1), date(2025, 7, 10)) == "D1"
    assert team_assets.s5p_label(config, date(2025, 8, 11), date(2025, 8, 20)) == "D5"
    assert team_assets.s5p_label(config, date(2025, 9, 21), date(2025, 9, 30)) == "D9"
    with pytest.raises(ValueError, match="nu este o decadă"):
        team_assets.s5p_label(config, date(2025, 7, 2), date(2025, 7, 9))


def test_s5p_image_reads_value_and_count_bands(config: Config) -> None:
    ee = MagicMock()
    team_assets.s5p_image(ee, config, "D3")
    ee.Image.assert_called_once_with(
        "projects/skyhaler/assets/S5P_NO2_Bucuresti_2025/S5P_NO2_2025_D3"
    )
    ee.Image.return_value.select.assert_called_once_with(["NO2", "n_obs"])


def test_s5p_composite_normalises_the_asset_values(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    image = MagicMock()
    monkeypatch.setattr(team_assets, "s5p_image", lambda ee, cfg, label: image)
    low, high = MagicMock(), MagicMock()
    monkeypatch.setattr(sentinel5p, "percentile_bounds", lambda *args: (low, high))
    gee_collection = MagicMock(side_effect=AssertionError("public collection must not be read"))
    monkeypatch.setattr(sentinel5p, "no2_collection", gee_collection)
    ee, region = MagicMock(), MagicMock()

    sentinel5p.build_composite(ee, config, region, date(2025, 7, 1), date(2025, 7, 10))

    image.select.assert_any_call("NO2")
    image.select.assert_any_call("n_obs")
    high.subtract.assert_called_once_with(low)
    clamp = image.select.return_value.subtract.return_value.divide.return_value.clamp
    clamp.assert_called_once_with(0, 1)


def test_s5p_percentiles_come_from_the_season_asset(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    labels: list[str] = []

    def fake_image(ee: Any, cfg: Config, label: str) -> Any:
        labels.append(label)
        return MagicMock()

    monkeypatch.setattr(team_assets, "s5p_image", fake_image)
    monkeypatch.setattr(sentinel5p, "aoi_geometry", lambda ee, cfg: "study-area")
    sentinel5p.percentile_bounds(MagicMock(), config, MagicMock())
    assert labels == ["sezon"]


def test_s5p_plan_is_checked(tmp_path: Path) -> None:
    assert len(sentinel5p.planned_exports(_config(tmp_path))) == 10
    with pytest.raises(ValueError, match="D1–D9"):
        sentinel5p.planned_exports(_config(tmp_path, season={"composite": "month"}))
