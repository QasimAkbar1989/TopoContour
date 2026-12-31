from pathlib import Path
import tempfile
import numpy as np
from osgeo import gdal, osr
from qgis.core import QgsApplication, QgsRasterLayer, QgsProject, QgsVectorLayer, QgsGeometry, QgsPointXY
app=QgsApplication([],False)
app.initQgis()
from TopoContour.engine import generate, Settings, smooth_points, is_index
from TopoContour.cartography import install_contours
root=Path(tempfile.mkdtemp(prefix="contour_layer_check_"))
print("ROOT",root,flush=True)
def dem(path, epsg=32632, geographic=False, constant=False, nodata=False):
    ny,nx=260,360
    y,x=np.mgrid[-1:1:complex(ny),-1:1:complex(nx)]
    z=350+410*np.exp(-((x+.48)**2/.22+(y+.2)**2/.28))+295*np.exp(-((x-.46)**2/.12+(y-.32)**2/.2))+90*np.sin(4*x-1.6*y)*np.cos(2.1*y)+50*y
    if constant: z[:]=200
    if nodata: z[105:140,160:190]=-9999
    ds=gdal.GetDriverByName("GTiff").Create(str(path),nx,ny,1,gdal.GDT_Float32)
    ds.SetGeoTransform((10, .00006,0,52,0,-.00006) if geographic else (590000,5,0,5790000,0,-5))
    crs=osr.SpatialReference(); crs.ImportFromEPSG(epsg);ds.SetProjection(crs.ExportToWkt())
    b=ds.GetRasterBand(1);b.SetNoDataValue(-9999);b.WriteArray(z);b=None;ds=None
p=root/"synthetic_dem.tif"; dem(p)
layer=QgsRasterLayer(str(p),"Synthetic DEM — demonstration")
project=QgsProject.instance()
project.setCrs(layer.crs());project.addMapLayer(layer)
s=Settings(add_hillshade=False,interval=20,index_every=5,tolerance=2.5,iterations=2)
out=root/"map";out.mkdir()
res=generate(layer,s,out,project,lambda v,m: True)
print("RESULT",res,flush=True)
layer_count = len(project.mapLayers())
layout_count = len(project.layoutManager().layouts())
contours=install_contours(project,res,s)
assert len(project.mapLayers()) == layer_count+1
assert len(project.layoutManager().layouts()) == layout_count
assert contours.labelsEnabled()
assert len(contours.renderer().rootRule().children()) == 2
assert project.layerTreeRoot().children()[0].layerId() == contours.id()
assert sorted(p.name for p in out.iterdir()) == ["contours.gpkg"]
project_file = root / "saved.qgz"
assert project.write(str(project_file))
reopened = QgsProject()
assert reopened.read(str(project_file))
loaded = reopened.mapLayersByName(contours.name())[0]
assert loaded.isValid() and loaded.labelsEnabled()
assert len(loaded.renderer().rootRule().children()) == 2
assert len(reopened.mapLayers()) == layer_count+1
assert not reopened.layoutManager().layouts()
print("One styled layer, no layout/export, and saved project reopen passed",flush=True)
raw=QgsVectorLayer(str(res.gpkg)+"|layername=contours_original","raw","ogr")
assert raw.featureCount()==contours.featureCount()==res.total and res.total>0
assert all(f["is_index"]==int(is_index(f["elevation"],20,0,5)) for f in contours.getFeatures())
raw_by={f["contour_id"]:f.geometry() for f in raw.getFeatures()}
for f in contours.getFeatures():
    assert f["smooth_m"] <= s.tolerance+1e-8
    if f["status"]=="smoothed":
        assert f.geometry().isSimple()
        distance=f.geometry().hausdorffDistanceDensify(raw_by[f["contour_id"]],.25)
        assert distance <= s.tolerance+1e-6,(distance,f["smooth_m"])
print("geometry checks passed",flush=True)
# Test no geographic CRS in output; honor NoData patch and nonzero base.
p2=root/"geographic.tif"; dem(p2,4326,True,nodata=True)
g=QgsRasterLayer(str(p2),"Geographic test")
out2=root/"geographic";out2.mkdir()
s2=Settings(add_hillshade=False,interval=35,base=12.5,index_every=3,tolerance=1,iterations=1,palette="Grayscale",labels="All contours",add_original=True)
r2=generate(g,s2,out2,project)
assert r2.reprojected and r2.crs.authid().startswith("EPSG:326")
assert r2.total>0
count2 = len(project.mapLayers())
c2=install_contours(project,r2,s2)
assert len(project.mapLayers()) == count2+2
assert not project.layerTreeRoot().children()[1].itemVisibilityChecked()
assert not project.layoutManager().layouts()
assert all(abs((f["elevation"]-12.5)/35-round((f["elevation"]-12.5)/35))<1e-6 for f in c2.getFeatures())
print("geographic / NoData / offset / optional original layer tests passed",flush=True)
# Flat DEM, smoothing off.
p3=root/"flat.tif";dem(p3,constant=True)
g3=QgsRasterLayer(str(p3),"Flat test")
out3=root/"flat";out3.mkdir()
r3=generate(g3,Settings(interval=20,tolerance=0,iterations=0),out3,project)
print("flat",r3.total,flush=True)
# Geometry budget test including closed loop and open endpoints.
for coords in [np.array([[0,0],[1,8],[9,9],[20,0]]),np.array([[0,0],[0,20],[20,20],[20,0],[0,0]])]:
    q,b=smooth_points(coords,0.5,4)
    assert b<=0.5+1e-10
    assert np.array_equal(q[0],q[-1])==np.array_equal(coords[0],coords[-1])
    if not np.array_equal(coords[0],coords[-1]):
        assert np.array_equal(q[0],coords[0]) and np.array_equal(q[-1],coords[-1])
print("all tests passed",flush=True)
