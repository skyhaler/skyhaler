import importlib.util
from datetime import date
from pathlib import Path
from types import ModuleType

import pytest

np = pytest.importorskip("numpy")

from skyhaler_processing import ambrosia_rules as rules  # noqa: E402
from skyhaler_processing import sentinel2  # noqa: E402
from skyhaler_processing.config import load_config  # noqa: E402
from skyhaler_processing.grid import NODATA  # noqa: E402

SCRIPTS = Path(__file__).resolve().parent.parent / "scripts"

# A vacant, never mown herb patch: green late in the season, dry land, not bare, moist enough,
# low cross-polarised backscatter that stays steady over the season.
RUDERAL = {
    "ndvi": 0.6,
    "mndwi": -0.3,
    "bsi": -0.2,
    "ndmi": 0.25,
    "vh_db": -17.0,
    "vh_range_db": 0.5,
}


def _score(**overrides: float) -> float:
    values = {**RUDERAL, **overrides}
    out = rules.ambrosia_score(
        np.array([values["ndvi"]]),
        np.array([values["mndwi"]]),
        np.array([values["bsi"]]),
        ndmi=np.array([values["ndmi"]]),
        vh_db=np.array([values["vh_db"]]),
        vh_range_db=np.array([values["vh_range_db"]]),
    )
    return float(out[0])


def test_ramp_clips_and_validates() -> None:
    assert rules.ramp([0.0, 0.5, 1.0, 2.0], 0.0, 1.0).tolist() == [0.0, 0.5, 1.0, 1.0]
    with pytest.raises(ValueError, match="low < high"):
        rules.ramp(0.5, 1.0, 1.0)


def test_clean_turns_fill_and_non_finite_values_into_nan() -> None:
    out = rules.clean(np.array([0.3, NODATA, np.nan, np.inf]))
    assert out[0] == 0.3
    assert np.isnan(out[1:]).all()


def test_ruderal_vegetation_scores_high() -> None:
    assert _score() > 0.9


@pytest.mark.parametrize(
    "overrides",
    [
        {"ndvi": 0.95},  # dense canopy: forest
        {"ndvi": 0.1},  # bare ground
        {"mndwi": 0.3},  # open water
        {"bsi": 0.2},  # bare soil / built-up
        {"vh_db": -8.0},  # trees or buildings
        {"vh_range_db": 5.0},  # backscatter jumps between composites: mown
    ],
)
def test_other_land_cover_scores_zero(overrides: dict[str, float]) -> None:
    assert _score(**overrides) == 0.0


def test_dry_canopy_scores_lower_than_moist_canopy() -> None:
    assert 0.0 < _score(ndmi=-0.1) < _score(ndmi=0.25)


def test_missing_optional_inputs_skip_their_rule() -> None:
    ndvi, mndwi, bsi = np.array([0.6]), np.array([-0.3]), np.array([-0.2])
    without = rules.ambrosia_score(ndvi, mndwi, bsi)
    with_nan = rules.ambrosia_score(
        ndvi,
        mndwi,
        bsi,
        ndmi=np.array([np.nan]),
        vh_db=np.array([NODATA]),
        vh_range_db=np.array([np.nan]),
    )
    assert without[0] == pytest.approx(1.0)
    assert with_nan[0] == pytest.approx(without[0])


def test_invalid_required_inputs_give_nodata_and_output_is_float32() -> None:
    ndvi = np.array([0.6, NODATA, np.nan])
    out = rules.ambrosia_score(ndvi, np.full(3, -0.3), np.full(3, -0.2))
    assert out.dtype == np.float32
    assert out[0] > 0.0
    assert (out[1:] == NODATA).all()


def test_weight_scales_the_score_and_is_validated() -> None:
    args = (np.array([0.6]), np.array([-0.3]), np.array([-0.2]))
    full = rules.ambrosia_score(*args, weight=1.0)[0]
    half = rules.ambrosia_score(*args, weight=0.5)[0]
    assert half == pytest.approx(full / 2)
    with pytest.raises(ValueError, match="weight"):
        rules.ambrosia_score(*args, weight=1.5)


def test_season_weight_follows_the_ragweed_season() -> None:
    early_july = rules.season_weight(date(2025, 7, 1), date(2025, 7, 10))
    mid_august = rules.season_weight(date(2025, 8, 11), date(2025, 8, 20))
    early_sept = rules.season_weight(date(2025, 9, 1), date(2025, 9, 10))
    late_sept = rules.season_weight(date(2025, 9, 21), date(2025, 9, 30))
    assert early_july < 0.4
    assert mid_august == pytest.approx(1.0)
    assert early_sept == pytest.approx(1.0)
    assert early_july < late_sept < early_sept
    assert 0.0 <= rules.season_weight(date(2025, 12, 1), date(2025, 12, 31)) <= 1.0


def test_late_season_starts_in_august() -> None:
    assert not rules.is_late_season(date(2025, 7, 21))
    assert rules.is_late_season(date(2025, 8, 1))
    assert rules.is_late_season(date(2025, 9, 21))


def test_list_s1_composites_keeps_the_year_and_the_naming(tmp_path: Path) -> None:
    for name in (
        "s1_2025_month_0701_0731.tif",
        "s1_2025_month_0801_0831.tif",
        "s1_2024_month_0801_0831.tif",
        "notes.txt",
        "s1_2025_month_0801_0831.tif.aux.xml",
    ):
        (tmp_path / name).write_bytes(b"")
    found = rules.list_s1_composites(tmp_path, 2025)
    assert [p.name for p in found] == ["s1_2025_month_0701_0731.tif", "s1_2025_month_0801_0831.tif"]


# ------------------------------------------------------------------------------- GeoTIFF I/O

SHAPE = (2, 2)


def _write_composite(
    path: Path, bands: dict[str, "np.ndarray"], origin_x: float = 420000.0
) -> None:
    rasterio = pytest.importorskip("rasterio")
    from rasterio.transform import from_origin

    first = next(iter(bands.values()))
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        width=first.shape[1],
        height=first.shape[0],
        count=len(bands),
        dtype="float32",
        crs="EPSG:32635",
        transform=from_origin(origin_x, 4925000.0, 10.0, 10.0),
    ) as dst:
        for index, (name, values) in enumerate(bands.items(), start=1):
            dst.write(values.astype("float32"), index)
            dst.set_band_description(index, name)


def _s2_bands(ndvi: "np.ndarray") -> dict[str, "np.ndarray"]:
    return {
        "NDVI": ndvi,
        "NDMI": np.full(SHAPE, 0.25),
        "MNDWI": np.full(SHAPE, -0.3),
        "BSI": np.full(SHAPE, -0.2),
    }


def _season_files(tmp_path: Path) -> list[tuple[date, date, Path]]:
    windows = [
        (date(2025, 7, 1), date(2025, 7, 10), np.array([[0.1, 0.1], [0.1, 0.1]])),
        (date(2025, 8, 11), date(2025, 8, 20), np.array([[0.6, 0.95], [0.1, NODATA]])),
        (date(2025, 9, 1), date(2025, 9, 10), np.array([[0.6, 0.95], [0.1, NODATA]])),
    ]
    files = []
    for start, end, ndvi in windows:
        path = tmp_path / f"s2_{start:%m%d}.tif"
        _write_composite(path, _s2_bands(ndvi))
        files.append((start, end, path))
    return files


def _s1_files(tmp_path: Path, vh_july: float, vh_august: float) -> list[Path]:
    paths = []
    for name, vh in (
        ("s1_2025_month_0701_0731.tif", vh_july),
        ("s1_2025_month_0801_0831.tif", vh_august),
    ):
        path = tmp_path / name
        _write_composite(path, {"VV": np.full(SHAPE, -10.0), "VH": np.full(SHAPE, vh)})
        paths.append(path)
    return paths


def test_compute_season_writes_a_score_raster_per_window(tmp_path: Path) -> None:
    rasterio = pytest.importorskip("rasterio")
    out = tmp_path / "out"
    s2_files = _season_files(tmp_path)
    s1_files = _s1_files(tmp_path, vh_july=-17.0, vh_august=-17.0)

    stats = rules.compute_season(s2_files, s1_files, out)

    assert stats["late_windows"] == 2
    assert stats["s1_composites"] == 2
    assert stats["valid_share"] == pytest.approx(0.75)
    assert [label for label, _, _ in stats["windows"]] == [
        "2025-07-01_2025-07-10",
        "2025-08-11_2025-08-20",
        "2025-09-01_2025-09-10",
    ]
    with rasterio.open(out / "2025-08-11_2025-08-20" / "score.tif") as ds:
        august = ds.read(1)
        assert ds.nodata == NODATA
        assert ds.crs.to_string() == "EPSG:32635"
        assert ds.descriptions == ("ambrosia_score",)
        assert ds.tags()["RULES_VERSION"] == rules.RULES_VERSION
    with rasterio.open(out / "2025-07-01_2025-07-10" / "score.tif") as ds:
        july = ds.read(1)
    assert august[0, 0] > 0.9  # green late in the season, steady VH, peak of the season
    assert august[0, 1] == 0.0  # dense canopy
    assert august[1, 0] == 0.0  # bare ground
    assert august[1, 1] == NODATA  # no valid late-season NDVI
    assert july[1, 1] == NODATA
    # The early-July window shares the source map but has a small season weight.
    assert 0.0 < july[0, 0] < 0.4 * august[0, 0]


def test_the_source_map_uses_late_season_ndvi_not_the_july_one(tmp_path: Path) -> None:
    pytest.importorskip("rasterio")
    stats = rules.compute_season(_season_files(tmp_path), [], tmp_path / "out")
    # July NDVI is 0.1 everywhere; only the late windows decide the score of the first cell.
    assert stats["positive_share"] > 0.0


def test_a_mowing_signal_in_sentinel_1_removes_the_score(tmp_path: Path) -> None:
    rasterio = pytest.importorskip("rasterio")
    s2_files = _season_files(tmp_path)
    steady = rules.compute_season(s2_files, _s1_files(tmp_path, -17.0, -17.0), tmp_path / "steady")
    mown = rules.compute_season(s2_files, _s1_files(tmp_path, -17.0, -12.5), tmp_path / "mown")
    assert steady["positive_share"] > 0.0
    assert mown["positive_share"] == 0.0
    with rasterio.open(mown["windows"][1][2]) as ds:
        assert ds.read(1)[0, 0] == 0.0


def test_one_sentinel_1_composite_cannot_show_mowing(tmp_path: Path) -> None:
    s2_files = _season_files(tmp_path)
    one = _s1_files(tmp_path, -17.0, -17.0)[:1]
    assert rules.compute_season(s2_files, one, tmp_path / "out")["positive_share"] > 0.0


def test_compute_season_falls_back_to_the_band_order_without_descriptions(
    tmp_path: Path,
) -> None:
    rasterio = pytest.importorskip("rasterio")
    files = _season_files(tmp_path)
    for _, _, path in files:
        with rasterio.open(path, "r+") as ds:  # drop the descriptions, as some exports do
            ds.descriptions = (None,) * ds.count
    order = ["NDVI", "NDMI", "MNDWI", "BSI"]
    stats = rules.compute_season(files, [], tmp_path / "out", s2_order=order)
    assert stats["valid_share"] == pytest.approx(0.75)


def test_compute_season_rejects_a_different_grid(tmp_path: Path) -> None:
    pytest.importorskip("rasterio")
    s2_files = _season_files(tmp_path)
    other = tmp_path / "s1_2025_month_0801_0831.tif"
    _write_composite(other, {"VH": np.full(SHAPE, -17.0)}, origin_x=430000.0)
    with pytest.raises(ValueError, match="aceeași grilă"):
        rules.compute_season(s2_files, [other], tmp_path / "out")


def test_compute_season_names_the_missing_band(tmp_path: Path) -> None:
    pytest.importorskip("rasterio")
    path = tmp_path / "s2.tif"
    bands = _s2_bands(np.full(SHAPE, 0.6))
    del bands["BSI"]
    _write_composite(path, bands)
    with pytest.raises(ValueError, match="BSI"):
        rules.compute_season([(date(2025, 8, 11), date(2025, 8, 20), path)], [], tmp_path / "out")


def test_compute_season_needs_at_least_one_composite(tmp_path: Path) -> None:
    pytest.importorskip("rasterio")
    with pytest.raises(ValueError, match="Sentinel-2"):
        rules.compute_season([], [], tmp_path / "out")


# ------------------------------------------------------------------------------------ script


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "compute_ambrosia_score", SCRIPTS / "compute_ambrosia_score.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_script_dry_run_lists_windows_and_reports_missing_files(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    script = _load_script()
    config = load_config()
    start, end = config.periods()[0]
    name = sentinel2.composite_name(start, end, config.season.composite)
    (tmp_path / f"{name}.tif").write_bytes(b"")
    assert script.main(["--s2-dir", str(tmp_path), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert "greutate de sezon" in out
    assert "lipsește" in out
    assert "fără Sentinel-1" in out


def test_script_returns_error_when_nothing_to_do(tmp_path: Path) -> None:
    script = _load_script()
    assert script.main(["--s2-dir", str(tmp_path), "--dry-run"]) == 1
