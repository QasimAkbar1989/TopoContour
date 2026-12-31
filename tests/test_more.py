import os
from pathlib import Path
import tempfile
import numpy as np
from qgis.core import QgsApplication,QgsProject,QgsRasterLayer,QgsVectorLayer,QgsRasterRange,QgsGeometry
from qgis.PyQt.QtWidgets import QMainWindow
from osgeo import gdal,osr
app=QgsApplication([],False);app.initQgis()
from TopoContour.engine import generate, Settings, Cancelled, _write_metric_dem
from TopoContour.dialog import TopoContourDialog
from TopoContour import classFactory
root=Path(tempfile.mkdtemp(prefix="contour_layer_more_"))
file=root/"raw_feet.tif"
array=np.arange(10000,dtype=np.int16).reshape(100,100)
array[10:20,10:20]=-9999
ds=gdal.GetDriverByName("GTiff").Create(str(file),100,100,1,gdal.GDT_Int16)
r=osr.SpatialReference();r.ImportFromEPSG(32632);ds.SetProjection(r.ExportToWkt());ds.SetGeoTransform((500000,5,0,5800000,0,-5))
b=ds.GetRasterBand(1);b.SetScale(0.1);b.SetOffset(30);b.SetNoDataValue(-9999);b.WriteArray(array);b=None;ds=None
project=QgsProject.instance();layer=QgsRasterLayer(str(file),"Test scale / ft")
project.addMapLayer(layer);project.setCrs(layer.crs())
layer.dataProvider().setUserNoDataValue(1,[QgsRasterRange(40,41)])
class FakeIface:
    def __init__(self):self.main=QMainWindow()
    def mainWindow(self):return self.main
    def activeLayer(self):return layer
    def addPluginToRasterMenu(self,*args):pass
    def removePluginRasterMenu(self,*args):pass
    def addToolBarIcon(self,*args):pass
    def removeToolBarIcon(self,*args):pass
iface=FakeIface()
dialog=TopoContourDialog(iface)
assert dialog.dem.currentLayer()==layer
assert abs(dialog.tolerance.value()-2.5)<1e-8
assert dialog.settings().index_every==5
assert not dialog.settings().add_original
assert not hasattr(dialog,"pdf") and not hasattr(dialog,"png") and not hasattr(dialog,"orientation")
plugin=classFactory(iface);plugin.initGui();assert plugin.action;assert not plugin.action.icon().isNull();assert not plugin.action.icon().pixmap(24,24).isNull();plugin.unload();assert plugin.action is None
print("Dialog, project layer selection, auto pixel-based tolerance and plugin registration passed",flush=True)
out=root/"out";out.mkdir()
settings=Settings(add_hillshade=False,interval=5,base=-2,index_every=2,z_units="ft",tolerance=0,iterations=0)
temp = root / "verify_working"
temp.mkdir()
p, ds, *_ = _write_metric_dem(layer,settings,temp,project,None)
a=ds.ReadAsArray()
assert np.isclose(a[0,0],30*.3048)
assert a[10,10]==-1.e30
assert a[1,0]==-1.e30  # 100 * .1 + 30 = 40, user-defined nodata
assert np.isclose(a[99,99],(9999*.1+30)*.3048)
ds=None
res=generate(layer,settings,out,project)
assert sorted(p.name for p in out.iterdir()) == ["contours.gpkg"]
raw=QgsVectorLayer(str(res.gpkg)+"|layername=contours_original","raw","ogr")
styled=QgsVectorLayer(str(res.gpkg)+"|layername=contours_cartographic","styled","ogr")
raws={f['contour_id']:f.geometry() for f in raw.getFeatures()}
assert len(raws)==res.total>0
for f in styled.getFeatures():
    assert f['status']=='original'
    assert f.geometry().equals(raws[f['contour_id']])
print("Feet, GDAL scale/offset, source and user NoData, raw-preservation passed",flush=True)
try:
    generate(layer,Settings(),root/"cancel",project,lambda v,m: False)
except Cancelled:
    print("Cancellation check passed",flush=True)
else:
    raise AssertionError("cancel must stop")
