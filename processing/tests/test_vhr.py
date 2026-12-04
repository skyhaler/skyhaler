"""Tests for the VHR preparation (issue #13) on small synthetic GeoTIFFs."""

from __future__ import annotations

import json
from datetime import date
from pathlib import Path
from typing import Any

import pytest
import yaml

rasterio = pytest.importorskip("rasterio")
np = pytest.importorskip("numpy")

from rasterio.enums import ColorInterp, MaskFlags  # noqa: E402
from rasterio.transform import from_origin  # noqa: E402
from rasterio.warp import transform_bounds, transform_geom  # noqa: E402
from rasterio.windows import Window  # noqa: E402

from skyhaler_processing import vhr  # noqa: E402
from skyhaler_processing.config import (  # noqa: E402
    DEFAULT_CONFIG_PATH,
    ENV_VHR_SOURCE_DIR,
    load_config,
)

UTM = "EPSG:32635"
# Synthetic scene in Bucharest: 800 m x 800 m at 1 m, UTM 35N.
X0, Y0, RES, SIZE = 428_000.0, 4_920_000.0, 1.0, 800
# AOI: a right triangle inside the scene, so its bounding box has corners outside the polygon.
AOI_UTM = [(428_200.0, 4_919_500.0), (428_600.0, 4_919_500.0), (428_200.0, 4_919_900.0)]


@pytest.fixture(autouse=True)
def _no_vhr_source_override(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv(ENV_VHR_SOURCE_DIR, raising=False)


def _aoi_wgs84(coords: list[tuple[float, float]] = AOI_UTM) -> dict[str, Any]:
    ring = [list(c) for c in coords] + [list(coords[0])]
    return transform_geom(UTM, "EPSG:4326", {"type": "Polygon", "coordinates": [ring]})


def _write_tif(
    path: Path,
    data: Any,
    crs: str | None = UTM,
    transform: Any = None,
    nodata: float | None = None,
    colorinterp: list[ColorInterp] | None = None,
    mask: Any = None,
) -> Path:
    transform = transform if transform is not None else from_origin(X0, Y0, RES, RES)
    count, height, width = data.shape
    profile = {
        "driver": "GTiff",
        "dtype": str(data.dtype),
        "count": count,
        "height": height,
        "width": width,
        "transform": transform,
        "nodata": nodata,
    }
    if crs is not None:
        profile["crs"] = crs
    with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True), rasterio.open(path, "w", **profile) as dst:
        dst.write(data)
        if colorinterp:
            dst.colorinterp = colorinterp
        if mask is not None:
            dst.write_mask(np.where(mask, 255, 0).astype("uint8"))
    return path


def _gradient(bands: int = 3) -> Any:
    rows, cols = np.indices((SIZE, SIZE))
    # 20..250: no near-black pixels except where a test puts them on purpose.
    base = (20 + (rows + cols) % 231).astype("uint8")
    return np.stack([base + i for i in range(bands)]).astype("uint8")


def _valid(path: Path, x: float, y: float) -> bool:
    """Whether the pixel at (x, y) is valid in the dataset mask."""
    with rasterio.open(path) as ds:
        row, col = ds.index(x, y)
        return bool(ds.dataset_mask()[row, col])


def _sample(path: Path, x: float, y: float) -> list[float]:
    with rasterio.open(path) as ds:
        return [float(v) for v in next(ds.sample([(x, y)]))]


# ----------------------------------------------------------------------------- names


@pytest.mark.parametrize(
    ("name", "sensor", "day", "scene", "product", "stem"),
    [
        (
            "KOMPSAT3A_20220719_00067946_PAN.tif",
            "KOMPSAT3A",
            date(2022, 7, 19),
            "00067946",
            "PAN",
            "kompsat3a_20220719_00067946_pan",
        ),
        (
            "PLEIADESNEO_20230802_NIR-RE-DB.tif",
            "PLEIADESNEO",
            date(2023, 8, 2),
            None,
            "NIR-RE-DB",
            "pleiadesneo_20230802_nir_re_db",
        ),
        ("SPOT7_20210820_RGB.tif", "SPOT7", date(2021, 8, 20), None, "RGB", "spot7_20210820_rgb"),
        (
            "KOMPSAT2_20111109_scena1_PAN.tif",
            "KOMPSAT2",
            date(2011, 11, 9),
            "scena1",
            "PAN",
            "kompsat2_20111109_scena1_pan",
        ),
    ],
)
def test_parse_source_name(
    name: str, sensor: str, day: date, scene: str | None, product: str, stem: str
) -> None:
    source = vhr.parse_source_name(Path(name))
    assert source is not None
    assert (source.sensor, source.acquired_on, source.scene, source.product) == (
        sensor,
        day,
        scene,
        product,
    )
    assert source.stem == stem


@pytest.mark.parametrize(
    "name",
    ["harta_html.zip", "lst_landsat9_20220720_bucuresti.tif", "X_20221340_RGB.tif", "notes.txt"],
)
def test_parse_source_name_rejects_other_files(name: str) -> None:
    assert vhr.parse_source_name(Path(name)) is None


def test_discover_sources_filters_sensors(tmp_path: Path) -> None:
    for name in [
        "KOMPSAT3A_20220719_00067946_RGB.tif",
        "LANDSAT9_20220720_RGB.tif",
        "PLEIADESNEO_20230802_RGB.tif",
        "readme.txt",
    ]:
        (tmp_path / name).write_bytes(b"")
    found = vhr.discover_sources(tmp_path, ["KOMPSAT3A", "PLEIADESNEO"])
    assert [s.path.name for s in found] == [
        "KOMPSAT3A_20220719_00067946_RGB.tif",
        "PLEIADESNEO_20230802_RGB.tif",
    ]


# ----------------------------------------------------------------------------- geometry


def test_polygon_area_subtracts_holes() -> None:
    square = [[0, 0], [10, 0], [10, 10], [0, 10], [0, 0]]
    hole = [[2, 2], [4, 2], [4, 4], [2, 4], [2, 2]]
    assert vhr.polygon_area({"type": "Polygon", "coordinates": [square, hole]}) == 96.0
    multi = {"type": "MultiPolygon", "coordinates": [[square], [square]]}
    assert vhr.polygon_area(multi) == 200.0


def test_aoi_geometry_from_feature_collection() -> None:
    poly = {"type": "Polygon", "coordinates": [[[0, 0], [1, 0], [0, 1], [0, 0]]]}
    fc = {"type": "FeatureCollection", "features": [{"type": "Feature", "geometry": poly}]}
    assert vhr.aoi_geometry(fc) == poly
    two = {"type": "FeatureCollection", "features": [{"geometry": poly}, {"geometry": poly}]}
    assert vhr.aoi_geometry(two)["type"] == "MultiPolygon"


def test_aoi_geometry_of_real_study_area() -> None:
    aoi = vhr.aoi_geometry(load_config(dotenv_path=None).aoi_geojson())
    area_km2 = vhr.polygon_area(transform_geom("EPSG:4326", UTM, aoi)) / 1e6
    assert 220 < area_km2 < 250  # Municipiul București is about 240 km2


@pytest.mark.parametrize(("res", "expected"), [(0.5499, 0.55), (0.30001, 0.3), (2.2004, 2.2)])
def test_round_resolution(res: float, expected: float) -> None:
    assert vhr.round_resolution(res) == expected


# ----------------------------------------------------------------------------- one image


def test_process_source_reprojects_clips_and_masks(tmp_path: Path) -> None:
    src = _write_tif(tmp_path / "KOMPSAT3A_20220719_00067946_RGB.tif", _gradient())
    source = vhr.parse_source_name(src)
    out = tmp_path / "out" / f"{source.stem}.tif"

    result = vhr.process_source(source, out, _aoi_wgs84(), UTM, blocksize=128)

    assert result is not None
    assert result.output == out.name
    assert (result.sensor, result.acquired_on, result.product) == (
        "KOMPSAT3A",
        "2022-07-19",
        "RGB",
    )
    assert result.resolution_m == 1.0
    assert result.bands == 3
    assert result.crs == UTM
    with rasterio.open(out) as ds:
        assert ds.crs.to_string() == UTM
        assert ds.res == (1.0, 1.0)
        # Grid snapped to whole pixels and limited to the AOI bounding box (+/- 1 pixel).
        assert ds.transform.c % 1.0 == 0 and ds.transform.f % 1.0 == 0
        assert ds.bounds.left == pytest.approx(428_200, abs=1)
        assert ds.bounds.right == pytest.approx(428_600, abs=1)
        assert ds.bounds.bottom == pytest.approx(4_919_500, abs=1)
        assert ds.bounds.top == pytest.approx(4_919_900, abs=1)
        assert ds.nodata is None  # validity is in the internal mask, not in a nodata value
        assert MaskFlags.per_dataset in ds.mask_flag_enums[0]
        assert ds.tags()["ACQUISITION_DATE"] == "2022-07-19"
        assert "AIM Space" in ds.tags()["CREDIT"]
        assert "KARI" in ds.tags()["CREDIT"]
    # Inside the triangle: same values as the source. Outside it (but in the box): nodata.
    assert _sample(out, 428_250.5, 4_919_550.5) == _sample(src, 428_250.5, 4_919_550.5)
    assert _valid(out, 428_250.5, 4_919_550.5)
    assert _sample(out, 428_590.5, 4_919_890.5) == [0.0, 0.0, 0.0]
    assert not _valid(out, 428_590.5, 4_919_890.5)
    # Half of the bounding box is inside the triangle.
    assert result.valid_fraction == pytest.approx(0.5, abs=0.01)
    assert result.aoi_coverage == pytest.approx(1.0, abs=0.01)
    assert all(vhr.check_output(out, UTM).values()), vhr.check_output(out, UTM)
    assert result.overviews  # 400 px at 128 px blocks -> internal overviews
    assert not list(out.parent.glob("*.tmp.tif"))


def test_process_source_without_mask_keeps_whole_box(tmp_path: Path) -> None:
    src = _write_tif(tmp_path / "SPOT7_20210820_RGB.tif", _gradient())
    source = vhr.parse_source_name(src)
    out = tmp_path / "spot.tif"
    result = vhr.process_source(source, out, _aoi_wgs84(), UTM, mask_outside_aoi=False)
    assert result.valid_fraction == 1.0
    assert _sample(out, 428_590.5, 4_919_890.5) == _sample(src, 428_590.5, 4_919_890.5)


def test_process_source_reprojects_from_wgs84(tmp_path: Path) -> None:
    west, south, east, north = transform_bounds(UTM, "EPSG:4326", X0, Y0 - 800, X0 + 800, Y0)
    step = (east - west) / 800
    width, height = 800, int(round((north - south) / step))
    data = np.stack([np.full((height, width), v, dtype="uint8") for v in (50, 100, 150)])
    src = _write_tif(
        tmp_path / "PLEIADESNEO_20230802_RGB.tif",
        data,
        crs="EPSG:4326",
        transform=from_origin(west, north, step, step),
    )
    source = vhr.parse_source_name(src)
    out = tmp_path / "pneo.tif"

    result = vhr.process_source(source, out, _aoi_wgs84(), UTM)

    assert result.crs == UTM
    assert result.resolution_m == round(result.resolution_m, 2)
    assert 0.5 < result.resolution_m < 1.5
    assert _sample(out, 428_250.5, 4_919_550.5) == [50.0, 100.0, 150.0]


def test_process_source_keeps_the_source_pixels_when_already_in_utm(tmp_path: Path) -> None:
    # Origin off the 1 m multiples, like a real KOMPSAT tile: no resampling, no half-pixel shift.
    shifted = from_origin(X0 + 0.3, Y0 - 0.7, RES, RES)
    src = _write_tif(
        tmp_path / "KOMPSAT3A_20220719_00067946_PAN.tif", _gradient(1), transform=shifted
    )
    out = tmp_path / "pan.tif"
    vhr.process_source(vhr.parse_source_name(src), out, _aoi_wgs84(), UTM)
    with rasterio.open(out) as ds, rasterio.open(src) as s:
        assert ds.transform.c % 1.0 == pytest.approx(0.3)
        assert ds.transform.f % 1.0 == pytest.approx(0.3)
        col = round((ds.transform.c - s.transform.c) / RES)
        row = round((s.transform.f - ds.transform.f) / RES)
        original = s.read(1, window=Window(col, row, ds.width, ds.height))
        copy = ds.read(1)
    inside = copy != 0
    assert inside.sum() > 0.4 * copy.size
    assert (copy[inside] == original[inside]).all()


def test_target_grid_ignores_float_noise_at_the_edges() -> None:
    crs = rasterio.crs.CRS.from_epsg(32635)
    bounds = (428_000.0, 4_919_000.0, 429_000.0, 4_920_000.0)
    noisy_aoi = (428_200.0 - 1e-9, 4_919_500.0 + 1e-9, 428_600.0 + 1e-9, 4_919_900.0 - 1e-9)
    grid = vhr.target_grid(crs, bounds, 1000, 1000, crs, noisy_aoi, resolution=2.0)
    assert (grid.width, grid.height) == (200, 200)
    assert (grid.transform.c, grid.transform.f) == (428_200.0, 4_919_900.0)


@pytest.mark.parametrize("crs", [UTM, "EPSG:4326"])
def test_fill_frame_is_masked_but_dark_pixels_inside_the_scene_stay(
    tmp_path: Path, crs: str
) -> None:
    # Colab exports: no nodata declared, the frame around the scene is 0 on every band.
    data = _gradient()
    data[:, :, :500] = 0  # west of x = 428 500 is outside the scene
    # JPEG noise: next to the scene the frame wobbles between 0 and a few units.
    noise = np.random.default_rng(0).integers(0, 6, size=(3, SIZE, 60), dtype="uint8")
    data[:, :, 440:500] = noise
    data[:, 450:466, 515:531] = 0  # a deep shadow inside the scene: 0 on every band
    data[2, 470:481, 540:551] = 0  # dark vegetation: blue band at 0, red and green not
    transform = from_origin(X0, Y0, RES, RES)
    if crs != UTM:
        west, south, east, north = transform_bounds(UTM, crs, X0, Y0 - SIZE, X0 + SIZE, Y0)
        transform = from_origin(west, north, (east - west) / SIZE, (north - south) / SIZE)
    src = _write_tif(tmp_path / "PLEIADESNEO_20230802_RGB.tif", data, crs=crs, transform=transform)
    out = tmp_path / "pneo.tif"

    result = vhr.process_source(vhr.parse_source_name(src), out, _aoi_wgs84(), UTM)

    with rasterio.open(out) as ds:
        mask = ds.dataset_mask()
        frame = ds.window(428_210, 4_919_510, 428_480, 4_919_600)
        frame_mask = ds.read_masks(1, window=frame)
    assert (frame_mask == 0).all()  # the frame is transparent
    noisy = ds_mask_strip(out, 428_445, 428_498)
    assert (noisy == 0).all()  # including the noisy strip next to the scene edge
    # The shadow and the dark vegetation are image data: valid, with their real values.
    assert _valid(out, 428_523.0, 4_919_542.0)
    assert _sample(out, 428_523.0, 4_919_542.0) == [0.0, 0.0, 0.0]
    assert _valid(out, 428_545.5, 4_919_524.5)
    dark = _sample(out, 428_545.5, 4_919_524.5)
    assert dark[2] == 0.0 and dark[0] > 0 and dark[1] > 0
    # Only the part of the triangle east of x = 428 500 holds data (1/16 of the AOI).
    assert result.aoi_coverage == pytest.approx(1 / 16, abs=0.02)
    assert mask.mean() / 255 == pytest.approx(result.valid_fraction, abs=1e-3)


def ds_mask_strip(path: Path, x_from: float, x_to: float) -> Any:
    """Mask of a vertical strip of the AOI triangle between two eastings."""
    with rasterio.open(path) as ds:
        return ds.read_masks(1, window=ds.window(x_from, 4_919_510, x_to, 4_919_580))


def test_is_fill_tolerance() -> None:
    data = np.array([[[0, 3, 9]], [[0, 8, 0]]], dtype="uint8")
    assert vhr.is_fill(data, 0.0).tolist() == [[True, False, False]]
    assert vhr.is_fill(data, 0.0, 8).tolist() == [[True, True, False]]


def test_scene_footprint_keeps_enclosed_dark_areas() -> None:
    empty = np.zeros((9, 9), dtype=bool)
    empty[:, :2] = True  # frame on the west side
    empty[4, 5] = True  # a dark spot inside the scene
    fill = vhr.flood_from_border(empty)
    assert fill[:, :2].all()
    assert not fill[4, 5]
    point = np.zeros((9, 9), dtype=bool)
    point[4, 4] = True
    assert vhr.dilate(point, 1).sum() == 9
    assert vhr.dilate(point, 2).sum() == 25


def test_process_source_uses_a_fixed_resolution(tmp_path: Path) -> None:
    src = _write_tif(tmp_path / "PLEIADESNEO_20230802_RGB.tif", _gradient())
    out = tmp_path / "pneo.tif"
    result = vhr.process_source(vhr.parse_source_name(src), out, _aoi_wgs84(), UTM, resolution=2.0)
    assert result.resolution_m == 2.0
    with rasterio.open(out) as ds:
        assert ds.res == (2.0, 2.0)
        assert (ds.width, ds.height) == (200, 200)


def test_process_source_drops_alpha_band(tmp_path: Path) -> None:
    rgba = np.concatenate([_gradient(), np.full((1, SIZE, SIZE), 255, dtype="uint8")])
    rgba[3, :, : SIZE // 2] = 0  # west half transparent
    src = _write_tif(
        tmp_path / "SPOT7_20210820_RGB.tif",
        rgba,
        colorinterp=[ColorInterp.red, ColorInterp.green, ColorInterp.blue, ColorInterp.alpha],
    )
    out = tmp_path / "spot.tif"
    result = vhr.process_source(vhr.parse_source_name(src), out, _aoi_wgs84(), UTM)
    assert result.bands == 3
    assert not _valid(out, 428_250.5, 4_919_550.5)  # transparent in the source -> masked
    assert _sample(out, 428_450.5, 4_919_550.5) == _sample(src, 428_450.5, 4_919_550.5)[:3]


def test_process_source_outside_aoi_returns_none(tmp_path: Path) -> None:
    far = [(500_000.0, 4_900_000.0), (500_100.0, 4_900_000.0), (500_000.0, 4_900_100.0)]
    src = _write_tif(tmp_path / "SPOT7_20210820_RGB.tif", _gradient())
    out = tmp_path / "spot.tif"
    assert vhr.process_source(vhr.parse_source_name(src), out, _aoi_wgs84(far), UTM) is None
    assert not out.exists()


def test_process_source_requires_crs(tmp_path: Path) -> None:
    src = _write_tif(tmp_path / "SPOT7_20210820_RGB.tif", _gradient(), crs=None)
    with pytest.raises(ValueError, match="CRS"):
        vhr.process_source(vhr.parse_source_name(src), tmp_path / "o.tif", _aoi_wgs84(), UTM)


# ----------------------------------------------------------------------------- mosaics


def test_build_mosaic_vrt_uses_the_tile_masks(tmp_path: Path) -> None:
    left = np.full((1, 100, 100), 10, dtype="uint8")
    left[:, 50:60, 10:20] = 0  # a valid dark patch: must stay 0 and valid in the mosaic
    left_mask = np.ones((100, 100), dtype=bool)
    left_mask[:10, :10] = False  # a corner with no data in either tile
    right = np.full((1, 100, 100), 20, dtype="uint8")
    right[:, :, :20] = 99  # overlap strip masked out in the second tile: 99 must not show
    right_mask = np.ones((100, 100), dtype=bool)
    right_mask[:, :20] = False
    a = _write_tif(tmp_path / "a.tif", left, transform=from_origin(X0, Y0, 1, 1), mask=left_mask)
    b = _write_tif(
        tmp_path / "b.tif", right, transform=from_origin(X0 + 80, Y0, 1, 1), mask=right_mask
    )
    out = tmp_path / "mozaic.vrt"

    vhr.build_mosaic_vrt([a, b], out)

    with rasterio.open(out) as ds:
        assert (ds.width, ds.height) == (180, 100)
        assert ds.crs.to_string() == UTM
        assert ds.nodata is None
        data = ds.read(1)
        mask = ds.dataset_mask()
    assert (data[10:50, :80] == 10).all()
    assert (data[:, 80:100] == 10).all()  # first tile kept where the second is masked
    assert (data[:, 100:] == 20).all()
    assert (data[50:60, 10:20] == 0).all() and (mask[50:60, 10:20] == 255).all()
    assert (mask[:10, :10] == 0).all()
    assert (mask[10:, :] == 255).all() and (mask[:, 10:] == 255).all()


def test_build_mosaic_vrt_with_nodata_tiles(tmp_path: Path) -> None:
    left = np.full((1, 100, 100), 10, dtype="uint8")
    right = np.full((1, 100, 100), 20, dtype="uint8")
    right[:, :, :20] = 0
    a = _write_tif(tmp_path / "a.tif", left, nodata=0, transform=from_origin(X0, Y0, 1, 1))
    b = _write_tif(tmp_path / "b.tif", right, nodata=0, transform=from_origin(X0 + 80, Y0, 1, 1))
    out = tmp_path / "mozaic.vrt"
    vhr.build_mosaic_vrt([a, b], out)
    with rasterio.open(out) as ds:
        assert ds.nodata == 0
        data = ds.read(1)
    assert (data[:, :100] == 10).all()
    assert (data[:, 100:] == 20).all()


def test_build_mosaic_vrt_rejects_mismatched_tiles(tmp_path: Path) -> None:
    a = _write_tif(tmp_path / "a.tif", np.ones((1, 10, 10), dtype="uint8"))
    b = _write_tif(tmp_path / "b.tif", np.ones((3, 10, 10), dtype="uint8"))
    with pytest.raises(ValueError, match="count"):
        vhr.build_mosaic_vrt([a, b], tmp_path / "m.vrt")


# ----------------------------------------------------------------------------- run


def _config(tmp_path: Path, source_dir: Path, output_dir: Path):
    aoi_file = tmp_path / "aoi.geojson"
    aoi_file.write_text(
        json.dumps(
            {
                "type": "FeatureCollection",
                "features": [{"type": "Feature", "geometry": _aoi_wgs84()}],
            }
        ),
        encoding="utf-8",
    )
    raw = yaml.safe_load(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
    raw["aoi"]["file"] = str(aoi_file)
    raw["vhr"].update(
        {"source_dir": str(source_dir), "output_dir": str(output_dir), "blocksize": 128}
    )
    path = tmp_path / "config.yaml"
    path.write_text(yaml.safe_dump(raw), encoding="utf-8")
    return load_config(path, dotenv_path=None)


def test_run_writes_cogs_mosaic_and_manifest(tmp_path: Path) -> None:
    raw, out = tmp_path / "raw", tmp_path / "cog"
    raw.mkdir()
    west = np.full((1, SIZE, 400), 30, dtype="uint8")
    east = np.full((1, SIZE, 400), 60, dtype="uint8")
    _write_tif(raw / "KOMPSAT3A_20220719_00046443_PAN.tif", west)
    _write_tif(
        raw / "KOMPSAT3A_20220719_00067946_PAN.tif",
        east,
        transform=from_origin(X0 + 400, Y0, RES, RES),
    )
    _write_tif(
        raw / "KOMPSAT3A_20190707_00003640_PAN.tif",
        west,
        transform=from_origin(X0 + 50_000, Y0, RES, RES),
    )
    _write_tif(raw / "LANDSAT9_20220720_RGB.tif", _gradient())  # sensor not configured
    config = _config(tmp_path, raw, out)
    messages: list[str] = []

    result = vhr.run(config, log=messages.append)

    assert [o.output for o in result.outputs] == [
        "kompsat3a_20220719_00046443_pan.tif",
        "kompsat3a_20220719_00067946_pan.tif",
    ]
    assert result.skipped_outside_aoi == ["KOMPSAT3A_20190707_00003640_PAN.tif"]
    assert [m.output for m in result.mosaics] == ["kompsat3a_20220719_pan_mozaic.vrt"]
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert {img["source"] for img in manifest["images"]} == {
        "KOMPSAT3A_20220719_00046443_PAN.tif",
        "KOMPSAT3A_20220719_00067946_PAN.tif",
    }
    assert manifest["crs"] == UTM
    assert "AIM Space" in manifest["licence"]
    assert sum(img["aoi_coverage"] for img in manifest["images"]) == pytest.approx(1.0, abs=0.02)
    with rasterio.open(out / "kompsat3a_20220719_pan_mozaic.vrt") as ds:
        mosaic = ds.read(1)
    assert set(np.unique(mosaic)) == {0, 30, 60}

    # Second run: nothing reprocessed; --only keeps the other images in the manifest.
    again = vhr.run(config, log=messages.append)
    assert len(again.skipped_existing) == 2
    vhr.run(config, only="00046443", overwrite=True, log=messages.append)
    manifest = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    assert len(manifest["images"]) == 2
    assert (out / "kompsat3a_20220719_pan_mozaic.vrt").is_file()


def test_run_without_sources_raises(tmp_path: Path) -> None:
    (tmp_path / "raw").mkdir()
    config = _config(tmp_path, tmp_path / "raw", tmp_path / "cog")
    with pytest.raises(FileNotFoundError):
        vhr.run(config, log=lambda _: None)
