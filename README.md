# TopoContour V1 — QGIS plugin

TopoContour extracts topographic contours from a numeric DEM already loaded in the current QGIS project. It adds an editable, styled vector contour layer to the project and an aligned soft hillshade raster by default. It does not create print layouts, PDFs, PNG maps, or a new project.

## Install and run

1. Open QGIS → Plugins → Manage and Install Plugins → Install from ZIP.
2. Select the TopoContour ZIP. Disable or uninstall the earlier Contour Layer plugin first; TopoContour has a new plugin ID and both versions can otherwise coexist. Existing saved contour layers and their data are not removed.
3. Load/select a georeferenced numeric DEM in the Layers panel.
4. Open Raster → TopoContour → Generate contour layer.
5. Configure the contour parameters and choose **Generate contours + hillshade**. The checkbox above the buttons is enabled by default and can be unchecked for contour-only generation.

The resulting layer is placed above existing layers and selected. The source DEM and existing project file are unchanged. Save the project normally to retain the contour layer and its symbology.

## Parameters

| Setting | Meaning |
|---|---|
| DEM | A numeric GDAL raster already in the current QGIS project |
| Band | Elevation band |
| Vertical units | Metres or feet; feet are converted to metres |
| Contour interval | Vertical step in metres |
| Base elevation | Contour levels = base + k × interval, where k is an integer |
| Index every N contours | Levels for which k mod N = 0 are classified as index contours |
| Smoothing tolerance | Maximum cumulative geometric displacement bound in the horizontal working CRS, in metres |
| Iterations | 0–4 adaptive corner cutting passes; 0 disables smoothing |
| Line colouring | Topographic brown, grayscale, light for dark backgrounds, or black for classic topographic maps |
| Labels | Index only, all contours or none |
| Also add original contours | Optional; adds the raw layer (hidden by default) for analysis |
| Layer data folder | Stores a permanent GeoPackage, defaulting to project home if available; otherwise the user's home directory |

For a 5 m grid, a 10 m contour interval, an index every 5 lines (50 m), and 2.5 m smoothing tolerance are example settings. Choose vertical contour interval from the DEM vertical accuracy, the terrain and intended scale, not just horizontal pixel size. The suggested smoothing tolerance is half the smaller metric DEM pixel dimension. All layer styles can be edited in QGIS.

## Readability filters (optional)

In the Readability filters tab, enable one or both filters. They are off by default to preserve the original workflow.

| Option | Test applied to original contour geometry |
|---|---|
| Minimum line length (m) | Hide contours shorter than the threshold; zero switches this test off |
| Minimum closed-loop area (m²) | Hide simple closed loops enclosing less than the threshold; does not apply to open lines |
| Maximum terrain slope (°) | Flat fragment test: at least 80% of equal-distance samples must have valid DEM slope at or below this value |
| Maximum line length (m) | Flat-terrain test applies only to lines no longer than this threshold; enter 0 to evaluate any length |
| Keep all index contours | Protects index contours against all readability filters; enabled by default |

Click **Use DEM-based starting settings** to enable both filters and choose starting thresholds: minimum line length = 10 times the larger metric cell dimension, minimum loop area = 25 times cell area, maximum flat-fragment length = 40 times the larger cell dimension, and slope threshold = 5°. For a 5 m DEM these are 50 m, 625 m², and 200 m. In non-metric CRS the button estimates cell size at the DEM centre (falling back to 5 m if unavailable). These are cartographic generalization starting points, not universal mapping standards.

The flat-area filter uses a temporary GDAL Horn slope raster in degrees, aligned with the metre-based working DEM with no extra edge interpolation. Equal-distance samples are taken along each eligible original line, normally at half-cell spacing, with 3–512 samples per contour. NoData/outside samples are not classified as flat. With a positive length limit, this suppresses clutter while keeping long contours even on flat terrain. With a zero length limit, long low-gradient contours may also be hidden. It does not infer that every suppressed contour is a DEM error, split long lines, or alter the source terrain.

Each filter stores its result in the cartographic contour layer; all geometries remain in the GeoPackage. The project layer automatically uses the provider subset `"keep_contour" = 1`. Clear the filter via the layer's Properties → Source → Query Builder (or right-click → Filter, depending on QGIS version) to restore all contours. Re-run the plugin with different thresholds to create a different clean layer. The completion dialog reports how many contours were hidden.

For dark DEMs, choose **Light (dark background)** from Line colouring to use brighter neutral and pale-gold lines with a dark label halo.

## Automatic soft hillshade (optional to disable)

Soft hillshade is generated automatically in the same run as the contour layer. The **Automatically generate soft hillshade with contours** checkbox is visible below every tab and enabled by default. Open the **Terrain relief** tab to adjust its appearance. Uncheck the option to generate only contours. If the project already contains contours, the **Generate hillshade only** button prepares the relief without extracting contours again; the result is inserted above its source DEM so overlays already above the DEM remain visible.

| Setting | Meaning |
|---|---|
| Illumination | Multidirectional (default), or Directional |
| Relief strength (%) | Pale grayscale contrast; 0 is white and 100 is full grayscale |
| Layer opacity (%) | Opacity of the raster over underlying project layers |
| Light azimuth (°) | Directional illumination only; 315° is northwest |
| Light altitude (°) | Angle above the horizon; 45° default |
| Vertical exaggeration | Scales relief slopes for display only; 1.0 uses true metric elevation scale |

For a subtle topographic map with dark index contours and labels, start with multidirectional illumination, 35% strength, 100% opacity, 45° altitude, and 1.0 exaggeration. Use **Black (topographic map)** or **Grayscale** contours. The hillshade is generated by GDAL's Horn algorithm on the same normalized metre-based working DEM grid used by the contour extraction, including conversion from feet where selected. A losslessly compressed byte GeoTIFF stores original illumination values (0 NoData; 1–255 valid). QGIS uses a reversible light monochrome ramp and bilinear display resampling to soften the rendering; it does not smooth the DEM or change the contour geometry, label elevations, or index classification. Near NoData boundaries, GDAL can estimate neighboring slopes from available cells while respecting the invalid centre cells. Map visualization improves, but actual elevation and positional accuracy do not increase.

The default setting is enabled; uncheck it to retain the contour-only workflow. Each output is a separate editable QGIS layer and can be toggled, moved, or restyled. To adjust an installed shade, use QGIS layer Properties → Symbology (contrast/color ramp) and Transparency (opacity), or generate another relief with the plugin.

## Stored layers

Each contour run creates a uniquely named subdirectory with a `contours.gpkg` file, the permanent source of the contour layer; when relief is enabled (the default), it also contains `hillshade.tif`. A hillshade-only run stores only `hillshade.tif`. The plugin does not export a PDF, PNG map, QML or DEM copy. Any DEM working files are temporary and deleted after extraction. Keep the generated files with the project so its layers can be reopened.

- `contours_cartographic`: default visible output with contour ID, elevation (m), index classification (0/1), conservative displacement bound (`smooth_m`), and smoothing status. New fields: `length_m`, `loop_area_m2` (NULL for open or nonsimple lines), `flat_pct`, `slope_valid_pct` (NULL if not evaluated), `keep_contour` (1 visible/0 hidden), and `filter_reason`.
- `contours_original`: original extraction kept in the same GeoPackage for analysis; only added to the Layers panel if explicitly selected.

## Geometry and cartographic behaviour

Band scale/offset, source masks/NoData, QGIS user-defined NoData ranges and elevation units are accounted for. A north-up metre-based projected DEM is processed on its existing grid. A geographic, non-metre, or rotated grid is transformed to a north-up metric grid using bilinear resampling. An appropriate UTM zone is selected from the dataset centre (polar stereographic for polar areas). For a large region spanning zones or a special projection requirement, prepare a suitable projected DEM in QGIS before running.

GDAL extracts the original contours from the working raster. Adaptive Chaikin-style smoothing cuts corners by up to one-quarter of adjacent segment lengths; each iteration has a share of the requested tolerance. The calculated local displacements are summed to obtain a conservative cumulative bound. Open endpoints are fixed; closed lines stay closed. A proposed smooth line is rejected if its geometry is invalid, self-intersecting or intersects a different elevation contour. Same elevation lines may touch at saddles.

The style uses thin intermediate and thicker index lines and curved elevation labels with a light halo, following common topographic-map conventions. It is not certified against a particular national mapping standard. Smoothed contours are for cartographic presentation; raw contours and the DEM should be used for precise analytical work. The projected tolerance is not exact geodesic ground distance. Near NoData or raster boundaries the generalized line can depart from the precise source elevation.

Large contour collections can consume significant RAM because geometries are indexed for intersection checks. Use a sensible interval or clip the DEM to the intended mapping area. The plugin refuses more than 20,000 potential contour levels.

## Verification

Tested with QGIS 3.40.6 and GDAL 3.10.3, using synthetic DEMs. Checks include one styled layer when automatic hillshade is disabled, no layout/export, project save/reopen with persisted styling and labels, optional original layer, index and nonzero base classification, projected and geographic DEMs, geometry displacement, scale/offset, feet, NoData, flat DEM, zero smoothing, UI initialization, registration and cancellation. Readability tests additionally cover geometric threshold boundaries, index protection, the real DEM-derived slope filter, long-contour protection, persistent layer filtering, and recovery of hidden originals. The synthetic noisy plain/steep hill test produced 1,461 contours, of which 1,355 were hidden by the example combined filters with a 200 m length limit. A no-limit flat-terrain test additionally removes long low-gradient lines. Relief integration tests additionally verify byte-identical contour geometries and attributes with/without hillshade, NoData, exact raster grid and CRS alignment, saved project layer style and order, geographic DEM and feet conversion, directional and multidirectional modes, opacity, hillshade-only insertion, validation, cancellation, and automatic contour-plus-hillshade generation through the main dialog without visiting the relief tab. The user's QGIS 3.44.12 installation and production datasets have not been tested.

Run development tests from the directory containing TopoContour using QGIS's Python interpreter:
```bash
QT_QPA_PLATFORM=offscreen PYTHONPATH=. /usr/bin/python3 TopoContour/tests/test_geo.py
QT_QPA_PLATFORM=offscreen PYTHONPATH=. /usr/bin/python3 TopoContour/tests/test_more.py
QT_QPA_PLATFORM=offscreen PYTHONPATH=. /usr/bin/python3 TopoContour/tests/test_filters.py
QT_QPA_PLATFORM=offscreen PYTHONPATH=. /usr/bin/python3 TopoContour/tests/test_relief.py
```
