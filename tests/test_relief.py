"""Regression and integration checks for optional aligned shaded relief."""
from pathlib import Path
import tempfile
from dataclasses import replace
import numpy as np
from osgeo import gdal, osr
from qgis.core import (
    QgsApplication, QgsProject, QgsRasterLayer, QgsVectorLayer,
    QgsMapSettings, QgsMapRendererParallelJob, QgsSingleBandPseudoColorRenderer,
)
from qgis.PyQt.QtCore import QSize
from qgis.PyQt.QtGui import QColor
from qgis.PyQt.QtWidgets import QMainWindow

app=QgsApplication([],False); app.initQgis()
from TopoContour.engine import Settings, generate, generate_hillshade_only, _write_metric_dem, Cancelled
from TopoContour.cartography import install_contours
from TopoContour.relief import install_hillshade_only, validate_relief
from TopoContour.dialog import TopoContourDialog
root=Path(tempfile.mkdtemp(prefix="topocontour_relief_test_"))
project=QgsProject.instance()


def terrain(path, geographic=False, feet=False, nodata=True):
    ny,nx=330,420
    y,x=np.mgrid[-1:1:complex(ny),-1:1:complex(nx)]
    z=5150+1200*np.exp(-((x+.48)**2/.25+(y+.2)**2/.16))+970*np.exp(-((x-.46)**2/.15+(y-.32)**2/.27))+155*np.sin(6*x-3*y)*np.cos(4.5*y)+80*y
    if feet:
        z/=0.3048
    if nodata:
        z[5:17,5:17]=-9999
    ds=gdal.GetDriverByName("GTiff").Create(str(path),nx,ny,1,gdal.GDT_Float32)
    ds.SetGeoTransform((10,.00006,0,52,0,-.00006) if geographic else (590000,5,0,5790000,0,-5))
    srs=osr.SpatialReference(); srs.ImportFromEPSG(4326 if geographic else 32632)
    ds.SetProjection(srs.ExportToWkt()); b=ds.GetRasterBand(1);b.SetNoDataValue(-9999);b.WriteArray(z);b=None;ds=None
    return QgsRasterLayer(str(path),"Synthetic mountain DEM")

dem=terrain(root/"synthetic_dem.tif")
project.addMapLayer(dem);project.setCrs(dem.crs());project.setFileName(str(root/"result.qgz"))
baseline=Settings(add_hillshade=False,interval=25,index_every=4,tolerance=2.5,iterations=2,palette="Black (topographic map)")
with_shade=replace(baseline,add_hillshade=True)
r0=generate(dem,baseline,root/"contours_only",project)
r1=generate(dem,with_shade,root/"contours_and_shade",project)
assert not r0.hillshade and r1.hillshade.is_file()
assert r0.total==r1.total and r0.smoothed==r1.smoothed and r0.filtered==r1.filtered
assert sorted(p.name for p in r1.folder.iterdir())==["contours.gpkg","hillshade.tif"]

def feature_data(result,name):
    v=QgsVectorLayer(str(result.gpkg)+"|layername="+name,"data","ogr")
    assert v.isValid()
    return {f["contour_id"]:(tuple(f.attributes()),bytes(f.geometry().asWkb())) for f in v.getFeatures()}
for name in ["contours_original","contours_cartographic"]:
    assert feature_data(r0,name)==feature_data(r1,name)
print("Optional hillshade leaves all contour attributes and geometries identical",flush=True)

src=gdal.Open(dem.source());shade=gdal.Open(str(r1.hillshade))
assert shade.RasterXSize==src.RasterXSize and shade.RasterYSize==src.RasterYSize
assert shade.GetGeoTransform()==src.GetGeoTransform()
assert shade.GetSpatialRef().IsSame(src.GetSpatialRef())
band=shade.GetRasterBand(1);a=band.ReadAsArray()
assert band.GetNoDataValue()==0
assert np.all(a[5:17,5:17]==0)
assert len(np.unique(a[a>0]))>20 and np.all(a[a>0]>=1)
band=None;shade=None;src=None

c=install_contours(project,r1,with_shade)
nodes=project.layerTreeRoot().children()
assert len(nodes)==3 and nodes[0].layerId()==c.id()
relief=nodes[1].layer();assert isinstance(relief,QgsRasterLayer) and relief.isValid()
assert nodes[1].itemVisibilityChecked()
assert nodes[2].layerId()==dem.id()
assert isinstance(relief.renderer(),QgsSingleBandPseudoColorRenderer)
colors=relief.renderer().shader().rasterShaderFunction().colorRampItemList()
assert colors[0].color.red()==166 and colors[-1].color.red()==255
assert c.labelsEnabled()
assert project.write()
project_file=project.fileName()
c_name=c.name(); shade_name=relief.name()
project.clear()
assert project.read(project_file)
dem=project.mapLayersByName("Synthetic mountain DEM")[0]
c=project.mapLayersByName(c_name)[0]
relief=project.mapLayersByName(shade_name)[0]
assert c.isValid() and relief.isValid()
assert project.layerTreeRoot().children()[0].layerId()==c.id()
colors=relief.renderer().shader().rasterShaderFunction().colorRampItemList()
assert colors[0].color.red()==166
print("Aligned raster, NoData hole, light grayscale, contour-overlay order and saved project reopen passed",flush=True)

# Generate just the shade without running the contour extraction again.
direction=replace(with_shade,relief_method="Directional",relief_azimuth=225,relief_opacity=65)
path=generate_hillshade_only(dem,direction,root/"shade_only",project)
assert sorted(p.name for p in path.parent.iterdir())==["hillshade.tif"]
d=gdal.Open(str(path));aa=d.ReadAsArray();d=None
assert not np.array_equal(a,aa)
before=c.featureCount()
standalone=install_hillshade_only(project,path,dem,direction)
nodes=project.layerTreeRoot().children()
assert nodes[0].layerId()==c.id() and nodes[-2].layerId()==standalone.id() and nodes[-1].layerId()==dem.id()
assert abs(standalone.renderer().opacity()-.65)<1e-8
assert c.featureCount()==before and len(project.mapLayers())==4
print("Hillshade-only workflow, directional mode, opacity, and source-relative placement passed",flush=True)
# For geographic DEMs with vertical feet, the relief uses the exact normalized
# metre-based contour grid, and the original source remains untouched.
geo=terrain(root/"geo_feet.tif",geographic=True,feet=True,nodata=False)
geo_settings=replace(with_shade,z_units="ft",interval=50,iterations=0,tolerance=0)
r2=generate(geo,geo_settings,root/"geo_output",project)
assert r2.reprojected and r2.crs.isValid() and not r2.crs.isGeographic()
tmp=root/"compare_grid";tmp.mkdir()
_,metric,*rest=_write_metric_dem(geo,geo_settings,tmp,project,None)
g=gdal.Open(str(r2.hillshade))
assert g.GetGeoTransform()==metric.GetGeoTransform() and g.RasterXSize==metric.RasterXSize and g.RasterYSize==metric.RasterYSize
assert g.GetSpatialRef().IsSame(metric.GetSpatialRef())
g=None;metric=None
print("Geographic CRS and feet conversion align hillshade with the working DEM",flush=True)
try:
    validate_relief(replace(with_shade,relief_altitude=0))
except ValueError: pass
else: raise AssertionError("Invalid altitude accepted")
try:
    generate_hillshade_only(dem,with_shade,root/"cancelled",project,lambda v,m:False)
except Cancelled: pass
else: raise AssertionError("Cancelled operation continued")
class Iface:
    def __init__(self): self.main=QMainWindow()
    def mainWindow(self): return self.main
    def activeLayer(self): return dem
iface=Iface(); dlg=TopoContourDialog(iface)
assert dlg.settings().add_hillshade
assert Settings().add_hillshade
assert dlg.ok.text()=="Generate contours + hillshade"
assert dlg.tabs.currentIndex()==0
dlg.add_hillshade.setChecked(False)
assert not dlg.settings().add_hillshade
assert dlg.ok.text()=="Generate contour layer"
assert dlg.settings().relief_strength==35 and dlg.settings().relief_method=="Multidirectional"
dlg.relief_method.setCurrentText("Directional")
assert dlg.relief_azimuth.isEnabled()
dlg.add_hillshade.setChecked(True)
assert dlg.settings().add_hillshade
print("Relief GUI, automatic defaults and opt-out, parameter validation and cancellation passed",flush=True)
# Exercise the real plugin controller and main dialog acceptance: no trip to
# Terrain relief and no manual enabling is required.
from unittest.mock import patch
from qgis.PyQt.QtCore import QTimer
from TopoContour import plugin as plugin_module

class RunIface(Iface):
    def setActiveLayer(self, layer): self.selected=layer
    def mapCanvas(self): return self
    def refresh(self): pass

run_iface=RunIface()
run_plugin=plugin_module.TopoContourPlugin(run_iface)
for automatic in (True,False):
    run_dialog=TopoContourDialog(run_iface)
    run_dialog.directory.setText(str(root))
    run_dialog.interval.setValue(100)
    run_dialog.iterations.setValue(0)
    assert run_dialog.tabs.currentIndex()==0 and run_dialog.add_hillshade.isChecked()
    if not automatic:
        run_dialog.add_hillshade.setChecked(False)
    before_ids=set(project.mapLayers())
    QTimer.singleShot(0,run_dialog.ok.click)
    with patch.object(plugin_module,"TopoContourDialog",return_value=run_dialog), \
         patch.object(plugin_module.QMessageBox,"information") as info, \
         patch.object(plugin_module.QMessageBox,"critical") as error:
        run_plugin.run()
        assert not error.called, error.call_args
        assert info.called
        assert ("Soft hillshade has been added" in info.call_args.args[2]) == automatic
    added_ids=set(project.mapLayers())-before_ids
    added_nodes=[n for n in project.layerTreeRoot().children() if n.layerId() in added_ids]
    assert len(added_nodes)==(2 if automatic else 1)
    assert isinstance(added_nodes[0].layer(),QgsVectorLayer)
    if automatic:
        assert isinstance(added_nodes[1].layer(),QgsRasterLayer)
        assert added_nodes[1].layer().isValid() and added_nodes[1].itemVisibilityChecked()
        assert Path(added_nodes[1].layer().source()).is_file()
    assert run_iface.selected.id()==added_nodes[0].layerId()
    for layer_id in added_ids: project.removeMapLayer(layer_id)
print("Actual main-button controller: automatic contour + hillshade, visible order, and contour-only opt-out passed",flush=True)
# Render actual QGIS map layers with no map-export functionality in the plugin.
ms=QgsMapSettings();ms.setLayers([c,relief]);ms.setDestinationCrs(c.crs());ms.setExtent(dem.extent())
ms.setOutputSize(QSize(1100,870));ms.setOutputDpi(110);ms.setBackgroundColor(QColor("#ffffff"))
job=QgsMapRendererParallelJob(ms);job.start();job.waitForFinished()
image=job.renderedImage();assert not image.isNull()
assert image.save(str(root/"preview.png"),"PNG")
print("TEST_ROOT",root,flush=True)
