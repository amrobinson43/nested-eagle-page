"""Build the page's forecast data from the newest Nested-EAGLE CONUS run.

Writes into site/data/:
  t2m.u8.gz  gzip of uint8 [time][row][col]; 2 m air temperature, code = round(degF + 60), 255 = missing
  d2m.u8.gz  2 m dewpoint, same code; derived from 2 m specific humidity and surface pressure (thermo.py)
  hi.u8.gz   heat index (NWS formula, from 2 m air temperature and dewpoint), same code
  tp.u8.gz   gzip of uint8 [time][row][col]; code = round(sqrt(mm) * 30), 255 = missing
  z500.u8.gz gzip of uint8 [time][row][col]; 500 mb height, code = round((m - 4600) / 6), 255 = missing
  hrrr_t2m.u8.gz, hrrr_d2m.u8.gz, hrrr_hi.u8.gz, hrrr_tp.u8.gz, hrrr_z500.u8.gz
             the same five fields from the HRRR run that starts at the same time, at the same 6-hourly
             times out to 48 hours, on the same grid (see hrrr.py)
  meta.json  run id, start time, valid times, build time, file sizes, and the HRRR run and how many
             times it covers ("complete" is false while later HRRR hours are still to come)
Row 0 is the north edge. The map outlines, lower-48 mask and cities are in site/data/geo.json,
made once by make_geo.py; this script checks the run is on the same grid.

usage: python scripts/build.py [--site site] [--if-newer-than RUN_ID]
"""
import argparse, datetime as dt, gzip, json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hrrr  # noqa: E402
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


def encode(t_kelvin, td_kelvin, p_mm, z_m):
    """The page's 1-byte codes (row 0 = north); 255 = missing."""
    return {
        "t2m": _deg_f(thermo.k_to_f(t_kelvin)),
        "d2m": _deg_f(thermo.k_to_f(td_kelvin)),
        "hi": _deg_f(thermo.heat_index_f(t_kelvin, td_kelvin)),
        "tp": np.where(np.isnan(p_mm), 255, np.clip(np.round(np.sqrt(np.maximum(p_mm, 0)) * 30), 0, 254)).astype(np.uint8),
        "z500": np.where(np.isnan(z_m), 255, np.clip(np.round((z_m - 4600) / 6), 0, 254)).astype(np.uint8),
    }


def write(out, prefix, codes):
    sizes = {}
    for name, arr in codes.items():
        path = os.path.join(out, f"{prefix}{name}.u8.gz")
        with open(path, "wb") as fh:
            fh.write(gzip.compress(arr.tobytes(), 9))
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

    # HRRR from the same start time, at the same 6-hourly times, for the side-by-side view
    init = dt.datetime.fromisoformat(init_s.replace("Z", "+00:00"))
    steps = min(HRRR_STEPS, len(times))
    try:
        hf, n = hrrr.read(init, steps, len(y), len(x))
    except Exception as e:  # the Nested-EAGLE page still updates without HRRR
        print("HRRR could not be read:", e)
        hf, n = {}, 0
    hsizes = write(out, "hrrr_", encode(hf["t2m"], hf["d2m"], hf["tp"], hf["z500"])) if n else {}
    waited = (now - init).total_seconds() / 3600 > HRRR_WAIT_HOURS

    meta = {
        "id": item.id,
        "init": init_s,
        "times": times,
        "built": now.strftime("%Y-%m-%dT%H:%MZ"),
        "sizes": sizes,
        "hrrr": {"run": init_s, "n": n, "complete": n == steps or waited, "sizes": hsizes},
    }
    json.dump(meta, open(os.path.join(out, "meta.json"), "w"))
    print(f"built {item.id}: {len(times)} times, {sum(sizes.values()) / 1e6:.1f} MB; "
          f"HRRR {init:%Y-%m-%d %H}Z: {n} of {steps} times, {sum(hsizes.values()) / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
