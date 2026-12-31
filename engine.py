"""Extraction and bounded generalization of metric topographic contours.

Elevation is in metres; horizontal distances are measured in the working CRS,
which is always projected in metres. The extracted contour geometry is retained
separately from the generalized representation.
"""
from dataclasses import dataclass
from datetime import datetime
import math
from pathlib import Path
import tempfile

import numpy as np
from osgeo import gdal, ogr, osr
from qgis.core import (
    Qgis, QgsCoordinateReferenceSystem, QgsCoordinateTransform, QgsFeature,
    QgsGeometry, QgsPointXY, QgsProject, QgsSpatialIndex, QgsRasterRange,
)

from .filters import SlopeSampler, classify
from .relief import validate_relief, write_hillshade

NODATA = -1.e30


class Cancelled(RuntimeError):
    pass


@dataclass
class Settings:
    band: int = 1
    interval: float = 10.0
    index_every: int = 5
    base: float = 0.0
    tolerance: float = 2.5
    iterations: int = 2
    z_units: str = "m"
    palette: str = "Topographic brown"
    labels: str = "Index only"
    add_original: bool = False
    filter_small: bool = False
    min_length: float = 50.0
    min_area: float = 625.0
    filter_flat: bool = False
    flat_slope: float = 5.0
    flat_max_length: float = 200.0
    protect_index: bool = True
    add_hillshade: bool = True
    relief_method: str = "Multidirectional"
    relief_strength: float = 35.0
    relief_opacity: float = 100.0
    relief_azimuth: float = 315.0
    relief_altitude: float = 45.0
    relief_z_factor: float = 1.0


@dataclass
class Result:
    folder: Path
    gpkg: Path
    crs: QgsCoordinateReferenceSystem
    zmin: float
    zmax: float
    total: int
    smoothed: int
    retained: int
    filtered: int
    reprojected: bool
    source_name: str
    dx: float
    dy: float
    hillshade: Path = None


def _check(progress, value, message):
    if progress is not None and not progress(value, message):
        raise Cancelled("Contour generation cancelled.")


def _callback(progress, low, high, message):
    def callback(fraction, _message, _data):
        return int(progress is None or progress(low + (high-low)*fraction, message))
    return callback


def create_folder(parent):
    parent = Path(parent).expanduser()
    if not parent.is_dir():
        raise ValueError("Select an existing output directory.")
    return Path(tempfile.mkdtemp(prefix="TopoContour_" + datetime.now().strftime("%Y%m%d_%H%M%S") + "_", dir=parent))


def validate(settings):
    for value, name in [(settings.interval, "Contour interval"),
                        (settings.base, "Base elevation"),
                        (settings.tolerance, "Smoothing tolerance")]:
        if not math.isfinite(value):
            raise ValueError(f"{name} must be finite.")
    if settings.interval <= 0 or settings.index_every < 1:
        raise ValueError("Contour interval and index frequency must be positive.")
    if settings.tolerance < 0 or not 0 <= settings.iterations <= 4:
        raise ValueError("Smoothing tolerance must be nonnegative and iterations between 0 and 4.")
    if settings.filter_small:
        for threshold in (settings.min_length, settings.min_area):
            if not math.isfinite(threshold) or threshold < 0:
                raise ValueError("Minimum contour length and enclosed area must be nonnegative.")
    if settings.filter_flat:
        if (not math.isfinite(settings.flat_slope)
                or not 0 <= settings.flat_slope <= 90
                or not math.isfinite(settings.flat_max_length) or settings.flat_max_length < 0):
            raise ValueError("Choose a slope threshold of 0–90 degrees and a nonnegative maximum length (0 means no limit).")
    if settings.add_hillshade:
        validate_relief(settings)
    if settings.z_units not in ("m", "ft"):
        raise ValueError("Select metre or foot elevation units.")


def metric_crs(layer, project):
    crs = layer.crs()
    if not crs.isValid():
        raise ValueError("The DEM must have a valid assigned CRS.")
    if not crs.isGeographic() and crs.mapUnits() == Qgis.DistanceUnit.Meters:
        return crs
    lonlat = QgsCoordinateReferenceSystem("EPSG:4326")
    transform = QgsCoordinateTransform(crs, lonlat, project)
    centre = transform.transform(layer.extent().center())
    lon, lat = centre.x(), centre.y()
    if not (-180 <= lon <= 180 and -90 <= lat <= 90):
        raise ValueError("Unable to determine a suitable projected CRS for the DEM.")
    if lat >= 84:
        epsg = 3413
    elif lat < -80:
        epsg = 3031
    else:
        zone = max(1, min(60, int((lon+180)//6)+1))
        epsg = (32600 if lat >= 0 else 32700) + zone
    out = QgsCoordinateReferenceSystem(f"EPSG:{epsg}")
    if not out.isValid():
        raise ValueError("Unable to create the metric working CRS.")
    return out


def _open_layer(layer):
    if layer.providerType() != "gdal":
        raise ValueError("Select a GDAL raster DEM (e.g. GeoTIFF). A web map/image is not a numeric DEM.")
    try:
        dataset = gdal.OpenEx(layer.source(), gdal.OF_RASTER | gdal.OF_READONLY)
    except RuntimeError:
        dataset = None
    if dataset is None:
        raise ValueError("GDAL could not read the selected project raster. Export it as a local GeoTIFF first.")
    return dataset


def _write_metric_dem(layer, s, folder, project, progress):
    src = _open_layer(layer)
    if not 1 <= s.band <= src.RasterCount:
        raise ValueError("Invalid DEM band.")
    b = src.GetRasterBand(s.band)
    if gdal.DataTypeIsComplex(b.DataType):
        raise ValueError("A complex-valued raster is not a DEM.")
    gt = src.GetGeoTransform(can_return_null=True)
    if gt is None:
        raise ValueError("The DEM has no affine georeferencing.")
    if not layer.crs().isValid():
        raise ValueError("Set the DEM CRS in QGIS before extracting contours.")
    target_crs = metric_crs(layer, project)
    # Normalize source band, scale/offset, explicit masks and the project
    # provider's user-defined NoData ranges. Work in strips to limit memory.
    reproject = target_crs != layer.crs() or abs(gt[2]) > 1e-12 or abs(gt[4]) > 1e-12 or gt[1] <= 0 or gt[5] >= 0
    path = folder / "dem_elevation_m.tif"
    normalized = folder / "_normalized.tif" if reproject else path
    opts = ["TILED=YES", "COMPRESS=DEFLATE", "PREDICTOR=3", "BIGTIFF=IF_SAFER"]
    out = gdal.GetDriverByName("GTiff").Create(str(normalized), src.RasterXSize, src.RasterYSize, 1, gdal.GDT_Float64, options=opts)
    if out is None:
        raise RuntimeError("Could not create working DEM.")
    out.SetGeoTransform(gt)
    out.SetProjection(layer.crs().toWkt())
    ob = out.GetRasterBand(1)
    ob.SetNoDataValue(NODATA)
    ob.SetUnitType("m")
    factor = 0.3048 if s.z_units == "ft" else 1.0
    scale = b.GetScale()
    offset = b.GetOffset()
    scale = 1.0 if scale is None else scale
    offset = 0.0 if offset is None else offset
    source_nd = b.GetNoDataValue()
    mask = b.GetMaskBand()
    all_valid = bool(b.GetMaskFlags() & gdal.GMF_ALL_VALID)
    ranges = layer.dataProvider().userNoDataValues(s.band)
    # Keep the peak strip allocation modest even for wide rasters.
    rows = max(1, min(256, 1_000_000 // max(1, src.RasterXSize)))
    valid_count = 0
    for y in range(0, src.RasterYSize, rows):
        _check(progress, 2+20*y/src.RasterYSize, "Preparing DEM and checking NoData…")
        height = min(rows, src.RasterYSize-y)
        a = b.ReadAsArray(0, y, src.RasterXSize, height).astype(np.float64)
        ok = np.isfinite(a)
        if not all_valid:
            ok &= mask.ReadAsArray(0, y, src.RasterXSize, height) != 0
        if source_nd is not None and math.isfinite(source_nd):
            ok &= a != source_nd
        a = a * scale + offset
        for r in ranges:
            lower = a >= r.min() if r.bounds() in (QgsRasterRange.IncludeMin, QgsRasterRange.IncludeMinAndMax) else a > r.min()
            upper = a <= r.max() if r.bounds() in (QgsRasterRange.IncludeMax, QgsRasterRange.IncludeMinAndMax) else a < r.max()
            ok &= ~(lower & upper)
        a *= factor
        ok &= np.isfinite(a)
        if np.any(a[ok] == NODATA):
            raise ValueError("An elevation collides with the working NoData sentinel.")
        valid_count += int(ok.sum())
        a[~ok] = NODATA
        ob.WriteArray(a, 0, y)
    ob.FlushCache()
    ob = None
    out = None
    mask = None
    b = None
    src = None
    if not valid_count:
        raise ValueError("The selected DEM band contains no valid elevation pixels.")
    if reproject:
        _check(progress, 23, "Reprojecting DEM to a metric grid…")
        warped = gdal.Warp(str(path), str(normalized), format="GTiff",
                           dstSRS=target_crs.toWkt(), resampleAlg="bilinear",
                           srcNodata=NODATA, dstNodata=NODATA,
                           outputType=gdal.GDT_Float64, creationOptions=opts,
                           callback=_callback(progress, 23, 35, "Reprojecting DEM…"))
        if warped is None:
            _check(progress, 35, "Reprojecting DEM…")
            raise RuntimeError("DEM reprojection failed.")
        warped.GetRasterBand(1).SetUnitType("m")
        warped = None
        normalized.unlink(missing_ok=True)
    dem = gdal.Open(str(path))
    band = dem.GetRasterBand(1)
    _check(progress, 36, "Calculating elevation range…")
    stats = band.ComputeStatistics(False, callback=_callback(progress, 36, 40, "Calculating elevation range…"))
    _check(progress, 40, "Calculating elevation range…")
    if stats is None or not all(math.isfinite(x) for x in stats[:2]):
        raise ValueError("The working DEM contains no valid elevations.")
    zmin, zmax = stats[:2]
    grid = dem.GetGeoTransform()
    return path, dem, target_crs, zmin, zmax, reproject, abs(grid[1]), abs(grid[5])


def is_index(elevation, interval, base, every):
    k = (elevation - base)/interval
    return int(round(k)) % every == 0


def smooth_points(points, tolerance, iterations):
    """Adaptive Chaikin corner cutting, with a conservative displacement bound.

    At each corner the trimmed endpoints are at equal fractions of the two
    adjacent segments (at most 1/4 of each). The maximum displacement between
    the old corner path and its replacement chord is bounded by the distance
    of the corner to that chord: linear interpolation gives a correspondence
    between both paths. Each pass gets tolerance/iterations; their bounds add.
    Open endpoints and closed-loop topology are retained.
    """
    p = np.asarray(points, dtype=np.float64)
    if len(p) < 3 or tolerance <= 0 or iterations <= 0:
        return p.copy(), 0.0
    # Remove consecutive duplicates before constructing local corner chords.
    p = p[np.r_[True, np.any(np.diff(p, axis=0) != 0, axis=1)]]
    closed = len(p) >= 4 and np.array_equal(p[0], p[-1])
    if closed:
        p = p[:-1]
    if len(p) < 3:
        if closed:
            p = np.vstack([p, p[0]])
        return p, 0.0
    budget = tolerance / iterations
    total_bound = 0.0
    for _ in range(iterations):
        corners = p if closed else p[1:-1]
        previous = np.roll(p, 1, axis=0) if closed else p[:-2]
        following = np.roll(p, -1, axis=0) if closed else p[2:]
        a = 0.25 * (previous - corners)
        b = 0.25 * (following - corners)
        d = b-a
        norm2 = np.sum(d*d, axis=1)
        proj = np.divide(-np.sum(a*d, axis=1), norm2,
                         out=np.zeros_like(norm2), where=norm2 > 0)
        proj = np.clip(proj, 0.0, 1.0)
        distance = np.linalg.norm(a + proj[:, None]*d, axis=1)
        ratio = np.minimum(1.0, np.divide(budget, distance,
                            out=np.ones_like(distance), where=distance > 0))
        # Keep truly collinear vertices to avoid doubling straight segments.
        change = distance > 1e-10
        if not np.any(change):
            break
        first = corners + a*ratio[:, None]
        second = corners + b*ratio[:, None]
        pair = np.empty((len(corners), 2, 2), dtype=np.float64)
        pair[:, 0] = np.where(change[:, None], first, corners)
        pair[:, 1] = second
        keep = np.column_stack((np.ones(len(corners), dtype=bool), change)).ravel()
        inner = pair.reshape(-1, 2)[keep]
        p = inner if closed else np.vstack([p[0], inner, p[-1]])
        total_bound += float(np.max(distance[change]*ratio[change]))
    if closed:
        p = np.vstack([p, p[0]])
    return p, total_bound


def _create_fields(layer, styled):
    for name, kind in [("contour_id", ogr.OFTInteger64), ("elevation", ogr.OFTReal), ("is_index", ogr.OFTInteger)]:
        layer.CreateField(ogr.FieldDefn(name, kind))
    if styled:
        layer.CreateField(ogr.FieldDefn("smooth_m", ogr.OFTReal))
        layer.CreateField(ogr.FieldDefn("status", ogr.OFTString))
        for name, kind in [
            ("length_m", ogr.OFTReal), ("loop_area_m2", ogr.OFTReal),
            ("flat_pct", ogr.OFTReal), ("slope_valid_pct", ogr.OFTReal),
            ("keep_contour", ogr.OFTInteger), ("filter_reason", ogr.OFTString),
        ]:
            if layer.CreateField(ogr.FieldDefn(name, kind)) != 0:
                raise RuntimeError(f"Unable to create readability field {name}.")


def _feature_for_index(fid, geom):
    f = QgsFeature(fid)
    f.setGeometry(geom)
    return f


def _write_contours(dem, s, crs, path, zmin, zmax, progress, sampler=None):
    # Avoid accidental generation of an impractical number of contour levels.
    levels = (zmax-zmin)/s.interval
    if levels > 20000:
        raise ValueError("More than 20,000 elevation levels requested. Increase contour interval.")
    srs = osr.SpatialReference()
    srs.ImportFromWkt(crs.toWkt())
    srs.SetAxisMappingStrategy(osr.OAMS_TRADITIONAL_GIS_ORDER)
    ds = ogr.GetDriverByName("GPKG").CreateDataSource(str(path))
    if ds is None:
        raise RuntimeError("Unable to create contour GeoPackage.")
    raw = ds.CreateLayer("contours_original", srs, ogr.wkbLineString)
    _create_fields(raw, False)
    _check(progress, 41, "Extracting original elevation contours…")
    result = gdal.ContourGenerateEx(
        dem.GetRasterBand(1), raw,
        options=[f"LEVEL_INTERVAL={s.interval:.17g}", f"LEVEL_BASE={s.base:.17g}",
                 f"NODATA={NODATA:.17g}", "ID_FIELD=0", "ELEV_FIELD=1"],
        callback=_callback(progress, 41, 65, "Extracting original elevation contours…"))
    _check(progress, 65, "Classifying index contours…")
    if result != 0:
        raise RuntimeError(f"GDAL contour extraction failed (error {result}).")
    n = raw.GetFeatureCount()
    raw.StartTransaction()
    records = {}
    index = QgsSpatialIndex()
    raw.ResetReading()
    for i, feat in enumerate(raw):
        if i % 200 == 0:
            _check(progress, 65+5*i/max(1,n), "Classifying index contours…")
        fid = feat.GetFID()
        elevation = float(feat.GetField("elevation"))
        cls = int(is_index(elevation, s.interval, s.base, s.index_every))
        feat.SetField("is_index", cls)
        if raw.SetFeature(feat) != 0:
            raise RuntimeError("Could not update contour index classification.")
        og = feat.GetGeometryRef()
        if og is None:
            continue
        geom = QgsGeometry()
        geom.fromWkb(bytes(og.ExportToWkb()))
        if geom.isEmpty():
            continue
        records[fid] = (int(feat.GetField("contour_id")), elevation, cls, geom)
        index.addFeature(_feature_for_index(fid, geom))
    raw.CommitTransaction()
    styled = ds.CreateLayer("contours_cartographic", srs, ogr.wkbLineString)
    _create_fields(styled, True)
    styled.StartTransaction()
    # Sequentially replace raw geometry in the index only after acceptance.
    # This prevents a later smoothed line from crossing an earlier accepted one.
    current = {fid: item[3] for fid, item in records.items()}
    smoothed = retained = filtered = 0
    for i, (fid, (cid, elevation, cls, geom)) in enumerate(records.items()):
        if i % 20 == 0:
            _check(progress, 70+23*i/max(1,len(records)), "Smoothing, validating and filtering contours…")
        candidate = geom
        bound = 0.0
        status = "original" if not s.iterations or not s.tolerance else "unchanged"
        if status != "original" and geom.isGeosValid():
            xy = np.array([(p.x(), p.y()) for p in geom.asPolyline()])
            if len(xy) >= 3:
                points, bound = smooth_points(xy, s.tolerance, s.iterations)
                if bound > 0:
                    candidate = QgsGeometry.fromPolylineXY([QgsPointXY(float(x), float(y)) for x,y in points])
                    if (candidate.isEmpty() or not candidate.isSimple()
                            or not candidate.isGeosValid()):
                        status = "retained_invalid"
                    else:
                        # Same-elevation saddles may legitimately touch; reject
                        # intersections between different elevation levels.
                        intersects = any(
                            other != fid and
                            abs(records[other][1]-elevation) > s.interval*1e-7 and
                            candidate.intersects(current[other])
                            for other in index.intersects(candidate.boundingBox())
                        )
                        status = "retained_crossing" if intersects else "smoothed"
                    if status == "smoothed":
                        index.deleteFeature(_feature_for_index(fid, geom))
                        index.addFeature(_feature_for_index(fid, candidate))
                        current[fid] = candidate
                        smoothed += 1
                    else:
                        candidate, bound = geom, 0.0
                        retained += 1
        # Filter from the original geometry: smoothing never changes the
        # visibility decision. Retain every styled geometry for restoration.
        length, area, flat_pct, valid_pct, reason = classify(geom, cls, s, sampler)
        filtered += bool(reason)
        new = ogr.Feature(styled.GetLayerDefn())
        new.SetField("contour_id", cid)
        new.SetField("elevation", elevation)
        new.SetField("is_index", cls)
        new.SetField("smooth_m", bound)
        new.SetField("status", status)
        new.SetField("length_m", length)
        if area is not None:
            new.SetField("loop_area_m2", area)
        if flat_pct is not None:
            new.SetField("flat_pct", flat_pct)
            new.SetField("slope_valid_pct", valid_pct)
        new.SetField("keep_contour", int(not reason))
        new.SetField("filter_reason", reason or "kept")
        new.SetGeometry(ogr.CreateGeometryFromWkb(bytes(candidate.asWkb())))
        if styled.CreateFeature(new) != 0:
            raise RuntimeError("Unable to write cartographic contour.")
    styled.CommitTransaction()
    styled = raw = None
    ds = None
    return len(records), smoothed, retained, filtered


def generate(layer, settings, folder, project=None, progress=None):
    """Create the contour GeoPackage and optionally an aligned persistent hillshade."""
    validate(settings)
    project = project or QgsProject.instance()
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    _check(progress, 0, "Opening project DEM…")
    gpkg = folder / "contours.gpkg"
    if gpkg.exists():
        raise ValueError("A contour GeoPackage already exists in this folder.")
    # Keep a temporary normalized DEM for contour extraction and optional relief.
    # Only the requested output hillshade is retained; the source DEM is unchanged.
    hillshade = None
    with tempfile.TemporaryDirectory(prefix="_working_", dir=folder) as temp:
        path, dem, crs, zmin, zmax, reprojected, dx, dy = _write_metric_dem(
            layer, settings, Path(temp), project, progress)
        sampler = None
        slope_ds = None
        try:
            if settings.filter_flat:
                _check(progress, 40, "Calculating terrain slope for flat-area filtering…")
                # GDAL Horn slope in degrees, with metre elevations and a
                # metre-projected grid; do not infer slope at NoData edges.
                slope_ds = gdal.DEMProcessing(
                    str(Path(temp) / "slope.tif"), dem, "slope", format="GTiff",
                    alg="Horn", slopeFormat="degree", scale=1.0, computeEdges=False,
                    creationOptions=["TILED=YES", "COMPRESS=DEFLATE", "BIGTIFF=IF_SAFER"],
                    callback=_callback(progress, 40, 41, "Calculating terrain slope…"))
                _check(progress, 41, "Calculating terrain slope…")
                if slope_ds is None:
                    raise RuntimeError("Unable to calculate terrain slope.")
                sampler = SlopeSampler(slope_ds)
            count, smoothed, retained, filtered = _write_contours(
                dem, settings, crs, gpkg, zmin, zmax, progress, sampler)
            if settings.add_hillshade:
                _check(progress, 93, "Generating soft hillshade from the DEM…")
                hillshade = write_hillshade(
                    dem, settings, folder / "hillshade.tif",
                    _callback(progress, 93, 96, "Generating soft hillshade…"))
                _check(progress, 96, "Hillshade complete…")
                if hillshade is None:
                    raise RuntimeError("Unable to generate hillshade.")
        finally:
            if sampler is not None:
                sampler.close()
            slope_ds = None
            dem = None
    _check(progress, 96, "Preparing contour layer styling…")
    return Result(folder, gpkg, crs, zmin, zmax, count,
                  smoothed, retained, filtered, reprojected, layer.name(), dx, dy, hillshade)


def generate_hillshade_only(layer, settings, folder, project=None, progress=None):
    """Create just the relief raster for use with previously generated contours."""
    validate_relief(settings)
    if settings.z_units not in ("m", "ft"):
        raise ValueError("Select metre or foot elevation units.")
    project = project or QgsProject.instance()
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    _check(progress, 0, "Opening project DEM…")
    with tempfile.TemporaryDirectory(prefix="_working_", dir=folder) as temp:
        path, dem, crs, zmin, zmax, reprojected, dx, dy = _write_metric_dem(
            layer, settings, Path(temp), project, progress)
        try:
            _check(progress, 41, "Generating soft hillshade from the DEM…")
            hillshade = write_hillshade(dem, settings, folder / "hillshade.tif",
                _callback(progress, 41, 96, "Generating soft hillshade…"))
            _check(progress, 96, "Preparing relief layer styling…")
            if hillshade is None:
                raise RuntimeError("Unable to generate hillshade.")
        finally:
            dem = None
    return hillshade
