"""One-time setup: map outlines, lower-48 mask and city grid squares for the Nested-EAGLE CONUS grid.

Writes site/data/geo.json. Commit it; rerun only if the model's grid ever changes (build.py checks).
Needs cartopy and shapely on top of requirements.txt:  pip install cartopy shapely
usage: python scripts/make_geo.py [--site site]
"""
import argparse, base64, gzip, json, os, sys, warnings

import numpy as np
import pyproj
import cartopy.io.shapereader as shp
from matplotlib.path import Path as MPath
from shapely.geometry import box
from shapely.ops import transform as stransform

sys.path.insert(0, os.path.dirname(__file__))
import xarray as xr  # noqa: E402
from obspec_utils.readers import BlockStoreReader  # noqa: E402
from obstore.store import HTTPStore  # noqa: E402
from build import newest_item  # noqa: E402

warnings.filterwarnings("ignore")
CITIES = [("Seattle", 47.61, -122.33), ("Portland", 45.52, -122.68), ("San Francisco", 37.77, -122.42),
          ("Los Angeles", 34.05, -118.24), ("Phoenix", 33.45, -112.07), ("Salt Lake City", 40.76, -111.89),
          ("Denver", 39.74, -104.99), ("Dallas", 32.78, -96.80), ("Houston", 29.76, -95.37),
          ("Minneapolis", 44.98, -93.27), ("Chicago", 41.88, -87.63), ("Atlanta", 33.75, -84.39),
          ("Charlotte", 35.23, -80.84), ("Miami", 25.76, -80.19), ("Washington", 38.91, -77.04), ("New York", 40.71, -74.01),
          ("Boston", 42.36, -71.06)]


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default="site")
    a = ap.parse_args()

    item = newest_item()
    with BlockStoreReader(HTTPStore.from_url(item.assets["conus"].href), "") as f, \
            xr.open_dataset(f, engine="h5netcdf", chunks={}) as ds:  # coordinates only
        x, y, wkt = ds.x.values, ds.y.values, ds.crs.attrs["spatial_ref"]
    nx, ny = len(x), len(y)
    dx = (x[-1] - x[0]) / (nx - 1); dy = (y[-1] - y[0]) / (ny - 1)
    crs = pyproj.CRS.from_wkt(wkt)
    p = crs.to_dict()
    fwd = pyproj.Transformer.from_crs(4326, crs, always_xy=True)

    def to_px(lon, lat):  # grid column and row (row 0 = north), cell centres at whole numbers
        X, Y = fwd.transform(lon, lat)
        return (np.asarray(X) - x[0]) / dx, (y[-1] - np.asarray(Y)) / dy

    frame = box(-2, -2, nx + 1, ny + 1)
    proj = lambda g: stransform(lambda lo, la, z=None: to_px(lo, la), g)

    def paths(name, cat, keep=lambda att: True, tol=0.6):
        out = []
        for rec in shp.Reader(shp.natural_earth("50m", cat, name)).records():
            att = {k.lower(): v for k, v in rec.attributes.items()}
            if not keep(att): continue
            g = proj(rec.geometry).intersection(frame).simplify(tol)
            lines = []
            def add(gg):
                if gg.is_empty: return
                if gg.geom_type in ("LineString", "LinearRing"): lines.append(list(gg.coords))
                elif gg.geom_type == "Polygon": add(gg.exterior); [add(i) for i in gg.interiors]
                elif hasattr(gg, "geoms"): [add(h) for h in gg.geoms]
            add(g)
            out += ["M" + "L".join(f"{u:.1f},{v:.1f}" for u, v in l) for l in lines if len(l) > 1]
        return "".join(out)

    outlines = {
        "coast": paths("coastline", "physical"),
        "lakes": paths("lakes", "physical", lambda t: t.get("scalerank", 9) <= 1),
        "nations": paths("admin_0_boundary_lines_land", "cultural"),
        "states": paths("admin_1_states_provinces_lines", "cultural", lambda t: t.get("adm0_a3") in ("USA", "CAN", "MEX")),
    }

    cols, rows = np.meshgrid(np.arange(nx) + 0.0, np.arange(ny) + 0.0)
    pts = np.column_stack([cols.ravel(), rows.ravel()])
    mask = np.zeros(nx * ny, bool)
    for rec in shp.Reader(shp.natural_earth("50m", "cultural", "admin_1_states_provinces_lakes")).records():
        att = {k.lower(): v for k, v in rec.attributes.items()}
        if att.get("adm0_a3") != "USA" or att.get("postal") in ("AK", "HI"): continue
        g = proj(rec.geometry)
        for poly in getattr(g, "geoms", [g]):
            ring = np.array(poly.exterior.coords)
            (x0, y0), (x1, y1) = ring.min(0), ring.max(0)
            sel = (pts[:, 0] >= x0) & (pts[:, 0] <= x1) & (pts[:, 1] >= y0) & (pts[:, 1] <= y1)
            mask[np.where(sel)[0][MPath(ring).contains_points(pts[sel])]] = True

    cities = []
    for n, la, lo in CITIES:
        c, r = to_px(lo, la)
        if not (0 <= c < nx and 0 <= r < ny): continue
        ci, ri = int(np.floor(c + 0.5)), int(np.floor(r + 0.5))
        if not mask[ri * nx + ci]:  # the city's square is water: use the nearest lower-48 square
            cand = [(dc * dc + dr * dr, ci + dc, ri + dr) for dc in range(-3, 4) for dr in range(-3, 4)
                    if mask[(ri + dr) * nx + ci + dc]]
            if cand: _, ci, ri = min(cand)
        cities.append({"name": n, "lat": la, "lon": lo, "c": round(float(c), 1), "r": round(float(r), 1), "ci": ci, "ri": ri})

    geo = {
        "nx": nx, "ny": ny,
        "grid": {"x0": float(x[0]), "ytop": float(y[-1]), "dx": float(dx), "dy": float(dy),
                 "R": float(p.get("R", p.get("a", 6371229.0))), "lat1": float(p["lat_1"]),
                 "lat0": float(p["lat_0"]), "lon0": float(p["lon_0"])},
        "outlines": outlines,
        "mask": base64.b64encode(gzip.compress(np.packbits(mask).tobytes(), 9)).decode(),
        "cities": cities,
    }
    os.makedirs(os.path.join(a.site, "data"), exist_ok=True)
    json.dump(geo, open(os.path.join(a.site, "data", "geo.json"), "w"))
    print("grid", nx, "x", ny, geo["grid"], "| lower-48 squares", int(mask.sum()), "| cities", len(cities))


if __name__ == "__main__":
    main()
