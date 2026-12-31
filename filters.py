"""Non-destructive readability filters based on original metric contours."""
from collections import OrderedDict
import math
import numpy as np


def geometry_metrics(geometry):
    """Length (m) and enclosed area (m²); open or nonsimple lines have no area."""
    length = float(geometry.length())
    line = geometry.asPolyline()
    area = None
    if len(line) >= 4 and line[0] == line[-1] and geometry.isSimple():
        # Shift the origin to avoid catastrophic cancellation at UTM eastings
        # and northings. Only actual closed rings are measured as polygons.
        p = np.asarray([(v.x(), v.y()) for v in line], dtype=np.float64)
        p -= p[0].copy()
        area = abs(float(np.sum(p[:-1, 0]*p[1:, 1] - p[1:, 0]*p[:-1, 1]))) * .5
    return length, area


class SlopeSampler:
    """Sample a temporary GDAL slope-in-degrees raster using a small tile cache.

    The slope raster is aligned with the metre-based working DEM.
    At most 64 blocks are cached; large rasters need not fit into memory.
    """
    def __init__(self, dataset):
        self.dataset = dataset
        self.band = dataset.GetRasterBand(1)
        self.gt = dataset.GetGeoTransform()
        self.cols, self.rows = dataset.RasterXSize, dataset.RasterYSize
        self.bx, self.by = self.band.GetBlockSize()
        self.nodata = self.band.GetNoDataValue()
        self.cache = OrderedDict()
        self.step = min(abs(self.gt[1]), abs(self.gt[5])) * .5

    def _value(self, x, y):
        col = math.floor((x-self.gt[0]) / self.gt[1])
        row = math.floor((y-self.gt[3]) / self.gt[5])
        if not (0 <= col < self.cols and 0 <= row < self.rows):
            return None
        key = (col // self.bx, row // self.by)
        tile = self.cache.get(key)
        if tile is None:
            c, r = key[0]*self.bx, key[1]*self.by
            tile = self.band.ReadAsArray(c, r, min(self.bx, self.cols-c),
                                        min(self.by, self.rows-r))
            if tile is None:
                raise RuntimeError("Unable to read working slope tile.")
            self.cache[key] = tile
            if len(self.cache) > 64:
                self.cache.popitem(last=False)
        else:
            self.cache.move_to_end(key)
        value = float(tile[row % self.by, col % self.bx])
        return value if math.isfinite(value) and value != self.nodata and 0 <= value <= 90 else None

    def fractions(self, geometry, threshold):
        """Return the flat and valid percentages of equal-distance samples.

        NoData/outside samples count toward the denominator, not as flat.
        Thus insufficient coverage cannot trigger terrain suppression.
        """
        p = np.asarray([(v.x(), v.y()) for v in geometry.asPolyline()], dtype=np.float64)
        if len(p) < 2:
            return 0.0, 0.0
        p = p[np.r_[True, np.any(np.diff(p, axis=0) != 0, axis=1)]]
        if len(p) < 2:
            return 0.0, 0.0
        cum = np.r_[0.0, np.cumsum(np.linalg.norm(np.diff(p, axis=0), axis=1))]
        length = float(cum[-1])
        if length <= 0:
            return 0.0, 0.0
        # Midpoints of equal-distance intervals are a length-weighted sample.
        # Limit the cost for very large user-selected fragment thresholds.
        n = max(3, min(512, int(math.ceil(length/self.step))))
        d = (np.arange(n)+0.5)*length/n
        xs, ys = np.interp(d, cum, p[:,0]), np.interp(d, cum, p[:,1])
        values = [self._value(float(x), float(y)) for x,y in zip(xs,ys)]
        valid = sum(v is not None for v in values)
        low = sum(v is not None and v <= threshold for v in values)
        return 100*low/n, 100*valid/n

    def close(self):
        self.cache.clear()
        self.band = None
        self.dataset = None


def classify(geometry, is_index, settings, sampler=None):
    """Determine visibility using original geometry, never altered by smoothing.

    Returns length, enclosed area, flat percentage, valid percentage, reason.
    An empty reason means the contour is visible. Index protection applies to
    every enabled filter.
    """
    length, area = geometry_metrics(geometry)
    flat_pct = valid_pct = None
    if settings.protect_index and is_index:
        return length, area, flat_pct, valid_pct, ""
    reasons = []
    if settings.filter_small:
        if settings.min_length > 0 and length < settings.min_length:
            reasons.append("short_line")
        if settings.min_area > 0 and area is not None and area < settings.min_area:
            reasons.append("small_closed_loop")
    if settings.filter_flat and (settings.flat_max_length == 0 or length <= settings.flat_max_length) and sampler is not None:
        flat_pct, valid_pct = sampler.fractions(geometry, settings.flat_slope)
        if flat_pct >= 80.0:
            reasons.append("flat_fragment")
    return length, area, flat_pct, valid_pct, ";".join(reasons)
