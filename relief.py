"""Soft shaded relief derived from the same metric DEM as the contours."""
from pathlib import Path
import math
from osgeo import gdal
from qgis.PyQt.QtGui import QColor
from qgis.core import (
    QgsRasterLayer, QgsRasterShader, QgsColorRampShader,
    QgsSingleBandPseudoColorRenderer, QgsBilinearRasterResampler,
)


def validate_relief(settings):
    for value, label, lo, hi in (
        (settings.relief_strength, "Relief strength (%)", 0, 100),
        (settings.relief_opacity, "Relief opacity (%)", 0, 100),
        (settings.relief_azimuth, "Light azimuth (degrees)", 0, 360),
        (settings.relief_altitude, "Light altitude (degrees)", 1, 90),
        (settings.relief_z_factor, "Vertical exaggeration", 0.01, 10),
    ):
        if not math.isfinite(value) or not lo <= value <= hi:
            raise ValueError(f"{label} must be between {lo} and {hi}.")
    if settings.relief_method not in ("Multidirectional", "Directional"):
        raise ValueError("Select a supported hillshade illumination method.")


def write_hillshade(dem, settings, path, callback=None):
    """Write GDAL byte hillshade on the identical metric grid, without editing DEM.

    The normalized working DEM already has metre elevations and a metre-based
    CRS. In GDAL's byte hillshade, zero denotes NoData and 1–255 valid relief.
    The pale display ramp is applied by QGIS, not baked into raster values.
    """
    validate_relief(settings)
    path = Path(path)
    if path.exists():
        raise ValueError("A hillshade raster already exists in this output folder.")
    opts = dict(
        format="GTiff", alg="Horn", band=1, scale=1.0,
        zFactor=settings.relief_z_factor,
        altitude=settings.relief_altitude, computeEdges=True,
        creationOptions=["TILED=YES", "COMPRESS=DEFLATE", "PREDICTOR=2", "BIGTIFF=IF_SAFER"],
        callback=callback,
    )
    if settings.relief_method == "Multidirectional":
        opts["multiDirectional"] = True
    else:
        opts["azimuth"] = settings.relief_azimuth % 360
    result = gdal.DEMProcessing(str(path), dem, "hillshade", **opts)
    if result is None:
        return None
    # Retain exact geotransform/projection supplied by the working DEM.
    if (result.RasterXSize != dem.RasterXSize or result.RasterYSize != dem.RasterYSize
            or result.GetGeoTransform() != dem.GetGeoTransform()):
        result = None
        raise RuntimeError("The hillshade is not aligned with the contour DEM.")
    result.FlushCache()
    result = None
    return path


def style_hillshade(layer, settings):
    """Map illumination (1–255) onto a pale neutral range, with true NoData."""
    shade_min = round(255 * (1.0 - settings.relief_strength / 100.0))
    shader_function = QgsColorRampShader(1.0, 255.0)
    shader_function.setColorRampType(QgsColorRampShader.Interpolated)
    shader_function.setColorRampItemList([
        QgsColorRampShader.ColorRampItem(1.0, QColor(shade_min, shade_min, shade_min), "Shadow"),
        QgsColorRampShader.ColorRampItem(255.0, QColor(255,255,255), "Light"),
    ])
    shader_function.setClip(True)
    shader = QgsRasterShader(1.0, 255.0)
    shader.setRasterShaderFunction(shader_function)
    renderer = QgsSingleBandPseudoColorRenderer(layer.dataProvider(), 1, shader)
    renderer.setClassificationMin(1.0)
    renderer.setClassificationMax(255.0)
    renderer.setOpacity(settings.relief_opacity / 100.0)
    layer.setRenderer(renderer)
    # Display resampling only; native raster cells and shade values stay intact.
    layer.resampleFilter().setZoomedInResampler(QgsBilinearRasterResampler())
    layer.resampleFilter().setZoomedOutResampler(QgsBilinearRasterResampler())
    layer.setCustomProperty("TopoContour/relief_strength", settings.relief_strength)
    layer.setCustomProperty("TopoContour/relief_opacity", settings.relief_opacity)
    layer.setCustomProperty("TopoContour/relief_method", settings.relief_method)
    layer.setCustomProperty("TopoContour/relief_azimuth", settings.relief_azimuth)
    layer.setCustomProperty("TopoContour/relief_altitude", settings.relief_altitude)
    layer.setCustomProperty("TopoContour/relief_z_factor", settings.relief_z_factor)


def make_hillshade_layer(path, source_name, settings):
    shade = QgsRasterLayer(str(path), f"Soft hillshade — {source_name}", "gdal")
    if not shade.isValid():
        raise RuntimeError("Unable to load the generated hillshade.")
    style_hillshade(shade, settings)
    return shade


def install_hillshade_only(project, path, source, settings):
    """Place hillshade above its source raster and below existing map overlays."""
    shade = make_hillshade_layer(path, source.name(), settings)
    root = project.layerTreeRoot()
    source_node = root.findLayer(source.id())
    parent, index = root, 0
    if source_node is not None:
        parent = source_node.parent()
        index = parent.children().index(source_node)
    try:
        project.addMapLayer(shade, False)
        node = parent.insertLayer(index, shade)
        node.setItemVisibilityChecked(True)
    except Exception:
        project.removeMapLayer(shade.id())
        raise
    return shade
