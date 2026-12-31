"""Native QGIS contour layer symbology and project insertion."""
from qgis.PyQt.QtGui import QColor, QFont
from qgis.core import (
    Qgis, QgsLineSymbol, QgsPalLayerSettings, QgsRuleBasedLabeling,
    QgsRuleBasedRenderer, QgsTextBufferSettings, QgsTextFormat, QgsVectorLayer,
)

from .relief import make_hillshade_layer

CONTOUR = "#795b3e"
INDEX = "#654426"
GRAY_CONTOUR = "#53585e"
GRAY_INDEX = "#292e32"


def colors(settings):
    if settings.palette == "Grayscale":
        return GRAY_CONTOUR, GRAY_INDEX
    if settings.palette == "Black (topographic map)":
        return "#202020", "#000000"
    if settings.palette == "Light (dark background)":
        return "#c3c0b3", "#f7deaf"
    return CONTOUR, INDEX


def _line(color, width):
    return QgsLineSymbol.createSimple({
        "line_color": color, "line_width": str(width),
        "line_width_unit": "MM", "joinstyle": "round", "capstyle": "round",
    })


def _elevation_text(value):
    return f"{value:,.4f}".rstrip("0").rstrip(".")


def style_contours(layer, settings):
    minor, major = colors(settings)
    root = QgsRuleBasedRenderer.Rule(None)
    for cls, col, width, label in [
        (0, minor, 0.13, f"Intermediate · {_elevation_text(settings.interval)} m"),
        (1, major, 0.32, f"Index · {_elevation_text(settings.interval*settings.index_every)} m"),
    ]:
        rule = QgsRuleBasedRenderer.Rule(_line(col, width))
        rule.setFilterExpression(f'"is_index" = {cls}')
        rule.setLabel(label)
        root.appendChild(rule)
    layer.setRenderer(QgsRuleBasedRenderer(root))
    if settings.labels == "None":
        layer.setLabelsEnabled(False)
        return
    root_label = QgsRuleBasedLabeling.Rule(None)
    classes = [1] if settings.labels == "Index only" else [0,1]
    # Elevation is numeric; decimal places reflect the user-entered interval
    # and base, instead of rounding contour labels to integer values.
    decimals = max(len(f"{v:.4f}".rstrip("0").split(".")[-1])
                   for v in (settings.interval, settings.base))
    for cls in classes:
        pal = QgsPalLayerSettings()
        pal.fieldName = f'format_number("elevation", {decimals})'
        pal.isExpression = True
        pal.placement = QgsPalLayerSettings.Curved
        ls = pal.lineSettings()
        ls.setPlacementFlags(Qgis.LabelLinePlacementFlag.OnLine | Qgis.LabelLinePlacementFlag.MapOrientation)
        pal.setLineSettings(ls)
        pal.repeatDistance = 70 if cls else 90
        pal.repeatDistanceUnit = Qgis.RenderUnit.Millimeters
        fmt = QgsTextFormat()
        font = QFont("DejaVu Sans")
        font.setBold(bool(cls))
        fmt.setFont(font)
        fmt.setSize(9 if cls else 7)
        fmt.setColor(QColor(major if cls else minor))
        buffer = QgsTextBufferSettings()
        buffer.setEnabled(True)
        buffer.setSize(0.65 if cls else 0.5)
        buffer.setColor(QColor("#252525" if settings.palette == "Light (dark background)" else "#fffdf8"))
        fmt.setBuffer(buffer)
        pal.setFormat(fmt)
        pal.priority = 8 if cls else 4
        rule = QgsRuleBasedLabeling.Rule(pal, filterExp=f'"is_index" = {cls}',
                                       description="Index elevations" if cls else "Intermediate elevations")
        root_label.appendChild(rule)
    layer.setLabeling(QgsRuleBasedLabeling(root_label))
    layer.setLabelsEnabled(True)



def install_contours(project, result, settings):
    """Add the styled vector layer above existing layers without creating a layout.

    The GeoPackage is persistent, so a saved QGIS project retains the result.
    The original contour layer stays in the same GeoPackage for analysis and
    is added to the project only if the user explicitly requests it.
    """
    prefix = f"Contours {_elevation_text(settings.interval)} m — {result.source_name}"
    layer = QgsVectorLayer(
        f"{result.gpkg}|layername=contours_cartographic", prefix, "ogr")
    if not layer.isValid():
        raise RuntimeError("Unable to load the contour layer into QGIS.")
    style_contours(layer, settings)
    # A provider filter hides rejected contours and their labels immediately.
    # Clearing Layer Properties > Source > Query Builder restores the full set.
    if settings.filter_small or settings.filter_flat:
        if not layer.setSubsetString('"keep_contour" = 1'):
            raise RuntimeError("Unable to apply contour readability filter.")
    layer.setCustomProperty("ContourLayer/filter_small", settings.filter_small)
    layer.setCustomProperty("ContourLayer/min_length_m", settings.min_length)
    layer.setCustomProperty("ContourLayer/min_area_m2", settings.min_area)
    layer.setCustomProperty("ContourLayer/filter_flat", settings.filter_flat)
    layer.setCustomProperty("ContourLayer/flat_slope_deg", settings.flat_slope)
    layer.setCustomProperty("ContourLayer/flat_max_length_m", settings.flat_max_length)
    layer.setCustomProperty("ContourLayer/protect_index", settings.protect_index)
    layer.setCustomProperty("ContourLayer/interval_m", settings.interval)
    layer.setCustomProperty("ContourLayer/index_interval_m", settings.interval * settings.index_every)
    layer.setCustomProperty("ContourLayer/base_m", settings.base)
    layer.setCustomProperty("ContourLayer/tolerance_m", settings.tolerance)
    layer.setCustomProperty("ContourLayer/source_dem", result.source_name)
    layer.setCustomProperty("ContourLayer/reprojected", result.reprojected)
    raw = None
    if settings.add_original:
        raw = QgsVectorLayer(
            f"{result.gpkg}|layername=contours_original",
            f"Original contours — {result.source_name}", "ogr")
        if not raw.isValid():
            raise RuntimeError("Unable to load original contours.")
        style_contours(raw, settings)
    shade = (make_hillshade_layer(result.hillshade, result.source_name, settings)
             if result.hillshade is not None else None)
    root = project.layerTreeRoot()
    added = []
    try:
        # Insert both explicitly at the top so the contour is above the DEM.
        project.addMapLayer(layer, False)
        added.append(layer.id())
        root.insertLayer(0, layer)
        if raw is not None:
            project.addMapLayer(raw, False)
            added.append(raw.id())
            node = root.insertLayer(1, raw)
            node.setItemVisibilityChecked(False)
        if shade is not None:
            project.addMapLayer(shade, False)
            added.append(shade.id())
            node = root.insertLayer(2 if raw is not None else 1, shade)
            node.setItemVisibilityChecked(True)
    except Exception:
        for layer_id in added:
            project.removeMapLayer(layer_id)
        raise
    return layer
