import importlib.util
from datetime import date
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import pytest
import yaml
from conftest import config_raw
from pydantic import ValidationError

from skyhaler_processing import sentinel5p
from skyhaler_processing.config import Config, load_config
from skyhaler_processing.grid import grid_from_degrees

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"


def _load_script(name: str) -> Any:
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def config() -> Config:
    return load_config(dotenv_path=None)


def _with_s5p(tmp_path: Path, **changes: Any) -> Config:
    raw = config_raw()
    raw["sentinel5p"].update(changes)
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return load_config(path, dotenv_path=None)


# ------------------------------------------------------------------------------ config


def test_real_config_has_sentinel5p_margin(config: Config) -> None:
    assert config.sentinel5p.buffer_m >= 0
    assert config.sentinel5p.qa_min == 0.75


def test_negative_margin_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        _with_s5p(tmp_path, buffer_m=-1)


def test_qa_min_above_what_the_collection_offers_is_rejected(tmp_path: Path) -> None:
    config = _with_s5p(tmp_path, qa_min=0.9)
    with pytest.raises(ValueError, match="nu poate fi respectat"):
        sentinel5p.planned_exports(config)


def test_qa_min_below_the_ingestion_filter_is_accepted(tmp_path: Path) -> None:
    config = _with_s5p(tmp_path, qa_min=0.5)
    assert len(sentinel5p.planned_exports(config)) == 10


# ------------------------------------------------------------------------------- plan


def test_plan_is_season_first_then_every_dekad(config: Config) -> None:
    plan = sentinel5p.planned_exports(config)
    assert len(plan) == 10
    assert plan[0] == (date(2025, 7, 1), date(2025, 9, 30), "s5p_2025_season_0701_0930")
    assert plan[1][2] == "s5p_2025_dekad_0701_0710"
    assert plan[-1][2] == "s5p_2025_dekad_0921_0930"


def test_month_composites_give_four_layers(tmp_path: Path) -> None:
    raw = config_raw()
    raw["season"]["composite"] = "month"
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    plan = sentinel5p.planned_exports(load_config(path, dotenv_path=None))
    assert [name for _, _, name in plan] == [
        "s5p_2025_season_0701_0930",
        "s5p_2025_month_0701_0731",
        "s5p_2025_month_0801_0831",
        "s5p_2025_month_0901_0930",
    ]


# -------------------------------------------------------------------------------- grid


def test_degree_grid_snaps_to_the_native_graticule() -> None:
    area = {
        "type": "Polygon",
        "coordinates": [[[25.934, 44.351], [26.261, 44.351], [26.261, 44.62]]],
    }
    grid = grid_from_degrees(area, 0.01)
    assert grid.crs == "EPSG:4326"
    assert grid.transform == [0.01, 0, 25.93, 0, -0.01, 44.62]
    assert grid.width == 34  # 25.93 .. 26.27: 26.261 needs a 34th cell
    assert grid.height == 27  # 44.62 .. 44.35


def test_degree_grid_has_no_float_noise_in_the_origin() -> None:
    area = {"type": "Polygon", "coordinates": [[[25.96, 44.4], [26.0, 44.5], [26.01, 44.45]]]}
    transform = grid_from_degrees(area, 0.01).transform
    for value in transform:
        assert value == round(value, 10)


def test_native_grid_reads_the_region_once(config: Config) -> None:
    region = MagicMock()
    region.getInfo.return_value = {
        "type": "Polygon",
        "coordinates": [[[26.101, 44.431], [26.109, 44.431], [26.109, 44.439]]],
    }
    grid = sentinel5p.native_grid(MagicMock(), config, region)
    region.getInfo.assert_called_once_with()
    assert grid.crs == "EPSG:4326" and grid.width == 1 and grid.height == 1


# ------------------------------------------------------------------------- collection


def test_collection_uses_valid_pixels_only_and_inclusive_dates(config: Config) -> None:
    ee = MagicMock()
    sentinel5p.no2_collection(ee, config, MagicMock(), date(2025, 7, 1), date(2025, 7, 10))

    ee.ImageCollection.assert_called_once_with("COPERNICUS/S5P/OFFL/L3_NO2")
    filtered = ee.ImageCollection.return_value.filterBounds.return_value
    filtered.filterDate.assert_called_once_with("2025-07-01", "2025-07-11")  # end exclusive
    filtered.filterDate.return_value.select.assert_called_once_with(sentinel5p.SOURCE_BAND)


def test_no_qa_value_band_is_requested(config: Config) -> None:
    ee = MagicMock()
    sentinel5p.no2_collection(ee, config, MagicMock(), date(2025, 7, 1), date(2025, 7, 10))
    called_with = [str(call) for call in ee.mock_calls]
    assert not any("qa_value" in text for text in called_with)


def test_percentile_bounds_use_the_configured_percentiles(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(sentinel5p, "aoi_geometry", lambda ee, cfg: "study-area")
    ee = MagicMock()
    sentinel5p.percentile_bounds(ee, config, MagicMock())
    assert [c.args[0] for c in ee.Reducer.percentile.call_args_list] == [[5], [95]]
    reduce_calls = ee.Reducer  # percentile reducers were built once per bound
    assert reduce_calls.percentile.call_count == 2


# ------------------------------------------------------------------------- composite


def test_composite_has_value_normalised_and_observation_bands(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    scenes = MagicMock()
    monkeypatch.setattr(sentinel5p, "no2_collection", lambda *args: scenes)
    low, high = MagicMock(), MagicMock()
    monkeypatch.setattr(sentinel5p, "percentile_bounds", lambda *args: (low, high))
    ee = MagicMock()
    region = MagicMock()

    sentinel5p.build_composite(ee, config, region, date(2025, 7, 1), date(2025, 7, 10))

    value = scenes.mean.return_value.rename
    value.assert_called_once_with("NO2")
    # gaps are counted as 0 observations, not masked
    scenes.count.return_value.unmask.assert_called_once_with(0)
    scenes.count.return_value.unmask.return_value.rename.assert_called_once_with("n_obs")
    # (value - low) / max(high - low, tiny), clamped to 0..1
    high.subtract.assert_called_once_with(low)
    high.subtract.return_value.max.assert_called_once_with(1e-12)
    value.return_value.subtract.assert_called_once_with(low)
    value.return_value.subtract.return_value.divide.assert_called_once_with(
        high.subtract.return_value.max.return_value
    )
    clamp = value.return_value.subtract.return_value.divide.return_value.clamp
    clamp.assert_called_once_with(0, 1)
    clamp.return_value.rename.assert_called_once_with("NO2_norm")


def test_composite_metadata_marks_season_and_dekad(
    config: Config, monkeypatch: pytest.MonkeyPatch
) -> None:
    scenes = MagicMock()
    monkeypatch.setattr(sentinel5p, "no2_collection", lambda *args: scenes)
    monkeypatch.setattr(sentinel5p, "percentile_bounds", lambda *args: (MagicMock(), MagicMock()))

    def properties(start: date, end: date) -> dict[str, Any]:
        value = scenes.mean.return_value.rename.return_value
        value.addBands.reset_mock()
        sentinel5p.build_composite(MagicMock(), config, MagicMock(), start, end)
        final = value.addBands.return_value.addBands.return_value.toFloat.return_value.clip
        return final.return_value.set.call_args.args[0]

    season = properties(date(2025, 7, 1), date(2025, 9, 30))
    dekad = properties(date(2025, 7, 1), date(2025, 7, 10))
    assert season["composite"] == "season"
    assert dekad["composite"] == "dekad"
    assert dekad["qa_applied"] == 0.75
    assert dekad["percentiles"] == [5.0, 95.0]
    assert dekad["period_end"] == "2025-07-10"


# -------------------------------------------------------------------------- scripts


def test_export_dry_run_lists_the_ten_layers(capsys: pytest.CaptureFixture[str]) -> None:
    script = _load_script("export_s5p_composites")
    assert script.main(["--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "s5p_2025_season_0701_0930" in out
    assert "s5p_2025_dekad_0921_0930" in out
    assert "10 ferestre" in out
    assert "0.01°" in out and "EPSG:4326" in out
    assert "nu există bandă qa_value" in out
    assert "Dry-run" in out


def test_export_unknown_period_fails(capsys: pytest.CaptureFixture[str]) -> None:
    script = _load_script("export_s5p_composites")
    assert script.main(["--dry-run", "--period", "2025-07-02"]) == 1
    assert "Nicio fereastră" in capsys.readouterr().err


def test_layer_hooks_give_the_native_grid_and_a_margin(config: Config) -> None:
    script = _load_script("export_s5p_composites")
    assert script.LAYER.margin_m(config) == config.sentinel5p.buffer_m
    assert script.LAYER.grid is sentinel5p.native_grid


def test_s1_and_s2_layers_keep_the_10_m_grid_without_margin(config: Config) -> None:
    for name in ("export_s1_composites", "export_s2_composites"):
        layer = _load_script(name).LAYER
        assert layer.margin_m(config) == 0.0
        assert layer.grid_label(config) == "10 m"


def test_quicklook_html_is_romanian_and_credits_copernicus() -> None:
    script = _load_script("quicklook_s5p")
    rows = [
        {
            "name": "s5p_2025_dekad_0701_0710",
            "start": "2025-07-01",
            "end": "2025-07-10",
            "n_scenes": 5,
            "no2_mean": 0.0001,
            "gap_fraction": 0.0,
            "mean_obs": 4.5,
            "files": {"norm": "a<b>_norm.png", "nobs": "a_nobs.png"},
        }
    ]
    page = script.render_html(rows, 2025, (0.00008, 0.00013))
    assert 'lang="ro"' in page
    assert "a&lt;b&gt;_norm.png" in page and "a<b>_norm.png" not in page
    assert "NO₂ mediu: 100.0 µmol/m²" in page
    assert "percentila inferioară = 80.0" in page
    assert "Copernicus Sentinel-5P" in page


def test_quicklook_html_without_bounds_omits_the_scale_note() -> None:
    script = _load_script("quicklook_s5p")
    assert "percentila inferioară" not in script.render_html([], 2025, None)
