from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from skyhaler_processing.config import (
    DEFAULT_CONFIG_PATH,
    ENV_GEE_PROJECT,
    ENV_GEE_SERVICE_ACCOUNT_KEY,
    ENV_VHR_SOURCE_DIR,
    Config,
    GeeConfigError,
    load_config,
)


@pytest.fixture(autouse=True)
def _clean_gee_env(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_GEE_PROJECT, raising=False)
    monkeypatch.delenv(ENV_GEE_SERVICE_ACCOUNT_KEY, raising=False)
    monkeypatch.delenv(ENV_VHR_SOURCE_DIR, raising=False)


@pytest.fixture
def base_raw() -> dict[str, Any]:
    with DEFAULT_CONFIG_PATH.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


def _load_modified(tmp_path: Path, raw: dict[str, Any]) -> Config:
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return load_config(path, dotenv_path=None)


def test_real_config_loads() -> None:
    config = load_config(dotenv_path=None)
    assert config.aoi.file.is_file()
    assert config.crs.storage == "EPSG:4326"
    assert config.crs.metric == "EPSG:32635"
    assert config.risk.thresholds == (0.1902, 0.6400)
    assert config.risk.thresholds_calibrated_for == "multiplicative_amplifier"
    assert config.risk.thresholds_model == "rf-v2"
    assert config.sentinel1.polarisations == ["VV", "VH"]


def test_load_is_independent_of_cwd(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert load_config(dotenv_path=None).aoi.file.is_file()


def _assert_contiguous(periods: list[tuple[date, date]]) -> None:
    for start, end in periods:
        assert start <= end
    for (_, prev_end), (next_start, _) in zip(periods, periods[1:]):
        assert (next_start - prev_end).days == 1


def test_default_periods_are_dekads() -> None:
    config = load_config(DEFAULT_CONFIG_PATH, dotenv_path=None)  # the real config.yaml
    periods = config.periods()
    assert config.season.composite == "dekad"
    assert len(periods) == 9
    assert config.season.year == 2023
    assert periods[0] == (date(2023, 7, 1), date(2023, 7, 10))
    assert periods[2] == (date(2023, 7, 21), date(2023, 7, 31))
    assert periods[-1] == (date(2023, 9, 21), date(2023, 9, 30))
    _assert_contiguous(periods)


def test_periods_cover_season_without_gaps_or_overlaps() -> None:
    config = load_config(dotenv_path=None)
    periods = config.periods()
    assert periods[0][0] == config.season.start_date
    assert periods[-1][1] == config.season.end_date
    _assert_contiguous(periods)
    total_days = sum((end - start).days + 1 for start, end in periods)
    assert total_days == (config.season.end_date - config.season.start_date).days + 1


def test_dekads_clipped_to_season(tmp_path: Path, base_raw: dict[str, Any]) -> None:
    base_raw["season"].update({"year": 2024, "start": "02-15", "end": "03-05"})
    periods = _load_modified(tmp_path, base_raw).periods()
    assert periods == [
        (date(2024, 2, 15), date(2024, 2, 20)),
        (date(2024, 2, 21), date(2024, 2, 29)),
        (date(2024, 3, 1), date(2024, 3, 5)),
    ]


def test_monthly_periods(tmp_path: Path, base_raw: dict[str, Any]) -> None:
    base_raw["season"]["composite"] = "month"
    periods = _load_modified(tmp_path, base_raw).periods()
    assert periods == [
        (date(2023, 7, 1), date(2023, 7, 31)),
        (date(2023, 8, 1), date(2023, 8, 31)),
        (date(2023, 9, 1), date(2023, 9, 30)),
    ]


def test_aoi_geojson_is_bucharest_polygon() -> None:
    geojson = load_config(dotenv_path=None).aoi_geojson()
    assert geojson["type"] == "FeatureCollection"
    assert len(geojson["features"]) == 1
    assert geojson["features"][0]["geometry"]["type"] in {"Polygon", "MultiPolygon"}


def test_reversed_season_fails(tmp_path: Path, base_raw: dict[str, Any]) -> None:
    base_raw["season"]["start"], base_raw["season"]["end"] = "09-30", "07-01"
    with pytest.raises(ValidationError, match="before season end"):
        _load_modified(tmp_path, base_raw)


def test_invalid_season_date_fails(tmp_path: Path, base_raw: dict[str, Any]) -> None:
    base_raw["season"]["end"] = "02-30"
    with pytest.raises(ValidationError, match="not a valid date"):
        _load_modified(tmp_path, base_raw)


@pytest.mark.parametrize("composite", ["week", 10, None])
def test_invalid_composite_fails(
    tmp_path: Path, base_raw: dict[str, Any], composite: object
) -> None:
    base_raw["season"]["composite"] = composite
    with pytest.raises(ValidationError):
        _load_modified(tmp_path, base_raw)


def test_negative_k_fails(tmp_path: Path, base_raw: dict[str, Any]) -> None:
    base_raw["risk"]["k"] = -0.1
    with pytest.raises(ValidationError):
        _load_modified(tmp_path, base_raw)


@pytest.mark.parametrize("thresholds", [[0.66, 0.33], [0.5, 0.5]])
def test_unsorted_thresholds_fail(
    tmp_path: Path, base_raw: dict[str, Any], thresholds: list[float]
) -> None:
    base_raw["risk"]["thresholds"] = thresholds
    with pytest.raises(ValidationError, match="strictly increasing"):
        _load_modified(tmp_path, base_raw)


@pytest.mark.parametrize("thresholds", [[0.0, 0.5], [0.5, 1.5]])
def test_thresholds_outside_risk_range_fail(
    tmp_path: Path, base_raw: dict[str, Any], thresholds: list[float]
) -> None:
    base_raw["risk"]["thresholds"] = thresholds
    with pytest.raises(ValidationError, match=r"inside \(0, 1\.5\)"):
        _load_modified(tmp_path, base_raw)


def test_thresholds_above_one_allowed_within_risk_range(
    tmp_path: Path, base_raw: dict[str, Any]
) -> None:
    # risk = score * (1 + k * no2_norm) is in [0, 1 + k], so breaks may exceed 1.
    base_raw["risk"]["thresholds"] = [0.5, 1.2]
    config = _load_modified(tmp_path, base_raw)
    assert config.risk.thresholds == (0.5, 1.2)


def test_qa_min_out_of_range_fails(tmp_path: Path, base_raw: dict[str, Any]) -> None:
    base_raw["sentinel5p"]["qa_min"] = 1.5
    with pytest.raises(ValidationError):
        _load_modified(tmp_path, base_raw)


@pytest.mark.parametrize("percentiles", [[95, 5], [-1, 95], [5, 101]])
def test_bad_percentiles_fail(
    tmp_path: Path, base_raw: dict[str, Any], percentiles: list[float]
) -> None:
    base_raw["sentinel5p"]["normalise_percentiles"] = percentiles
    with pytest.raises(ValidationError):
        _load_modified(tmp_path, base_raw)


@pytest.mark.parametrize("crs", ["4326", "EPSG:", "epsg:4326", "EPSG:43a6"])
def test_bad_crs_fails(tmp_path: Path, base_raw: dict[str, Any], crs: str) -> None:
    base_raw["crs"]["metric"] = crs
    with pytest.raises(ValidationError):
        _load_modified(tmp_path, base_raw)


def test_missing_aoi_file_fails(tmp_path: Path, base_raw: dict[str, Any]) -> None:
    base_raw["aoi"]["file"] = str(tmp_path / "does_not_exist.geojson")
    with pytest.raises(ValidationError, match="AOI file not found"):
        _load_modified(tmp_path, base_raw)


def test_unknown_key_fails(tmp_path: Path, base_raw: dict[str, Any]) -> None:
    base_raw["risk"]["kk"] = 1.0
    with pytest.raises(ValidationError):
        _load_modified(tmp_path, base_raw)


def test_gee_in_yaml_is_rejected(tmp_path: Path, base_raw: dict[str, Any]) -> None:
    base_raw["gee"] = {"project": "should-not-be-here"}
    with pytest.raises(ValueError, match="environment"):
        _load_modified(tmp_path, base_raw)


def test_missing_config_file_fails(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        load_config(tmp_path / "missing.yaml", dotenv_path=None)


def test_gee_optional_at_load_time() -> None:
    config = load_config(dotenv_path=None)
    assert config.gee.project is None
    assert config.gee.service_account_key is None


def test_require_gee_raises_when_project_missing() -> None:
    config = load_config(dotenv_path=None)
    with pytest.raises(GeeConfigError, match=ENV_GEE_PROJECT):
        config.require_gee()


def test_require_gee_raises_when_only_key_set(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = tmp_path / "key.json"
    key.write_text("{}", encoding="utf-8")
    monkeypatch.setenv(ENV_GEE_SERVICE_ACCOUNT_KEY, str(key))
    with pytest.raises(GeeConfigError, match=ENV_GEE_PROJECT):
        load_config(dotenv_path=None).require_gee()


def test_require_gee_project_only_uses_personal_auth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv(ENV_GEE_PROJECT, "test-project")
    gee = load_config(dotenv_path=None).require_gee()
    assert gee.project == "test-project"
    assert gee.service_account_key is None


def test_require_gee_raises_when_key_file_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv(ENV_GEE_PROJECT, "test-project")
    monkeypatch.setenv(ENV_GEE_SERVICE_ACCOUNT_KEY, str(tmp_path / "missing.json"))
    with pytest.raises(GeeConfigError, match="missing file"):
        load_config(dotenv_path=None).require_gee()


def test_require_gee_returns_credentials(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    key = tmp_path / "key.json"
    key.write_text("{}", encoding="utf-8")
    monkeypatch.setenv(ENV_GEE_PROJECT, "test-project")
    monkeypatch.setenv(ENV_GEE_SERVICE_ACCOUNT_KEY, str(key))
    gee = load_config(dotenv_path=None).require_gee()
    assert gee.project == "test-project"
    assert gee.service_account_key == key


def test_env_values_loaded_from_dotenv(tmp_path: Path) -> None:
    dotenv = tmp_path / ".env"
    dotenv.write_text(f"{ENV_GEE_PROJECT}=from-dotenv\n", encoding="utf-8")
    config = load_config(dotenv_path=dotenv)
    assert config.gee.project == "from-dotenv"


def test_vhr_section_resolves_folders_under_data() -> None:
    vhr = load_config(dotenv_path=None).require_vhr()
    data_dir = DEFAULT_CONFIG_PATH.parent.parent / "data"
    assert vhr.source_dir == (data_dir / "vhr" / "raw").resolve()
    assert vhr.output_dir == (data_dir / "vhr" / "cog").resolve()
    assert vhr.sensors == ["KOMPSAT3A", "PLEIADESNEO", "SPOT7"]
    assert vhr.mask_outside_aoi is True
    assert vhr.resolution_m == {"PLEIADESNEO": 0.3}


def test_vhr_section_is_optional_but_required_by_vhr_scripts(
    tmp_path: Path, base_raw: dict[str, Any]
) -> None:
    del base_raw["vhr"]
    config = _load_modified(tmp_path, base_raw)
    assert config.vhr is None
    with pytest.raises(ValueError, match="vhr"):
        config.require_vhr()


@pytest.mark.parametrize(
    "change",
    [
        {"sensors": []},
        {"sensors": ["kompsat3a"]},
        {"resampling": "average"},
        {"blocksize": 100},
        {"output_dir": "../data/vhr/raw"},
        {"resolution_m": {"LANDSAT9": 30}},
        {"resolution_m": {"PLEIADESNEO": 0}},
    ],
)
def test_invalid_vhr_values_rejected(
    tmp_path: Path, base_raw: dict[str, Any], change: dict[str, Any]
) -> None:
    base_raw["vhr"].update(change)
    with pytest.raises(ValidationError):
        _load_modified(tmp_path, base_raw)


def test_vhr_source_dir_from_environment(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    drive = tmp_path / "My Drive" / "vizual"
    monkeypatch.setenv(ENV_VHR_SOURCE_DIR, str(drive))
    vhr = load_config(dotenv_path=None).require_vhr()
    assert vhr.source_dir == drive.resolve()
    assert vhr.output_dir.name == "cog"  # outputs stay local, under data/
