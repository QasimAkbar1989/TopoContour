"""QGIS plugin entry point."""
import shutil
import traceback
from pathlib import Path
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction, QApplication, QDialog, QMessageBox, QProgressDialog
from qgis.core import Qgis, QgsProject, QgsMessageLog
from .dialog import TopoContourDialog
from .engine import Cancelled, create_folder, generate, generate_hillshade_only
from .cartography import install_contours
from .relief import install_hillshade_only


class TopoContourPlugin:
    def __init__(self, iface):
        self.iface = iface
        self.action = None

    def initGui(self):
        self.action = QAction("Generate contour layer", self.iface.mainWindow())
        self.action.setIcon(QIcon(str(Path(__file__).with_name("icon.png"))))
        self.action.setToolTip("TopoContour — Generate contours and soft terrain relief from a DEM")
        self.action.triggered.connect(self.run)
        self.iface.addPluginToRasterMenu("&TopoContour", self.action)
        self.iface.addToolBarIcon(self.action)

    def unload(self):
        if self.action:
            self.iface.removePluginRasterMenu("&TopoContour", self.action)
            self.iface.removeToolBarIcon(self.action)
            self.action.deleteLater()
            self.action = None

    def run(self):
        dialog = TopoContourDialog(self.iface)
        if dialog.exec_() != QDialog.Accepted:
            return
        settings = dialog.settings()
        layer = dialog.dem.currentLayer()
        project = QgsProject.instance()
        folder = None
        installed = False
        progress = QProgressDialog("Opening DEM…", "Cancel", 0, 100, self.iface.mainWindow())
        progress.setWindowTitle("TopoContour — Generating contours")
        progress.setWindowModality(Qt.WindowModal)
        progress.setMinimumDuration(0)
        progress.setAutoClose(False)
        progress.setAutoReset(False)
        progress.show()

        def update(value, message):
            progress.setLabelText(message)
            progress.setValue(round(value))
            QApplication.processEvents()
            return not progress.wasCanceled()

        try:
            folder = create_folder(dialog.directory.text())
            if dialog.hillshade_only:
                path = generate_hillshade_only(layer, settings, folder, project, update)
                if not update(97, "Adding the soft hillshade…"):
                    raise Cancelled("Hillshade generation cancelled.")
                progress.setCancelButton(None)
                shade = install_hillshade_only(project, path, layer, settings)
                installed = True
                self.iface.setActiveLayer(shade)
                self.iface.mapCanvas().refresh()
                update(100, "Soft hillshade added.")
                progress.close()
                QMessageBox.information(self.iface.mainWindow(), "TopoContour complete",
                    "Soft hillshade has been added above the selected DEM. Existing contours are unchanged. Save the project to retain the relief layer.")
                return
            result = generate(layer, settings, folder, project, update)
            if not update(97, "Adding styled contour layer…"):
                raise Cancelled("Contour generation cancelled.")
            progress.setCancelButton(None)
            contours = install_contours(project, result, settings)
            installed = True
            self.iface.setActiveLayer(contours)
            self.iface.mapCanvas().refresh()
            update(100, "Contour layer added.")
            progress.close()
            msg = (f"Generated {result.total:,} contour lines.\n"
                   f"Visible: {result.total-result.filtered:,}; hidden by readability filters: {result.filtered:,}.\n"
                   f"Smoothed: {result.smoothed:,}; rejected smooth candidates: {result.retained:,}.\n"
                   f"Working CRS: {result.crs.authid() or result.crs.description()}\n\n"
                   "The styled contour layer has been added to the current QGIS project. "
                   "Save the project to retain its configuration. "
                   "Original contours are also preserved in the same GeoPackage.")
            if result.hillshade is not None:
                msg += "\n\nSoft hillshade has been added below the generated contours."
            if result.reprojected:
                msg += "\n\nThe original DEM grid was reprojected or resampled to a north-up metric grid."
            if result.filtered:
                msg += "\n\nHidden contours remain in the GeoPackage. Clear the layer filter in Layer Properties → Source to restore them."
            if result.total and result.filtered == result.total:
                msg += "\n\nAll contours were filtered out; reduce the thresholds or clear the layer filter."
            if not result.total:
                msg += "\n\nNo contour levels occurred within this DEM elevation range; try a smaller interval."
            QMessageBox.information(self.iface.mainWindow(), "TopoContour complete", msg)
        except Cancelled:
            progress.close()
            if folder is not None and not installed:
                shutil.rmtree(folder, ignore_errors=True)
            self.iface.messageBar().pushMessage("TopoContour", "Generation cancelled.", level=Qgis.Info)
        except Exception as exc:
            progress.close()
            QgsMessageLog.logMessage(traceback.format_exc(), "TopoContour", Qgis.Critical)
            if folder is not None and not installed:
                shutil.rmtree(folder, ignore_errors=True)
            suffix = f"\nGenerated layers/files remain in {folder}." if installed else ""
            QMessageBox.critical(self.iface.mainWindow(), "TopoContour error", str(exc)+suffix)
