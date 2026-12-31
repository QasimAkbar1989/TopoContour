"""Small dialog using the active QGIS project's raster layers."""
from pathlib import Path
import math
from qgis.PyQt.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFileDialog,
    QFormLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QMessageBox,
    QPushButton, QSpinBox, QVBoxLayout, QTabWidget, QWidget,
)
from qgis.core import Qgis, QgsMapLayerProxyModel, QgsRasterLayer, QgsProject, QgsCoordinateTransform, QgsPointXY
from qgis.gui import QgsMapLayerComboBox
from .engine import Settings, metric_crs


def decimal(value, low, high, decimals=2):
    item = QDoubleSpinBox()
    item.setDecimals(decimals)
    item.setRange(low, high)
    item.setValue(value)
    item.setKeyboardTracking(False)
    return item


class TopoContourDialog(QDialog):
    def __init__(self, iface):
        super().__init__(iface.mainWindow())
        self.setWindowTitle("TopoContour V1")
        self.setMinimumWidth(530)
        self.resize(600, 650)
        main = QVBoxLayout(self)
        self.tabs = QTabWidget()
        main.addWidget(self.tabs)
        settings_page = QWidget()
        settings_layout = QVBoxLayout(settings_page)
        self.tabs.addTab(settings_page, "Contour settings")
        group = QGroupBox("Elevation model")
        form = QFormLayout(group)
        self.dem = QgsMapLayerComboBox()
        self.dem.setFilters(QgsMapLayerProxyModel.RasterLayer)
        self.dem.setAllowEmptyLayer(True)
        self.band = QSpinBox()
        self.band.setMinimum(1)
        self.units = QComboBox()
        self.units.addItems(["Metres (m)", "Feet (ft) — converted to metres"])
        self.grid = QLabel()
        self.grid.setWordWrap(True)
        form.addRow("DEM in current QGIS project", self.dem)
        form.addRow("Elevation band", self.band)
        form.addRow("Vertical units", self.units)
        form.addRow(self.grid)
        settings_layout.addWidget(group)

        group = QGroupBox("Contour geometry")
        form = QFormLayout(group)
        self.interval = decimal(10, .0001, 1000000, 4)
        self.interval.setSuffix(" m")
        self.base = decimal(0, -1000000, 1000000, 4)
        self.base.setSuffix(" m")
        self.every = QSpinBox()
        self.every.setRange(1,100)
        self.every.setValue(5)
        self.index_value = QLabel()
        self.tolerance = decimal(2.5, 0, 1000000, 3)
        self.tolerance.setSuffix(" m")
        self.iterations = QSpinBox()
        self.iterations.setRange(0,4)
        self.iterations.setValue(2)
        self.interval.valueChanged.connect(self.update_index)
        self.every.valueChanged.connect(self.update_index)
        self.interval.setToolTip("Vertical elevation difference between successive contour lines.")
        self.base.setToolTip("Elevation origin: levels = base + k × interval.")
        self.tolerance.setToolTip("Maximum cumulative horizontal displacement bound; 0 preserves raw geometry.")
        self.iterations.setToolTip("Adaptive corner-cutting passes; 0 disables smoothing.")
        form.addRow("Contour interval", self.interval)
        form.addRow("Base elevation", self.base)
        form.addRow("Index every N contours", self.every)
        form.addRow("Index contour interval", self.index_value)
        form.addRow("Smoothing tolerance", self.tolerance)
        form.addRow("Smoothing iterations", self.iterations)
        settings_layout.addWidget(group)

        group = QGroupBox("Contour symbology")
        form = QFormLayout(group)
        self.palette = QComboBox()
        self.palette.addItems(["Topographic brown", "Grayscale", "Light (dark background)", "Black (topographic map)"])
        self.labels = QComboBox()
        self.labels.addItems(["Index only", "All contours", "None"])
        self.add_original = QCheckBox("Also add original (unsmoothed) contours")
        self.add_original.setChecked(False)
        form.addRow("Line colouring", self.palette)
        form.addRow("Elevation labels", self.labels)
        form.addRow("", self.add_original)
        settings_layout.addWidget(group)

        settings_layout.addStretch()

        # Filtering is optional so the unfiltered extraction remains available.
        filter_page = QWidget()
        filter_layout = QVBoxLayout(filter_page)
        self.tabs.addTab(filter_page, "Readability filters")
        explanation = QLabel(
            "Reduce clutter without deleting contours. The original and hidden "
            "contours remain available in the GeoPackage.")
        explanation.setWordWrap(True)
        filter_layout.addWidget(explanation)

        self.small_group = QGroupBox("Hide small contour features")
        self.small_group.setCheckable(True)
        self.small_group.setChecked(False)
        form = QFormLayout(self.small_group)
        self.min_length = decimal(50, 0, 10000000, 2)
        self.min_length.setSuffix(" m")
        self.min_area = decimal(625, 0, 1e12, 2)
        self.min_area.setSuffix(" m²")
        self.min_length.setToolTip("Hide contours shorter than this length. 0 disables the length test.")
        self.min_area.setToolTip("Hide only closed contour loops with enclosed area below this threshold. 0 disables the area test.")
        form.addRow("Minimum line length", self.min_length)
        form.addRow("Minimum closed-loop area", self.min_area)
        filter_layout.addWidget(self.small_group)

        self.flat_group = QGroupBox("Hide contours in flat terrain")
        self.flat_group.setCheckable(True)
        self.flat_group.setChecked(False)
        form = QFormLayout(self.flat_group)
        self.flat_slope = decimal(5, 0, 90, 1)
        self.flat_slope.setSuffix("°")
        self.flat_max = decimal(200, 0, 10000000, 2)
        self.flat_max.setSuffix(" m")
        self.flat_slope.setToolTip("Suppress eligible short contours only if at least 80% of length samples have a valid slope at or below this threshold.")
        self.flat_max.setToolTip("0 removes the length limit: contours of any length may be hidden if sufficiently flat.")
        form.addRow("Maximum terrain slope", self.flat_slope)
        form.addRow("Maximum line length (0 = all)", self.flat_max)
        note = QLabel("At least 80% of the sampled line must be at or below the slope threshold. Set maximum length to 0 to also hide long contours on flat terrain.")
        note.setWordWrap(True)
        form.addRow(note)
        filter_layout.addWidget(self.flat_group)

        self.protect_index = QCheckBox("Keep all index contours")
        self.protect_index.setChecked(True)
        self.protect_index.setToolTip("Protect index contours from every readability filter, even if they are very small.")
        filter_layout.addWidget(self.protect_index)
        self.suggest = QPushButton("Use DEM-based starting settings")
        self.suggest.setToolTip("Set thresholds from the DEM cell size and enable both filters. Adjust to the map scale and terrain.")
        self.suggest.clicked.connect(self.suggest_filters)
        filter_layout.addWidget(self.suggest)
        filter_layout.addStretch()

        # Relief is optional and independent of contour extraction and filters.
        self.hillshade_only = False
        relief_page = QWidget()
        relief_layout = QVBoxLayout(relief_page)
        self.tabs.addTab(relief_page, "Terrain relief")

        group = QGroupBox("Hillshade appearance")
        form = QFormLayout(group)
        self.relief_method = QComboBox()
        self.relief_method.addItems(["Multidirectional", "Directional"])
        self.relief_strength = QSpinBox()
        self.relief_strength.setRange(0,100)
        self.relief_strength.setValue(35)
        self.relief_strength.setSuffix(" %")
        self.relief_strength.setToolTip("Controls contrast of the shaded relief against white. 0% is white; 100% is full grayscale.")
        self.relief_opacity = QSpinBox()
        self.relief_opacity.setRange(0,100)
        self.relief_opacity.setValue(100)
        self.relief_opacity.setSuffix(" %")
        self.relief_azimuth = decimal(315, 0, 360, 1)
        self.relief_azimuth.setSuffix("°")
        self.relief_altitude = decimal(45, 1, 90, 1)
        self.relief_altitude.setSuffix("°")
        self.relief_z = decimal(1, .01, 10, 2)
        self.relief_z.setToolTip("Vertical exaggeration affects shading only. 1 uses the true metre-based elevation scale.")
        self.relief_azimuth.setEnabled(False)
        self.relief_method.currentTextChanged.connect(
            lambda method: self.relief_azimuth.setEnabled(method == "Directional"))
        form.addRow("Illumination", self.relief_method)
        form.addRow("Relief strength", self.relief_strength)
        form.addRow("Layer opacity", self.relief_opacity)
        form.addRow("Light azimuth", self.relief_azimuth)
        form.addRow("Light altitude", self.relief_altitude)
        form.addRow("Vertical exaggeration", self.relief_z)
        relief_layout.addWidget(group)
        relief_note = QLabel("Hillshade is generated automatically with contours unless disabled below. Recommended: multidirectional illumination, 35% strength and 100% opacity with Grayscale or Black contours. The hillshade shares the working DEM grid; contour elevations and geometry are not modified.")
        relief_note.setWordWrap(True)
        relief_layout.addWidget(relief_note)
        standalone_note = QLabel("Already have contours? Generate only the soft hillshade to avoid extracting contour lines again.")
        standalone_note.setWordWrap(True)
        relief_layout.addWidget(standalone_note)
        self.relief_only_button = QPushButton("Generate hillshade only")
        self.relief_only_button.clicked.connect(self.accept_hillshade)
        relief_layout.addWidget(self.relief_only_button)
        relief_layout.addStretch()

        # A persistent GeoPackage is the data source of the QGIS layer,
        # not a map export. Save next to the project when it has a home path.
        home = QgsProject.instance().homePath()
        directory = Path(home) if home and Path(home).is_dir() else Path.home()
        self.directory = QLineEdit(str(directory))
        browse = QPushButton("Browse…")
        browse.clicked.connect(self.browse)
        output = QHBoxLayout()
        output.addWidget(self.directory)
        output.addWidget(browse)
        main.addWidget(QLabel("Layer data folder (defaults to the project folder)"))
        main.addLayout(output)
        # Keep the automatic relief option visible from every tab.
        self.add_hillshade = QCheckBox("Automatically generate soft hillshade with contours")
        self.add_hillshade.setChecked(True)
        self.add_hillshade.setToolTip("Create a separate visible hillshade layer below the contour layer using the same DEM.")
        main.addWidget(self.add_hillshade)
        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.accept_checked)
        buttons.rejected.connect(self.reject)
        self.ok = buttons.button(QDialogButtonBox.Ok)
        self.add_hillshade.toggled.connect(self.update_generate_button)
        self.update_generate_button(self.add_hillshade.isChecked())
        main.addWidget(buttons)
        self.dem.layerChanged.connect(self.layer_changed)
        active = iface.activeLayer()
        if isinstance(active, QgsRasterLayer):
            self.dem.setLayer(active)
        elif self.dem.count() > 1:
            self.dem.setCurrentIndex(1)
        self.layer_changed(self.dem.currentLayer())
        self.update_index()

    def update_generate_button(self, with_hillshade):
        self.ok.setText("Generate contours + hillshade" if with_hillshade else "Generate contour layer")

    def update_index(self):
        self.index_value.setText(f"{self.interval.value()*self.every.value():g} m")

    def layer_changed(self, layer):
        self.ok.setEnabled(layer is not None and layer.isValid())
        self.relief_only_button.setEnabled(layer is not None and layer.isValid())
        if layer is None:
            self.grid.setText("Load a numeric DEM into QGIS and select it here.")
            return
        self.band.setMaximum(max(1, layer.bandCount()))
        self.band.setValue(1)
        crs = layer.crs()
        if crs.isValid() and not crs.isGeographic() and crs.mapUnits() == Qgis.DistanceUnit.Meters:
            dx,dy = abs(layer.rasterUnitsPerPixelX()), abs(layer.rasterUnitsPerPixelY())
            self.grid.setText(f"{layer.width():,} × {layer.height():,} cells • {dx:g} × {dy:g} m • {crs.authid()}")
            self.tolerance.setValue(max(0.001, round(min(dx,dy)*0.5, 3)))
        else:
            self.grid.setText(f"{layer.width():,} × {layer.height():,} cells • A local metric projection will be selected if necessary.")

    def suggest_filters(self):
        # These are map-generalization starting points (not accuracy standards).
        # For non-metric inputs, estimate cell size at the centre, or use defaults.
        layer = self.dem.currentLayer()
        dx = dy = 5.0
        if layer is not None:
            crs = layer.crs()
            if crs.isValid():
                cell_x = abs(layer.rasterUnitsPerPixelX())
                cell_y = abs(layer.rasterUnitsPerPixelY())
                if not crs.isGeographic() and crs.mapUnits() == Qgis.DistanceUnit.Meters:
                    dx, dy = cell_x, cell_y
                else:
                    # Approximate native pixel dimensions at the DEM centre
                    # in the same metric CRS used by the extraction engine.
                    try:
                        project = QgsProject.instance()
                        transform = QgsCoordinateTransform(crs, metric_crs(layer, project), project)
                        centre = layer.extent().center()
                        a = transform.transform(centre)
                        b = transform.transform(QgsPointXY(centre.x()+cell_x, centre.y()))
                        c = transform.transform(QgsPointXY(centre.x(), centre.y()+cell_y))
                        mx, my = math.hypot(b.x()-a.x(), b.y()-a.y()), math.hypot(c.x()-a.x(), c.y()-a.y())
                        if math.isfinite(mx) and math.isfinite(my) and mx > 0 and my > 0:
                            dx, dy = mx, my
                    except Exception:
                        # Keep documented metre-based fallback values.
                        pass
        grid = max(dx, dy)
        self.min_length.setValue(10*grid)
        self.min_area.setValue(25*dx*dy)
        self.flat_max.setValue(40*grid)
        self.flat_slope.setValue(5.0)
        self.small_group.setChecked(True)
        self.flat_group.setChecked(True)

    def browse(self):
        folder = QFileDialog.getExistingDirectory(self, "Select layer data directory", self.directory.text())
        if folder:
            self.directory.setText(folder)

    def accept_hillshade(self):
        self.hillshade_only = True
        self.accept_checked()
        if self.result() != QDialog.Accepted:
            self.hillshade_only = False

    def accept_checked(self):
        layer = self.dem.currentLayer()
        if layer is None or not layer.isValid():
            QMessageBox.warning(self, "DEM required", "Select a valid project DEM layer.")
            return
        if not Path(self.directory.text()).expanduser().is_dir():
            QMessageBox.warning(self, "Layer data directory", "Select an existing directory.")
            return
        self.accept()

    def settings(self):
        return Settings(
            band=self.band.value(), interval=self.interval.value(), index_every=self.every.value(),
            base=self.base.value(), tolerance=self.tolerance.value(), iterations=self.iterations.value(),
            z_units="m" if self.units.currentIndex() == 0 else "ft", palette=self.palette.currentText(),
            labels=self.labels.currentText(), add_original=self.add_original.isChecked(),
            filter_small=self.small_group.isChecked(), min_length=self.min_length.value(),
            min_area=self.min_area.value(), filter_flat=self.flat_group.isChecked(),
            flat_slope=self.flat_slope.value(), flat_max_length=self.flat_max.value(),
            protect_index=self.protect_index.isChecked(),
            add_hillshade=self.add_hillshade.isChecked() or self.hillshade_only,
            relief_method=self.relief_method.currentText(),
            relief_strength=self.relief_strength.value(),
            relief_opacity=self.relief_opacity.value(),
            relief_azimuth=self.relief_azimuth.value(),
            relief_altitude=self.relief_altitude.value(),
            relief_z_factor=self.relief_z.value(),
        )
