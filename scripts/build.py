"""Build the page's forecast data from the newest Nested-EAGLE CONUS run.

Writes into site/data/:
  t2m.u8.gz  gzip of uint8 [time][row][col]; 2 m air temperature, code = round(degF + 60), 255 = missing
  d2m.u8.gz  2 m dewpoint, same code; derived from 2 m specific humidity and surface pressure (thermo.py)
  hi.u8.gz   heat index (NWS formula, from 2 m air temperature and dewpoint), same code
  tp.u8.gz   gzip of uint8 [time][row][col]; code = round(sqrt(mm) * 30), 255 = missing
  z500.d16.gz 500 mb height to the nearest metre (encode_z500): gzip of, for each time, the first column
             as uint16 little-endian [row] (metres above 4000), then the rest of each row as uint8 steps
             (128 + change from the column to its left), [row][col - 1]. Rounding to 1 m instead of the
             6 m used before removes the stripes that rounding made in the difference map.
  zlines.json.gz  500 mb height contour lines, smoothed with MetPy (contours.py)
  hrrr_t2m.u8.gz, hrrr_d2m.u8.gz, hrrr_hi.u8.gz, hrrr_tp.u8.gz, hrrr_z500.d16.gz, hrrr_zlines.json.gz
             the same fields from the HRRR run that starts at the same time, at the same 6-hourly
             times out to 48 hours, on the same grid (see hrrr.py)
  hrrrcast_t2m.u8.gz, hrrrcast_d2m.u8.gz, hrrrcast_hi.u8.gz, hrrrcast_tp.u8.gz, hrrrcast_z500.d16.gz,
  hrrrcast_zlines.json.gz
             the same fields from the HRRRCast ensemble mean (NOAA GSL's experimental AI HRRR) run
             that starts at the same time, if NOAA's public bucket still has it (see hrrrcast.py)
  ens/       the HRRRCast ensemble page's data: every member, statistics and probabilities (see ensemble.py)
  meta.json  run id, start time, valid times, build time, file sizes, and the HRRR run and how many
             times it covers ("complete" is false while later HRRR hours are still to come)
Row 0 is the north edge. The map outlines, lower-48 mask and cities are in site/data/geo.json,
made once by make_geo.py; this script checks the run is on the same grid.

usage: python scripts/build.py [--site site] [--if-newer-than RUN_ID]
"""
import argparse, datetime as dt, gzip, json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import contours  # noqa: E402
import ensemble  # noqa: E402
import hrrr  # noqa: E402
import hrrrcast  # noqa: E402
import thermo  # noqa: E402

import numpy as np
import pystac_client
import xarray as xr
from obspec_utils.readers import BlockStoreReader
from obstore.store import HTTPStore

STAC = "https://planetarycomputer.microsoft.com/api/stac/v1"
COLLECTION = "nested-eagle-conus"
VARS = ["2m_temperature", "2m_specific_humidity", "surface_pressure", "total_precipitation_6hr"]
HRRR_STEPS = 9          # hours 0, 6, ..., 48: HRRR's 00, 06, 12 and 18Z runs reach 48 hours
HRRR_WAIT_HOURS = 12    # after this long, stop waiting for missing HRRR hours


def _deg_f(F):
    return np.where(np.isnan(F), 255, np.clip(np.round(F + 60), 0, 254)).astype(np.uint8)


def encode_z500(z_m):
    """500 mb height [time][row][col] in metres -> bytes, as described at the top of this file.

    Each step is taken from the previous *stored* value and capped at +-127 m, so a step that big (none
    happens at 6 km) costs one square's accuracy and the rest of the row stays exact. Missing values
    (none in practice) are stored as the value to their left."""
    nt, ny, nx = z_m.shape
    z = np.where(np.isnan(z_m), np.nan, np.round(z_m - 4000))
    out = []
    for t in range(nt):
        prev = np.nan_to_num(z[t, :, 0], nan=1500).clip(0, 65534)
        steps = np.empty((ny, nx - 1), np.uint8)
        for c in range(1, nx):
            want = z[t, :, c]
            d = np.where(np.isnan(want), 0, np.clip(want - prev, -127, 127))
            steps[:, c - 1] = (d + 128).astype(np.uint8)
            prev = prev + d
        out.append(np.nan_to_num(z[t, :, 0], nan=1500).clip(0, 65534).astype("<u2").tobytes() + steps.tobytes())
    return b"".join(out)


def encode(t_kelvin, td_kelvin, p_mm, z_m):
    """The page's data files (row 0 = north): file name -> bytes. 1-byte codes use 255 for missing."""
    return {
        "t2m": _deg_f(thermo.k_to_f(t_kelvin)),
        "d2m": _deg_f(thermo.k_to_f(td_kelvin)),
        "hi": _deg_f(thermo.heat_index_f(t_kelvin, td_kelvin)),
        "tp": np.where(np.isnan(p_mm), 255, np.clip(np.round(np.sqrt(np.maximum(p_mm, 0)) * 30), 0, 254)).astype(np.uint8),
        "z500": encode_z500(z_m),
        "zlines": contours.encode(z_m),
    }


EXT = {"z500": ".d16.gz", "zlines": ".json.gz"}  # every other file is .u8.gz


def write(out, prefix, codes):
    sizes = {}
    for name, arr in codes.items():
        path = os.path.join(out, f"{prefix}{name}{EXT.get(name, '.u8.gz')}")
        with open(path, "wb") as fh:
            fh.write(gzip.compress(arr if isinstance(arr, bytes) else arr.tobytes(), 9))
        sizes[name] = os.path.getsize(path)
    return sizes


def newest_item():
    cat = pystac_client.Client.open(STAC, parameters={"sign": "true"})  # the API returns signed asset URLs
    return next(iter(cat.search(collections=[COLLECTION], sortby="-datetime", max_items=1).items()))


def open_run(item, variables, load=True, z500=False):
    """Read only the named variables of one run (the file is about 5 GB, these are about 260 MB),
    plus the 500 mb height if asked (about 70 MB more: the file stores each level separately)."""
    with BlockStoreReader(HTTPStore.from_url(item.assets["conus"].href), "") as f, \
            xr.open_dataset(f, engine="h5netcdf", chunks={}) as ds:
        sub = ds[variables]
        if z500:
            sub = sub.assign(z500=ds["geopotential_height"].sel(level=500, drop=True))
        return sub.load() if load else sub.compute()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--site", default="site")
    ap.add_argument("--if-newer-than", default="", help="exit without building if the newest run has this id")
    a = ap.parse_args()
    out = os.path.join(a.site, "data")

    item = newest_item()
    print("newest run:", item.id)
    if item.id == a.if_newer_than:
        print("already built; nothing to do")
        return
    ds = open_run(item, VARS, z500=True)

    geo = json.load(open(os.path.join(out, "geo.json")))
    x, y = ds.x.values, ds.y.values
    if (len(x), len(y)) != (geo["nx"], geo["ny"]) or abs(x[0] - geo["grid"]["x0"]) > 1 or abs(y[-1] - geo["grid"]["ytop"]) > 1:
        sys.exit("The model grid changed: rerun scripts/make_geo.py and commit site/data/geo.json")

    t2m = ds["2m_temperature"].values[:, ::-1, :]
    d2m = thermo.dewpoint_k(ds["2m_specific_humidity"].values[:, ::-1, :], ds["surface_pressure"].values[:, ::-1, :], t2m)
    sizes = write(out, "", encode(t2m, d2m,
                                  ds["total_precipitation_6hr"].values[:, ::-1, :],
                                  ds["z500"].values[:, ::-1, :]))
    times = [str(v)[:19] + "Z" for v in ds.time.values]
    init_s = item.properties["start_datetime"][:19] + "Z"
    now = dt.datetime.now(dt.timezone.utc)

    # HRRR and HRRRCast from the same start time, at the same 6-hourly times, for the comparison views
    init = dt.datetime.fromisoformat(init_s.replace("Z", "+00:00"))
    steps = min(HRRR_STEPS, len(times))
    waited = (now - init).total_seconds() / 3600 > HRRR_WAIT_HOURS

    def compare(mod, name, prefix):
        try:
            f, n = mod.read(init, steps, len(y), len(x))
        except Exception as e:  # the Nested-EAGLE page still updates without it
            print(f"{name} could not be read:", e)
            f, n = {}, 0
        for old in os.listdir(out):  # files left from an earlier run must not be shown with this one
            if old.startswith(prefix) and not n:
                os.remove(os.path.join(out, old))
        sizes = write(out, prefix, encode(f["t2m"], f["d2m"], f["tp"], f["z500"])) if n else {}
        print(f"{name} {init:%Y-%m-%d %H}Z: {n} of {steps} times, {sum(sizes.values()) / 1e6:.1f} MB")
        return {"run": init_s, "n": n, "complete": n == steps or waited, "sizes": sizes}

    meta = {
        "id": item.id,
        "init": init_s,
        "times": times,
        "built": now.strftime("%Y-%m-%dT%H:%MZ"),
        "sizes": sizes,
        "hrrr": compare(hrrr, "HRRR", "hrrr_"),
        "hrrrcast": compare(hrrrcast, "HRRRCast", "hrrrcast_"),
    }
    # every HRRRCast member, for the ensemble page; only once the ensemble mean above has all its hours
    ens = ensemble.build(out, init, steps, len(y), len(x)) if meta["hrrrcast"]["n"] == steps or waited else {"n": 0}
    meta["ens"] = {"run": init_s, "complete": ens["n"] == steps or waited, **ens}
    json.dump(meta, open(os.path.join(out, "meta.json"), "w"))
    print(f"built {item.id}: {len(times)} times, {sum(sizes.values()) / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
