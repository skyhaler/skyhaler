"""Prepare the licensed VHR imagery for labelling and the map (issue #13).

Input: the visual GeoTIFFs made in Colab from the AIM Space masterclass archives, named
``<SENSOR>_<YYYYMMDD>[_<scene>]_<PRODUCT>.tif`` (e.g. ``KOMPSAT3A_20220719_00067946_PAN.tif``,
``PLEIADESNEO_20230802_RGB.tif``).

For every image whose footprint meets the study area this module:

1. reprojects it to the metric CRS (``crs.metric``, UTM 35N) on a grid snapped to a round
   pixel size, so tiles of the same product line up pixel for pixel;
2. crops it to the study area bounding box and marks as invalid, in an internal mask, every
   pixel outside the AOI polygon (``vhr.mask_outside_aoi``) and the fill frame around the
   scene; pixel values are not changed, so a band at 0 in a dark area stays visible;
3. writes a Cloud Optimized GeoTIFF (tiled, DEFLATE, internal overviews), which QGIS opens
   fast at any zoom and a tile server can serve directly;
4. builds one VRT mosaic per sensor, date and product when a date has several tiles;
5. writes ``manifest.json`` with the date, sensor, resolution and AOI coverage of every output
   (the source of ``source_image`` / ``acquired_on`` for the training polygons, issue #14).

The imagery is licensed for the ROSPIN masterclass only: inputs and outputs live under
``data/`` (git-ignored) and must never be uploaded or hosted publicly.
"""

from __future__ import annotations

import json
import math
import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from xml.sax.saxutils import escape

import numpy as np
import rasterio
import rasterio.errors
import rasterio.shutil
from rasterio.crs import CRS
from rasterio.enums import ColorInterp, MaskFlags, Resampling
from rasterio.features import geometry_mask
from rasterio.io import MemoryFile
from rasterio.transform import Affine
from rasterio.vrt import WarpedVRT
from rasterio.warp import calculate_default_transform, transform_bounds, transform_geom

from skyhaler_processing.config import Config

LICENCE_CREDIT = (
    "Data © AIM Space, provided for educational use in the ROSPIN Satellite Data Processing "
    "Masterclass 2026"
)
SENSOR_CREDITS: dict[str, str] = {
    "KOMPSAT3A": "KOMPSAT-3A © KARI",
    "KOMPSAT2": "KOMPSAT-2 © KARI",
    "PLEIADESNEO": "Pléiades Neo © Airbus DS",
    "SPOT7": "SPOT 7 © Airbus DS",
    "LANDSAT9": "Landsat 9 courtesy of the U.S. Geological Survey",
}

FILENAME_PATTERN = re.compile(
    r"^(?P<sensor>[A-Za-z0-9]+)_(?P<date>\d{8})(?:_(?P<scene>[A-Za-z0-9]+))?"
    r"_(?P<product>[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*)\.tiff?$",
    re.IGNORECASE,
)
RESOLUTION_DECIMALS = 2  # 0.3, 0.55, 1.5, 2.2 m: round pixel sizes keep tiles aligned
SNAP_TOLERANCE = 1e-6  # pixels: absorbs float noise from CRS round trips when snapping edges
FOOTPRINT_CELLS = 512  # the scene footprint is found on a grid of at most this many cells a side
FOOTPRINT_MARGIN = 2  # cells: band along the scene edge where pixels are judged one by one
# The Colab exports are JPEG-compressed: next to the scene the 0 frame wobbles between 0 and a
# few units. A pixel is frame when every band is within this of the fill value. Only applied
# to the frame and the edge band, never inside the scene, so dark shadows there stay.
FILL_TOLERANCE = 8
FOOTPRINT_FILL, FOOTPRINT_EDGE, FOOTPRINT_SCENE = 0, 1, 255
MANIFEST_NAME = "manifest.json"

_GDAL_TYPES = {
    "uint8": "Byte",
    "int8": "Int8",
    "uint16": "UInt16",
    "int16": "Int16",
    "uint32": "UInt32",
    "int32": "Int32",
    "float32": "Float32",
    "float64": "Float64",
}


# ----------------------------------------------------------------------------- inputs


@dataclass(frozen=True)
class VhrSource:
    """One input image, described by its file name."""

    path: Path
    sensor: str
    acquired_on: date
    scene: str | None
    product: str

    @property
    def stem(self) -> str:
        """Output name without extension, e.g. ``kompsat3a_20220719_00067946_pan``."""
        scene = f"_{self.scene.lower()}" if self.scene else ""
        return f"{self.sensor.lower()}_{self.acquired_on:%Y%m%d}{scene}_{self._product_slug}"

    @property
    def mosaic_stem(self) -> str:
        """Name shared by all tiles of one sensor, date and product."""
        return f"{self.sensor.lower()}_{self.acquired_on:%Y%m%d}_{self._product_slug}"

    @property
    def _product_slug(self) -> str:
        return self.product.lower().replace("-", "_")


def parse_source_name(path: Path) -> VhrSource | None:
    """Read sensor, date, scene and product from a file name; ``None`` if it does not match."""
    match = FILENAME_PATTERN.match(path.name)
    if match is None:
        return None
    try:
        acquired_on = datetime.strptime(match["date"], "%Y%m%d").date()
    except ValueError:
        return None
    return VhrSource(
        path=path,
        sensor=match["sensor"].upper(),
        acquired_on=acquired_on,
        scene=match["scene"],
        product=match["product"].upper(),
    )


def discover_sources(source_dir: Path, sensors: Iterable[str]) -> list[VhrSource]:
    """All GeoTIFFs in ``source_dir`` (not recursive) from the given sensors, sorted by name."""
    wanted = {s.upper() for s in sensors}
    sources: list[VhrSource] = []
    for path in sorted(source_dir.iterdir()):
        if not path.is_file():
            continue
        source = parse_source_name(path)
        if source is not None and source.sensor in wanted:
            sources.append(source)
    return sources


# ----------------------------------------------------------------------------- geometry


def aoi_geometry(geojson: dict[str, Any]) -> dict[str, Any]:
    """Single (Multi)Polygon geometry from a GeoJSON FeatureCollection, Feature or geometry."""
    if geojson.get("type") == "FeatureCollection":
        geometries = [f["geometry"] for f in geojson["features"]]
    elif geojson.get("type") == "Feature":
        geometries = [geojson["geometry"]]
    else:
        geometries = [geojson]
    polygons: list[Any] = []
    for geom in geometries:
        if geom["type"] == "Polygon":
            polygons.append(geom["coordinates"])
        elif geom["type"] == "MultiPolygon":
            polygons.extend(geom["coordinates"])
        else:
            raise ValueError(f"AOI geometry must be (Multi)Polygon, got {geom['type']}")
    if not polygons:
        raise ValueError("AOI contains no polygon")
    if len(polygons) == 1:
        return {"type": "Polygon", "coordinates": polygons[0]}
    return {"type": "MultiPolygon", "coordinates": polygons}


def _ring_area(ring: list[list[float]]) -> float:
    ring = list(ring)
    total = 0.0
    for (x1, y1, *_), (x2, y2, *_) in zip(ring, ring[1:] + ring[:1]):
        total += x1 * y2 - x2 * y1
    return abs(total) / 2.0


def polygon_area(geometry: dict[str, Any]) -> float:
    """Planar area of a (Multi)Polygon in the units of its CRS (holes subtracted)."""
    polygons = (
        [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
    )
    area = 0.0
    for rings in polygons:
        area += _ring_area(rings[0]) - sum(_ring_area(hole) for hole in rings[1:])
    return area


def geometry_bounds(geometry: dict[str, Any]) -> tuple[float, float, float, float]:
    polygons = (
        [geometry["coordinates"]] if geometry["type"] == "Polygon" else geometry["coordinates"]
    )
    xs = [pt[0] for rings in polygons for pt in rings[0]]
    ys = [pt[1] for rings in polygons for pt in rings[0]]
    return min(xs), min(ys), max(xs), max(ys)


def round_resolution(res: float) -> float:
    """Pixel size rounded to centimetres (never to zero)."""
    return max(round(res, RESOLUTION_DECIMALS), 10.0**-RESOLUTION_DECIMALS)


@dataclass(frozen=True)
class TargetGrid:
    transform: Affine
    width: int
    height: int
    resolution: float


def target_grid(
    src_crs: CRS,
    src_bounds: tuple[float, float, float, float],
    src_width: int,
    src_height: int,
    dst_crs: CRS,
    aoi_bounds_dst: tuple[float, float, float, float],
    resolution: float | None = None,
    anchor: tuple[float, float] | None = None,
) -> TargetGrid | None:
    """Output grid in ``dst_crs`` covering the overlap of the image and the AOI bounding box.

    The pixel size is ``resolution`` or the native one rounded to centimetres. Pixel edges fall
    on ``anchor + k * res`` (default anchor: 0, 0, i.e. multiples of the pixel size). ``None``
    when the image and the AOI don't meet.
    """
    if resolution is None:
        default_transform, _, _ = calculate_default_transform(
            src_crs, dst_crs, src_width, src_height, *src_bounds
        )
        res = round_resolution(abs(default_transform.a))
    else:
        res = resolution
    img = transform_bounds(src_crs, dst_crs, *src_bounds, densify_pts=21)
    left, bottom = max(img[0], aoi_bounds_dst[0]), max(img[1], aoi_bounds_dst[1])
    right, top = min(img[2], aoi_bounds_dst[2]), min(img[3], aoi_bounds_dst[3])
    if left >= right or bottom >= top:
        return None
    ax, ay = anchor if anchor is not None else (0.0, 0.0)
    col0 = math.floor((left - ax) / res + SNAP_TOLERANCE)
    col1 = math.ceil((right - ax) / res - SNAP_TOLERANCE)
    row0 = math.floor((ay - top) / res + SNAP_TOLERANCE)
    row1 = math.ceil((ay - bottom) / res - SNAP_TOLERANCE)
    transform = Affine(res, 0.0, ax + col0 * res, 0.0, -res, ay - row0 * res)
    return TargetGrid(transform, col1 - col0, row1 - row0, res)


def source_anchor(
    src_crs: CRS, src_transform: Affine, dst_crs: CRS, resolution: float | None
) -> tuple[tuple[float, float], float] | None:
    """Origin and pixel size of the source grid when it can be kept as is.

    That is the case when the source is already in ``dst_crs``, north-up, with square pixels of
    the output size: then the output pixels coincide with the source pixels and are copied
    without resampling (no half-pixel shift, no blur). ``None`` otherwise.
    """
    if src_crs != dst_crs or src_transform.b != 0 or src_transform.d != 0:
        return None
    native_x, native_y = abs(src_transform.a), abs(src_transform.e)
    target = resolution if resolution is not None else round_resolution(native_x)
    if not (
        math.isclose(native_x, target, rel_tol=1e-6)
        and math.isclose(native_y, target, rel_tol=1e-6)
    ):
        return None
    return (src_transform.c, src_transform.f), native_x


# ----------------------------------------------------------------------------- footprint


def flood_from_border(empty: np.ndarray) -> np.ndarray:
    """Cells of ``empty`` connected (4-neighbour) to the array border."""
    reached = np.zeros_like(empty, dtype=bool)
    reached[0, :], reached[-1, :] = empty[0, :], empty[-1, :]
    reached[:, 0] |= empty[:, 0]
    reached[:, -1] |= empty[:, -1]
    while True:
        grown = reached.copy()
        grown[1:, :] |= reached[:-1, :]
        grown[:-1, :] |= reached[1:, :]
        grown[:, 1:] |= reached[:, :-1]
        grown[:, :-1] |= reached[:, 1:]
        grown &= empty
        if np.array_equal(grown, reached):
            return reached
        reached = grown


def dilate(mask: np.ndarray, steps: int) -> np.ndarray:
    """Grow a boolean mask by ``steps`` cells (8-neighbour)."""
    out = mask.copy()
    for _ in range(steps):
        grown = out.copy()
        grown[1:, :] |= out[:-1, :]
        grown[:-1, :] |= out[1:, :]
        grown[:, 1:] |= out[:, :-1]
        grown[:, :-1] |= out[:, 1:]
        grown[1:, 1:] |= out[:-1, :-1]
        grown[:-1, :-1] |= out[1:, 1:]
        grown[1:, :-1] |= out[:-1, 1:]
        grown[:-1, 1:] |= out[1:, :-1]
        out = grown
    return out


def is_fill(data: np.ndarray, fill_value: float, tolerance: float = 0.0) -> np.ndarray:
    """Pixels whose bands all hold the fill value, give or take ``tolerance`` (bands first)."""
    if math.isnan(fill_value):
        return np.isnan(data).all(axis=0)
    if tolerance == 0:
        return (data == fill_value).all(axis=0)
    return (np.abs(data.astype("float64") - fill_value) <= tolerance).all(axis=0)


def scene_footprint(
    src: Any, bands: list[int], fill_value: float, tolerance: float = 0.0
) -> tuple[np.ndarray, Affine]:
    """Coarse map of the frame around the scene, the scene edge and the scene itself.

    The frame is the area connected to the image border where every band holds the fill value
    (around a rotated or irregular scene). Dark areas inside the scene, such as deep shadows,
    are not connected to it and stay part of the scene. Returns ``FOOTPRINT_FILL`` for cells
    that are surely frame, ``FOOTPRINT_EDGE`` for the band of ``FOOTPRINT_MARGIN`` cells on
    either side of the scene edge (judged pixel by pixel at full resolution) and
    ``FOOTPRINT_SCENE`` elsewhere, with the transform of that coarse grid.
    """
    scale = max(1, math.ceil(max(src.width, src.height) / FOOTPRINT_CELLS))
    height, width = math.ceil(src.height / scale), math.ceil(src.width / scale)
    coarse = src.read(bands, out_shape=(len(bands), height, width), resampling=Resampling.average)
    fill = flood_from_border(is_fill(coarse, fill_value, tolerance))
    near_scene = dilate(~fill, FOOTPRINT_MARGIN)
    near_fill = dilate(fill, FOOTPRINT_MARGIN)
    footprint = np.full(fill.shape, FOOTPRINT_SCENE, dtype="uint8")
    footprint[near_fill] = FOOTPRINT_EDGE
    footprint[fill & ~near_scene] = FOOTPRINT_FILL
    transform = src.transform @ Affine.scale(src.width / width, src.height / height)
    return footprint, transform


# ----------------------------------------------------------------------------- processing


@dataclass
class VhrOutput:
    """One processed image, as stored in the manifest."""

    source: str
    output: str
    sensor: str
    acquired_on: str
    scene: str | None
    product: str
    bands: int
    dtype: str
    nodata: float | None
    crs: str
    resolution_m: float
    width: int
    height: int
    bounds: list[float]
    bounds_wgs84: list[float]
    valid_fraction: float
    aoi_coverage: float
    overviews: list[int]
    credit: str


@dataclass
class VhrMosaic:
    output: str
    sensor: str
    acquired_on: str
    product: str
    tiles: list[str] = field(default_factory=list)


def default_nodata(dtype: str) -> float:
    return float("nan") if np.dtype(dtype).kind == "f" else 0.0


def credit_for(sensor: str) -> str:
    extra = SENSOR_CREDITS.get(sensor)
    return f"{LICENCE_CREDIT}. {extra}" if extra else LICENCE_CREDIT


def process_source(
    source: VhrSource,
    out_path: Path,
    aoi_wgs84: dict[str, Any],
    dst_crs: str,
    *,
    resampling: str = "bilinear",
    mask_outside_aoi: bool = True,
    blocksize: int = 512,
    resolution: float | None = None,
) -> VhrOutput | None:
    """Reproject, crop and mask one image and write it as a COG. ``None`` if outside the AOI."""
    crs = CRS.from_user_input(dst_crs)
    aoi_dst = transform_geom("EPSG:4326", crs, aoi_wgs84)
    aoi_area = polygon_area(aoi_dst)

    with rasterio.open(source.path) as src:
        if src.crs is None:
            raise ValueError(f"{source.path.name}: imaginea nu are sistem de coordonate (CRS)")
        kept = source_anchor(src.crs, src.transform, crs, resolution)
        anchor, grid_res = kept if kept is not None else (None, resolution)
        grid = target_grid(
            src.crs,
            tuple(src.bounds),
            src.width,
            src.height,
            crs,
            geometry_bounds(aoi_dst),
            grid_res,
            anchor,
        )
        if grid is None:
            return None

        dtype = src.dtypes[0]
        alpha = [i for i, ci in enumerate(src.colorinterp, start=1) if ci == ColorInterp.alpha]
        bands = [i for i in range(1, src.count + 1) if i not in alpha]
        # The Colab exports declare no nodata; the frame around the scene is 0 on every band.
        fill_value = src.nodata if src.nodata is not None else default_nodata(dtype)
        tolerance = FILL_TOLERANCE if src.nodata is None and np.dtype(dtype).kind in "iu" else 0.0
        footprint, footprint_transform = scene_footprint(src, bands, fill_value, tolerance)
        tmp_path = out_path.with_name(out_path.stem + ".tmp.tif")
        # No nodata value: QGIS would hide every pixel where one band equals it (a blue band at
        # 0 in dark vegetation). Validity lives in an internal mask instead, and the pixel
        # values stay exactly as in the source.
        profile = {
            "driver": "GTiff",
            "dtype": dtype,
            "count": len(bands),
            "crs": crs,
            "transform": grid.transform,
            "width": grid.width,
            "height": grid.height,
            "nodata": None,
            "tiled": True,
            "blockxsize": blocksize,
            "blockysize": blocksize,
            "compress": "DEFLATE",
            "BIGTIFF": "IF_SAFER",
        }
        warp = {
            "crs": crs,
            "transform": grid.transform,
            "width": grid.width,
            "height": grid.height,
        }
        valid = 0
        out_path.parent.mkdir(parents=True, exist_ok=True)
        with (
            rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True),
            MemoryFile() as memfile,
        ):
            with memfile.open(
                driver="GTiff",
                dtype="uint8",
                count=1,
                width=footprint.shape[1],
                height=footprint.shape[0],
                crs=src.crs,
                transform=footprint_transform,
            ) as fp:
                fp.write(footprint, 1)
            with (
                memfile.open() as fp,
                WarpedVRT(fp, resampling=Resampling.nearest, **warp) as fp_vrt,
                WarpedVRT(src, resampling=Resampling[resampling], add_alpha=False, **warp) as vrt,
                rasterio.open(tmp_path, "w", **profile) as dst,
            ):
                for _, window in dst.block_windows(1):
                    data = vrt.read(bands, window=window)
                    # Outside the source raster the footprint reads 0 (FOOTPRINT_FILL) as well.
                    zone = fp_vrt.read(1, window=window)
                    invalid = (zone == FOOTPRINT_FILL) | (
                        (zone == FOOTPRINT_EDGE) & is_fill(data, fill_value, tolerance)
                    )
                    if alpha:
                        invalid |= vrt.read(alpha[0], window=window) == 0
                    if mask_outside_aoi:
                        invalid |= geometry_mask(
                            [aoi_dst],
                            out_shape=data.shape[1:],
                            transform=dst.window_transform(window),
                        )
                    data[:, invalid] = fill_value
                    valid += int((~invalid).sum())
                    dst.write(data, window=window)
                    dst.write_mask(np.where(invalid, 0, 255).astype("uint8"), window=window)
                try:
                    dst.colorinterp = [src.colorinterp[i - 1] for i in bands]
                except (ValueError, rasterio.errors.RasterioError):
                    pass
                for out_index, in_index in enumerate(bands, start=1):
                    if src.descriptions[in_index - 1]:
                        dst.set_band_description(out_index, src.descriptions[in_index - 1])
                dst.update_tags(
                    SENSOR=source.sensor,
                    ACQUISITION_DATE=source.acquired_on.isoformat(),
                    PRODUCT=source.product,
                    SCENE=source.scene or "",
                    SOURCE_FILE=source.path.name,
                    CREDIT=credit_for(source.sensor),
                )

    if valid == 0:
        tmp_path.unlink()
        return None

    if out_path.exists():
        out_path.unlink()
    with rasterio.Env(GDAL_TIFF_INTERNAL_MASK=True):
        _copy_to_cog(tmp_path, out_path, blocksize)
    tmp_path.unlink()

    with rasterio.open(out_path) as out:
        overviews = out.overviews(1)
        bounds = list(out.bounds)
        bounds_wgs84 = list(transform_bounds(out.crs, "EPSG:4326", *out.bounds, densify_pts=21))

    pixel_area = grid.resolution**2
    return VhrOutput(
        source=source.path.name,
        output=out_path.name,
        sensor=source.sensor,
        acquired_on=source.acquired_on.isoformat(),
        scene=source.scene,
        product=source.product,
        bands=len(bands),
        dtype=dtype,
        nodata=None,
        crs=crs.to_string(),
        resolution_m=round(grid.resolution, 4),
        width=grid.width,
        height=grid.height,
        bounds=[round(v, 3) for v in bounds],
        bounds_wgs84=[round(v, 7) for v in bounds_wgs84],
        valid_fraction=round(valid / (grid.width * grid.height), 4),
        aoi_coverage=round(min(valid * pixel_area / aoi_area, 1.0), 4) if aoi_area else 0.0,
        overviews=list(overviews),
        credit=credit_for(source.sensor),
    )


def _copy_to_cog(src_path: Path, dst_path: Path, blocksize: int) -> None:
    rasterio.shutil.copy(
        src_path,
        dst_path,
        driver="COG",
        COMPRESS="DEFLATE",
        PREDICTOR="YES",
        BLOCKSIZE=str(blocksize),
        OVERVIEWS="AUTO",
        OVERVIEW_RESAMPLING="AVERAGE",
        BIGTIFF="IF_SAFER",
        NUM_THREADS="ALL_CPUS",
    )


# ----------------------------------------------------------------------------- mosaics


def build_mosaic_vrt(tiles: list[Path], out_path: Path) -> None:
    """Write a VRT mosaic of COGs that share CRS, band count and data type.

    Tiles may have different pixel sizes; the mosaic uses the finest one. Where tiles overlap,
    later tiles win only where they hold data: through their internal mask (``UseMaskBand``,
    and a mosaic mask that is the union of the tile masks) or, for tiles with a nodata value,
    through ``NODATA``.
    """
    if not tiles:
        raise ValueError("no tiles to mosaic")
    infos = []
    for tile in tiles:
        with rasterio.open(tile) as ds:
            infos.append(
                {
                    "path": tile,
                    "crs": ds.crs,
                    "count": ds.count,
                    "dtype": ds.dtypes[0],
                    "nodata": ds.nodata,
                    "masked": MaskFlags.per_dataset in ds.mask_flag_enums[0],
                    "bounds": ds.bounds,
                    "res": ds.res[0],
                    "width": ds.width,
                    "height": ds.height,
                    "block": ds.block_shapes[0],
                    "colorinterp": [ci.name for ci in ds.colorinterp],
                    "descriptions": list(ds.descriptions),
                }
            )
    first = infos[0]
    for info in infos[1:]:
        for key in ("crs", "count", "dtype", "nodata", "masked"):
            if info[key] != first[key] and not (
                key == "nodata"
                and info[key] is not None
                and first[key] is not None
                and math.isnan(info[key])
                and math.isnan(first[key])
            ):
                raise ValueError(
                    f"tiles differ in {key}: {first['path'].name} vs {info['path'].name}"
                )

    res = min(i["res"] for i in infos)
    left = min(i["bounds"].left for i in infos)
    top = max(i["bounds"].top for i in infos)
    right = max(i["bounds"].right for i in infos)
    bottom = min(i["bounds"].bottom for i in infos)
    width = math.ceil(round((right - left) / res, 6))
    height = math.ceil(round((top - bottom) / res, 6))
    gdal_type = _GDAL_TYPES[first["dtype"]]
    nodata = first["nodata"]
    masked = first["masked"]

    def source(info: dict[str, Any], band: str, data_type: str, indent: str) -> list[str]:
        rel = Path(info["path"]).resolve().relative_to(out_path.parent.resolve())
        b = info["bounds"]
        block_y, block_x = info["block"]
        lines = [
            f"{indent}<ComplexSource>",
            f'{indent}  <SourceFilename relativeToVRT="1">{escape(rel.as_posix())}'
            "</SourceFilename>",
            f"{indent}  <SourceBand>{band}</SourceBand>",
            f'{indent}  <SourceProperties RasterXSize="{info["width"]}" '
            f'RasterYSize="{info["height"]}" DataType="{data_type}" '
            f'BlockXSize="{block_x}" BlockYSize="{block_y}"/>',
            f'{indent}  <SrcRect xOff="0" yOff="0" xSize="{info["width"]}" '
            f'ySize="{info["height"]}"/>',
            f'{indent}  <DstRect xOff="{(b.left - left) / res!r}" '
            f'yOff="{(top - b.top) / res!r}" xSize="{(b.right - b.left) / res!r}" '
            f'ySize="{(b.top - b.bottom) / res!r}"/>',
        ]
        if band.startswith("mask"):
            lines.append(f"{indent}  <NODATA>0</NODATA>")
        elif masked:
            lines.append(f"{indent}  <UseMaskBand>true</UseMaskBand>")
        elif nodata is not None:
            lines.append(f"{indent}  <NODATA>{_fmt_nodata(nodata)}</NODATA>")
        lines.append(f"{indent}</ComplexSource>")
        return lines

    lines = [f'<VRTDataset rasterXSize="{width}" rasterYSize="{height}">']
    lines.append(f'  <SRS dataAxisToSRSAxisMapping="1,2">{escape(first["crs"].to_wkt())}</SRS>')
    lines.append(f"  <GeoTransform>{left!r}, {res!r}, 0.0, {top!r}, 0.0, {-res!r}</GeoTransform>")
    for band in range(1, first["count"] + 1):
        lines.append(f'  <VRTRasterBand dataType="{gdal_type}" band="{band}">')
        if nodata is not None and not masked:
            lines.append(f"    <NoDataValue>{_fmt_nodata(nodata)}</NoDataValue>")
        colorinterp = first["colorinterp"][band - 1]
        if colorinterp != "undefined":
            lines.append(f"    <ColorInterp>{colorinterp.capitalize()}</ColorInterp>")
        if first["descriptions"][band - 1]:
            lines.append(
                f"    <Description>{escape(first['descriptions'][band - 1])}</Description>"
            )
        for info in infos:
            lines += source(info, str(band), gdal_type, "    ")
        lines.append("  </VRTRasterBand>")
    if masked:
        lines.append("  <MaskBand>")
        lines.append('    <VRTRasterBand dataType="Byte">')
        for info in infos:
            lines += source(info, "mask,1", "Byte", "      ")
        lines.append("    </VRTRasterBand>")
        lines.append("  </MaskBand>")
    lines.append("</VRTDataset>")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _fmt_nodata(value: float) -> str:
    if math.isnan(value):
        return "nan"
    return str(int(value)) if float(value).is_integer() else repr(value)


# ----------------------------------------------------------------------------- run


@dataclass
class VhrRunResult:
    outputs: list[VhrOutput] = field(default_factory=list)
    mosaics: list[VhrMosaic] = field(default_factory=list)
    skipped_outside_aoi: list[str] = field(default_factory=list)
    skipped_existing: list[str] = field(default_factory=list)


def run(
    config: Config,
    *,
    overwrite: bool = False,
    only: str | None = None,
    log: Any = print,
) -> VhrRunResult:
    """Process every VHR source configured in ``config.vhr`` and write the manifest."""
    vhr = config.require_vhr()
    sources = discover_sources(vhr.source_dir, vhr.sensors)
    if only:
        sources = [s for s in sources if only.lower() in s.path.name.lower()]
    if not sources:
        raise FileNotFoundError(
            f"Nu am găsit imagini VHR ({', '.join(vhr.sensors)}) în {vhr.source_dir}"
        )
    aoi = aoi_geometry(config.aoi_geojson())
    out_dir = vhr.output_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest_path = out_dir / MANIFEST_NAME
    previous = _read_manifest(manifest_path)

    result = VhrRunResult()
    in_run = {s.path.name for s in sources}
    # Keep images from earlier runs (e.g. with --only) whose output is still on disk.
    kept = [
        VhrOutput(**img)
        for name, img in previous.items()
        if name not in in_run and (out_dir / img["output"]).is_file()
    ]
    for i, source in enumerate(sources, start=1):
        out_path = out_dir / f"{source.stem}.tif"
        prefix = f"[{i}/{len(sources)}] {source.path.name}"
        if out_path.exists() and not overwrite and source.path.name in previous:
            log(f"{prefix}: există deja ({out_path.name}), sar peste (folosește --overwrite)")
            result.skipped_existing.append(source.path.name)
            result.outputs.append(VhrOutput(**previous[source.path.name]))
            continue
        log(f"{prefix}: procesez...")
        output = process_source(
            source,
            out_path,
            aoi,
            config.crs.metric,
            resampling=vhr.resampling,
            mask_outside_aoi=vhr.mask_outside_aoi,
            blocksize=vhr.blocksize,
            resolution=vhr.resolution_m.get(source.sensor),
        )
        if output is None:
            log(f"{prefix}: în afara zonei de studiu, sar peste")
            result.skipped_outside_aoi.append(source.path.name)
            continue
        log(
            f"{prefix}: -> {output.output} ({output.width}x{output.height} px, "
            f"{output.resolution_m} m, acoperă {output.aoi_coverage:.1%} din AOI)"
        )
        result.outputs.append(output)

    images = sorted(kept + result.outputs, key=lambda o: o.source)
    groups: dict[tuple[str, str, str], list[VhrOutput]] = defaultdict(list)
    for output in images:
        groups[(output.sensor, output.acquired_on, output.product)].append(output)
    for (sensor, acquired_on, product), outputs in sorted(groups.items()):
        if len(outputs) < 2:
            continue
        name = f"{sensor.lower()}_{acquired_on.replace('-', '')}_{product.lower()}"
        name = name.replace("-", "_") + "_mozaic.vrt"
        build_mosaic_vrt([out_dir / o.output for o in outputs], out_dir / name)
        result.mosaics.append(
            VhrMosaic(name, sensor, acquired_on, product, [o.output for o in outputs])
        )
        log(f"Mozaic: {name} ({len(outputs)} tile-uri)")

    manifest = {
        "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "licence": LICENCE_CREDIT
        + ". Educational use only; never upload or host publicly; delete by 2027-01-31.",
        "crs": config.crs.metric,
        "aoi": str(config.aoi.file.name),
        "mask_outside_aoi": vhr.mask_outside_aoi,
        "images": [asdict(o) for o in images],
        "mosaics": [asdict(m) for m in result.mosaics],
        "skipped_outside_aoi": result.skipped_outside_aoi,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding="utf-8")
    log(f"Manifest: {manifest_path}")
    return result


def _read_manifest(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return {img["source"]: img for img in data.get("images", [])}


# ----------------------------------------------------------------------------- checks


def check_output(path: Path, expected_crs: str) -> dict[str, bool]:
    """Read a processed image back and report the properties issue #13 relies on."""
    with rasterio.open(path) as ds:
        structure = ds.tags(ns="IMAGE_STRUCTURE")
        return {
            "crs": ds.crs == CRS.from_user_input(expected_crs),
            "tiled": ds.profile.get("tiled", False),
            "overviews": bool(ds.overviews(1)),
            "cog_layout": structure.get("LAYOUT", "").upper() == "COG",
            "mask": ds.nodata is None and MaskFlags.per_dataset in ds.mask_flag_enums[0],
            "credit": bool(ds.tags().get("CREDIT")),
            "acquisition_date": bool(ds.tags().get("ACQUISITION_DATE")),
        }
