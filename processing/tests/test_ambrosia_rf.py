import json
from datetime import date

import numpy as np
import pytest

pytest.importorskip("sklearn")
rasterio = pytest.importorskip("rasterio")

from rasterio.transform import from_origin  # noqa: E402

from skyhaler_processing import ambrosia_rf as rf  # noqa: E402

X0, Y0, RES, SIZE = 400000.0, 4930000.0, 10.0, 40
S2_BANDS = ["NDVI", "NDMI", "MNDWI", "BSI", "B4", "B8", "B11"]
S1_BANDS = ["VV", "VH"]
WINDOWS = [
    (date(2023, 7, 1), date(2023, 7, 10)),
    (date(2023, 8, 21), date(2023, 8, 31)),
    (date(2023, 9, 11), date(2023, 9, 20)),
]


def _write(path, data, names):
    transform = from_origin(X0, Y0, RES, RES)
    path.parent.mkdir(parents=True, exist_ok=True)
    with rasterio.open(
        path,
        "w",
        driver="GTiff",
        height=SIZE,
        width=SIZE,
        count=len(names),
        dtype="float32",
        crs="EPSG:32635",
        transform=transform,
        nodata=rf.NODATA,
    ) as dst:
        dst.write(data.astype("float32"))
        for i, name in enumerate(names, start=1):
            dst.set_band_description(i, name)


def _ndvi(late: int, region: str, rng) -> np.ndarray:
    """Quadrants: ruderal (top-left) greens up late; lawn flat; crops dip; buildings low."""
    plane = np.zeros((SIZE, SIZE))
    h = SIZE // 2
    plane[:h, :h] = {0: 0.3, 1: 0.7, 2: 0.85}[late]  # ruderal
    plane[:h, h:] = 0.6  # lawn
    plane[h:, :h] = {0: 0.7, 1: 0.5, 2: 0.2}[late]  # crops harvested
    plane[h:, h:] = 0.1  # buildings
    return plane + rng.normal(0, 0.03, plane.shape)


S1_WINDOWS = [(date(2023, 7, 1), date(2023, 7, 31)), (date(2023, 8, 1), date(2023, 9, 30))]


@pytest.fixture
def composites(tmp_path):
    rng = np.random.default_rng(0)
    windows = []
    for i, (start, end) in enumerate(WINDOWS):
        ndvi = _ndvi(i, "", rng)
        bands = [ndvi] + [rng.normal(0.2, 0.02, ndvi.shape) for _ in S2_BANDS[1:]]
        s2 = tmp_path / "s2" / f"s2_2023_dekad_{start:%m%d}_{end:%m%d}.tif"
        _write(s2, np.stack(bands), S2_BANDS)
        windows.append(rf.WindowInput(start, end, s2))
    for start, end in S1_WINDOWS:
        s1 = tmp_path / "s1" / f"s1_2023_month_{start:%m%d}_{end:%m%d}.tif"
        _write(s1, rng.normal(-16, 1, (2, SIZE, SIZE)), S1_BANDS)
    return windows


@pytest.fixture
def spec(tmp_path, composites):
    s1 = rf.find_s1_composites(tmp_path / "s1", 2023)
    return rf.FeatureSpec(
        s2_order=tuple(S2_BANDS), s1_order=tuple(S1_BANDS), s1_composites=tuple(s1)
    )


def _box(col0, row0, col1, row1):
    x0, x1 = X0 + col0 * RES, X0 + col1 * RES
    y0, y1 = Y0 - row0 * RES, Y0 - row1 * RES
    return {
        "type": "Polygon",
        "coordinates": [[(x0, y0), (x1, y0), (x1, y1), (x0, y1), (x0, y0)]],
    }


@pytest.fixture
def polygons():
    return [
        rf.TrainingPolygon(1, "ruderal", "train", _box(2, 2, 9, 9)),
        rf.TrainingPolygon(2, "ruderal", "test", _box(11, 11, 18, 18)),
        rf.TrainingPolygon(3, "lawn", "train", _box(22, 2, 29, 9)),
        rf.TrainingPolygon(4, "lawn", "test", _box(31, 11, 38, 18)),
        rf.TrainingPolygon(5, "crops", "train", _box(2, 22, 9, 29)),
        rf.TrainingPolygon(6, "crops", "test", _box(11, 31, 18, 38)),
        rf.TrainingPolygon(7, "buildings", "train", _box(22, 22, 29, 29)),
        rf.TrainingPolygon(8, "buildings", "test", _box(31, 31, 38, 38)),
    ]


PARAMS = rf.RfParams(n_estimators=40, min_samples_leaf=2, n_jobs=1)


def test_feature_names_cover_every_window_and_band(composites, spec):
    names = rf.feature_names(composites, spec)
    assert len(names) == len(WINDOWS) * len(spec.s2_features) + len(S1_WINDOWS) * len(
        spec.s1_features
    )
    assert names[0] == "0701_0710_s2_NDVI"
    assert names[len(WINDOWS) * len(spec.s2_features)] == "0701_0731_s1_VV"
    assert len(set(names)) == len(names)


def test_subsample_mask_caps_pixels_per_polygon(composites, spec, polygons):
    grid = rf.check_same_grid(composites, spec)
    index = rf.polygon_index_raster(polygons, (grid.height, grid.width), grid.transform)
    assert (index == 0).sum() == 49  # 7 x 7 pixels
    mask = rf.subsample_mask(index, 10, seed=1)
    for i in range(len(polygons)):
        assert (mask & (index == i)).sum() == 10
    assert not mask[index < 0].any()
    assert (mask == rf.subsample_mask(index, 10, seed=1)).all()  # deterministic


def test_collect_training_data_labels_and_splits(composites, spec, polygons):
    grid = rf.check_same_grid(composites, spec)
    data = rf.collect_training_data(composites, spec, polygons, grid, PARAMS)
    assert data.X.shape == (8 * 49, 3 * 7 + 2 * 2)
    assert set(data.split) == {"train", "test"}
    assert data.y.sum() == 2 * 49  # only the two ruderal polygons are positive
    assert np.isfinite(data.X).all()


def test_train_evaluate_predict_and_export(composites, spec, polygons, tmp_path):
    grid = rf.check_same_grid(composites, spec)
    data = rf.collect_training_data(composites, spec, polygons, grid, PARAMS)
    train = data.split == "train"
    model = rf.fit_model(data.X[train], data.y[train], PARAMS)

    result = rf.evaluate(model, data, polygons)
    assert result.pixel["auc"] > 0.95
    assert result.polygon["auc"] == 1.0
    assert result.per_class["ruderal"]["mean_score"] > 0.8
    assert result.per_class["lawn"]["mean_score"] < 0.2
    assert result.per_class["ruderal"]["polygons"] == 1

    cm = result.polygon["confusion"]
    assert sum(cm.values()) == result.polygon["n"]
    assert cm["tp"] + cm["fn"] == result.polygon["n_positive"]
    assert 0.0 <= result.polygon["accuracy"] <= 1.0
    assert sum(result.pixel["confusion"].values()) == result.pixel["n"]
    assert rf.top_features(model, rf.feature_names(composites, spec), 3)[0]["importance"] > 0

    probability = rf.predict_probability(model, composites, spec, grid, PARAMS, block_rows=16)
    assert probability.shape == (SIZE, SIZE)
    assert np.nanmin(probability) >= 0.0 and np.nanmax(probability) <= 1.0
    assert probability[:20, :20].mean() > 0.8  # ruderal quadrant
    assert probability[20:, 20:].mean() < 0.2  # buildings

    weights = {WINDOWS[0]: 0.2, WINDOWS[1]: 1.0, WINDOWS[2]: 0.6}
    out = tmp_path / "out"
    written = rf.write_score_rasters(
        probability, grid, composites, out, lambda s, e: weights[(s, e)]
    )
    assert [label for label, _, _ in written] == [w.label for w in composites]
    assert (out / "ambrosia_probability.tif").exists()
    with rasterio.open(out / "2023-08-21_2023-08-31" / "score.tif") as src:
        assert src.nodata == rf.NODATA and src.dtypes[0] == "float32"
        assert src.crs.to_epsg() == 32635 and src.res == (RES, RES)
        assert src.tags()["MODEL_VERSION"] == rf.MODEL_VERSION
        late = src.read(1)
    with rasterio.open(out / "2023-07-01_2023-07-10" / "score.tif") as src:
        early = src.read(1)
    assert late.max() <= 1.0 and early.max() <= 0.2 + 1e-6
    assert np.allclose(early, np.where(late == rf.NODATA, rf.NODATA, late * 0.2), atol=1e-5)


def test_find_s1_composites_prefers_the_window_type_with_most_files(tmp_path):
    folder = tmp_path / "s1"
    for name in (
        "s1_2023_month_0701_0731.tif",
        "s1_2023_month_0801_0831.tif",
        "s1_2023_dekad_0701_0710.tif",
        "s1_2025_month_0701_0731.tif",
        "s5p_2023_dekad_0701_0710.tif",
    ):
        folder.mkdir(exist_ok=True)
        (folder / name).write_bytes(b"")
    found = rf.find_s1_composites(folder, 2023)
    assert [c.path.name for c in found] == [
        "s1_2023_month_0701_0731.tif",
        "s1_2023_month_0801_0831.tif",
    ]
    assert found[1].end == date(2023, 8, 31)
    assert rf.find_s1_composites(folder, 2024) == []


def test_without_s1_the_model_uses_s2_only(composites, polygons):
    spec = rf.FeatureSpec(s2_order=tuple(S2_BANDS), s1_features=())
    grid = rf.check_same_grid(composites, spec)
    data = rf.collect_training_data(composites, spec, polygons, grid, PARAMS)
    assert data.X.shape[1] == 3 * 7
    assert rf.fit_model(data.X, data.y, PARAMS) is not None


def test_nodata_pixels_become_nan_and_are_still_scored(composites, polygons, spec, tmp_path):
    path = composites[1].s2_path
    with rasterio.open(path, "r+") as dst:
        data = dst.read()
        data[:, 5:10, 5:10] = rf.NODATA
        dst.write(data)
    grid = rf.check_same_grid(composites, spec)
    trained = rf.collect_training_data(composites, spec, polygons, grid, PARAMS)
    assert np.isnan(trained.X).any()
    model = rf.fit_model(trained.X, trained.y, PARAMS)  # NaN-tolerant forest
    probability = rf.predict_probability(model, composites, spec, grid, PARAMS)
    assert np.isfinite(probability[5:10, 5:10]).all()  # 2 of 3 S2 windows still observed


def test_unknown_band_raises_with_the_available_names(composites, polygons):
    spec = rf.FeatureSpec(s2_features=("NDRE",), s1_features=(), s2_order=tuple(S2_BANDS))
    grid = rf.check_same_grid(composites, spec)
    with pytest.raises(ValueError, match="missing bands.*NDRE"):
        rf.collect_training_data(composites, spec, polygons, grid, PARAMS)


def test_bands_found_by_order_when_description_is_missing(tmp_path):
    path = tmp_path / "plain.tif"
    transform = from_origin(X0, Y0, RES, RES)
    with rasterio.open(
        path, "w", driver="GTiff", height=4, width=4, count=2, dtype="float32",
        crs="EPSG:32635", transform=transform,
    ) as dst:  # fmt: skip
        dst.write(np.stack([np.full((4, 4), 1.0), np.full((4, 4), 2.0)]).astype("float32"))
    block = rf._read_bands(path, ["B"], ["A", "B"], 0, 4)
    assert block.shape == (4, 4, 1) and (block == 2.0).all()


def test_grid_mismatch_is_rejected(composites, tmp_path):
    odd = tmp_path / "odd.tif"
    with rasterio.open(
        odd, "w", driver="GTiff", height=5, width=5, count=1, dtype="float32",
        crs="EPSG:32635", transform=from_origin(X0, Y0, RES, RES),
    ) as dst:  # fmt: skip
        dst.write(np.zeros((1, 5, 5), "float32"))
    bad = [*composites, rf.WindowInput(date(2023, 9, 21), date(2023, 9, 30), odd)]
    with pytest.raises(ValueError, match="same grid"):
        rf.check_same_grid(bad)


def test_fit_needs_both_classes():
    X = np.zeros((10, 3), "float32")
    with pytest.raises(ValueError, match="both"):
        rf.fit_model(X, np.zeros(10, int), PARAMS)
    with pytest.raises(ValueError, match="no training pixels"):
        rf.fit_model(X[:0], np.zeros(0, int), PARAMS)


class _Cursor:
    def __init__(self, log, rows=()):
        self.log, self.rows = log, rows

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, args=None):
        self.log.append((" ".join(sql.split()), args))

    def fetchall(self):
        return self.rows


class _Conn:
    def __init__(self, rows=()):
        self.log, self.rows = [], rows

    def cursor(self):
        return _Cursor(self.log, self.rows)


def test_save_model_run_merges_params_and_keeps_validation():
    conn = _Conn()
    rf.save_model_run(conn, "rf-v1", 0.5, {"model": {"type": "rf"}}, {"training": {"x": 1}})
    sql, args = conn.log[0]
    assert "INSERT INTO model_runs" in sql
    assert "params = model_runs.params || EXCLUDED.params" in sql
    assert "metrics = model_runs.metrics || EXCLUDED.metrics" in sql
    assert args[0] == "rf-v1" and args[2] == 0.5
    assert json.loads(args[1]) == {"model": {"type": "rf"}}
    assert json.loads(args[3]) == {"training": {"x": 1}}


def test_fetch_training_polygons_parses_geojson():
    geometry = _box(0, 0, 1, 1)
    conn = _Conn(rows=[(7, "ruderal", "train", json.dumps(geometry))])
    (polygon,) = rf.fetch_training_polygons(conn, 32635)
    assert (polygon.id, polygon.label, polygon.split) == (7, "ruderal", "train")
    assert polygon.geometry["type"] == "Polygon"
    assert conn.log[0][1] == (32635, None, None)


def test_fetch_training_polygons_can_filter_by_acquisition_date():
    conn = _Conn()
    rf.fetch_training_polygons(conn, 32635, date(2023, 1, 1))
    sql, args = conn.log[0]
    assert "acquired_on >=" in sql
    assert args == (32635, date(2023, 1, 1), date(2023, 1, 1))
