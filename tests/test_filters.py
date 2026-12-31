"""Readability regression with a noisy flat plain and a steep hill."""
from pathlib import Path
import tempfile
import numpy as np
from osgeo import gdal, osr
from qgis.core import QgsApplication, QgsRasterLayer, QgsProject, QgsVectorLayer, QgsGeometry, QgsPointXY
from qgis.PyQt.QtWidgets import QMainWindow

app=QgsApplication([],False)
app.initQgis()
from TopoContour.engine import generate, Settings
from TopoContour.filters import classify, geometry_metrics
from TopoContour.dialog import TopoContourDialog
from TopoContour.cartography import install_contours, colors

root=Path(tempfile.mkdtemp(prefix="contour_readability_test_"))
nx,ny=300,220
rng=np.random.default_rng(42)
y,x=np.mgrid[0:ny,0:nx]
# The flat plain fluctuates around an intermediate contour level, whereas
# a localized hill has steep, valid and more continuous contour geometry.
mountain=280*np.exp(-((x-225)/33)**2-((y-112)/55)**2)
z=1010+mountain+rng.normal(0,.15,(ny,nx))
z[5:15,5:15]=-9999
p=root/"synthetic_noisy_plain.tif"
d=gdal.GetDriverByName("GTiff").Create(str(p),nx,ny,1,gdal.GDT_Float32)
d.SetGeoTransform((590000,5,0,5790000,0,-5))
srs=osr.SpatialReference();srs.ImportFromEPSG(32632)
d.SetProjection(srs.ExportToWkt());b=d.GetRasterBand(1);b.SetNoDataValue(-9999);b.WriteArray(z);b=None;d=None
project=QgsProject.instance()
dem=QgsRasterLayer(str(p),"Synthetic 5 m DEM")
project.addMapLayer(dem);project.setCrs(dem.crs())
project.setFileName(str(root/"filter_test.qgz"))

def line(coords):
    return QgsGeometry.fromPolylineXY([QgsPointXY(*p) for p in coords])

# Small length and area tests on known geometries, including an elongated ring.
open_short=line([(0,0),(30,0)])
closed_small=line([(590000,5790000),(590010,5790000),(590010,5790010),(590000,5790010),(590000,5790000)])
long_thin=line([(0,0),(500,0),(500,.2),(0,.2),(0,0)])
assert geometry_metrics(open_short)==(30.0,None)
assert geometry_metrics(closed_small)==(40.0,100.0)
cfg=Settings(filter_small=True,min_length=50,min_area=625)
assert classify(open_short,0,cfg)[-1]=="short_line"
assert classify(closed_small,0,cfg)[-1]=="short_line;small_closed_loop"
assert classify(long_thin,0,cfg)[-1]=="small_closed_loop"
assert classify(closed_small,1,cfg)[-1]==""
cfg.protect_index=False
assert classify(closed_small,1,cfg)[-1] != ""
class MockSlope:
    def __init__(self, value):self.value=value
    def fractions(self,*a):return self.value,self.value
cfg=Settings(filter_flat=True,flat_max_length=200)
assert classify(open_short,0,cfg,MockSlope(80))[-1]=="flat_fragment"
assert not classify(open_short,0,cfg,MockSlope(79))[-1]
assert not classify(line([(0,0),(201,0)]),0,cfg,MockSlope(100))[-1]
cfg.flat_max_length=0
assert classify(line([(0,0),(201,0)]),0,cfg,MockSlope(100))[-1]=="flat_fragment"
print("Geometry, threshold boundaries, index protection and flat-length gate passed",flush=True)

# Full integration: disabled filters reproduce the prior result and slope
# filter alone must hide flat fragments while keeping long terrain lines.
base=Settings(interval=10,index_every=5,iterations=0,tolerance=0)
r0=generate(dem,base,root/"unfiltered",project)
assert r0.total>200 and r0.filtered==0
flat=Settings(interval=10,index_every=5,iterations=0,tolerance=0,filter_flat=True,flat_slope=5,flat_max_length=200)
r1=generate(dem,flat,root/"flat_only",project)
assert r1.total==r0.total and 0<r1.filtered<r1.total
flat_all=QgsVectorLayer(str(r1.gpkg)+"|layername=contours_cartographic","all","ogr")
flat_hidden=[f for f in flat_all.getFeatures() if f["keep_contour"]==0]
assert len(flat_hidden)==r1.filtered
assert all(f["is_index"]==0 and f["length_m"]<=200 and f["flat_pct"]>=80 and f["slope_valid_pct"]>=80 and f["filter_reason"]=="flat_fragment" for f in flat_hidden)
combined=Settings(add_hillshade=False,interval=10,index_every=5,iterations=0,tolerance=0,filter_small=True,min_length=50,min_area=625,filter_flat=True,flat_slope=5,flat_max_length=200,palette="Light (dark background)")
r2=generate(dem,combined,root/"combined",project)
assert r2.total==r0.total and r2.filtered>=r1.filtered and r2.filtered<r2.total
print(f"Unfiltered: {r0.total}; flat filter hidden: {r1.filtered}; combined hidden: {r2.filtered}; remaining: {r2.total-r2.filtered}",flush=True)
strong=Settings(interval=10,index_every=5,iterations=0,tolerance=0,filter_small=True,min_length=50,min_area=625,filter_flat=True,flat_slope=5,flat_max_length=0,palette="Light (dark background)")
r3=generate(dem,strong,root/"combined_all_lengths",project)
assert r3.total==r0.total and r2.filtered < r3.filtered < r3.total
strong_all=QgsVectorLayer(str(r3.gpkg)+"|layername=contours_cartographic","all_lengths","ogr")
assert any(f["keep_contour"]==0 and f["length_m"]>200 and "flat_fragment" in f["filter_reason"] for f in strong_all.getFeatures())
print(f"Combined with no flat length limit: hidden {r3.filtered}; remaining {r3.total-r3.filtered}",flush=True)
layer=install_contours(project,r2,combined)
assert layer.featureCount()==r2.total-r2.filtered
assert all(f["keep_contour"]==1 for f in layer.getFeatures())
assert len(project.mapLayers())==2 and not project.layoutManager().layouts()
assert colors(combined)==("#c3c0b3","#f7deaf")
assert sorted(p.name for p in (root/"combined").iterdir())==["contours.gpkg"]
raw=QgsVectorLayer(str(r2.gpkg)+"|layername=contours_original","original","ogr")
assert raw.isValid() and raw.featureCount()==r2.total
raw=None
layer_name=layer.name()
visible_count=layer.featureCount()
file=project.fileName()
assert project.write()
project.clear()
assert project.read(file)
again=project.mapLayersByName(layer_name)[0]
assert again.featureCount()==visible_count and again.subsetString()
assert again.setSubsetString("") and again.featureCount()==r2.total
# The underlying original remains recoverable even after changing the visible subset.
from osgeo import ogr
ds=ogr.Open(str(r2.gpkg));assert ds.GetLayerByName("contours_original").GetFeatureCount()==r2.total
ds=None
print("Single filtered layer, persistent subset, recovery of all features, original preservation passed",flush=True)

class Iface:
    def __init__(self):self.main=QMainWindow()
    def mainWindow(self):return self.main
    def activeLayer(self):return dem
dem=project.mapLayersByName("Synthetic 5 m DEM")[0]
iface=Iface()
dialog=TopoContourDialog(iface)
assert not dialog.settings().filter_small and not dialog.settings().filter_flat
dialog.suggest_filters()
s=dialog.settings()
assert s.filter_small and s.filter_flat and s.protect_index
assert (s.min_length,s.min_area,s.flat_max_length)==(50.0,625.0,200.0)
dialog.tabs.setCurrentIndex(1)
dialog.show();app.processEvents()
print("Filter tab and DEM-based initial thresholds passed",flush=True)
print("TEST_ROOT",root,flush=True)
