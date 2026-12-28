"""HRRR forecasts on the Nested-EAGLE grid, for the side-by-side comparison.

Nested-EAGLE's 6 km CONUS grid is the HRRR 3 km grid coarsened by 2: same Lambert projection and sphere,
and each 6 km square is exactly a 2x2 block of HRRR squares, starting 50 squares in from HRRR's
south-west corner. So HRRR goes onto the page's grid by averaging those blocks, with no interpolation.

Only the fields the page shows (2 m air temperature and dewpoint, precipitation, 500 mb height) are downloaded, by byte range, using each file's .idx index
(about 3.5 MB per forecast hour instead of about 150 MB), from NOAA's HRRR archive on AWS.
"""
import time
import urllib.error
import urllib.request

import numpy as np

URL = "https://noaa-hrrr-bdp-pds.s3.amazonaws.com/hrrr.{d:%Y%m%d}/conus/hrrr.t{d:%H}z.wrfsfcf{f:02d}.grib2"
OFF = 50                       # HRRR squares between its south-west corner and the page grid's
HRRR_NX, HRRR_NY = 1799, 1059
SW = (21.138123, -122.719528)  # HRRR's first grid point (lat, lon)


def _get(url, rng=None, tries=3):
    for n in range(tries):
        try:
            req = urllib.request.Request(url, headers={"Range": f"bytes={rng[0]}-{rng[1]}"} if rng else {})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            if n == tries - 1:
                raise
        except (urllib.error.URLError, TimeoutError):
            if n == tries - 1:
                raise
        time.sleep(2 * (n + 1))


def _messages(url, wants):
    """Download and decode the GRIB2 messages whose .idx line contains each wanted text."""
    import pygrib  # only needed here

    idx = _get(url + ".idx")
    if idx is None:
        return None
    lines = idx.decode().strip().splitlines()
    starts = [int(l.split(":")[1]) for l in lines]
    out = {}
    for name, want in wants.items():
        hit = [i for i, l in enumerate(lines) if want in l]
        if not hit:
            return None
        i = hit[0]
        buf = _get(url, (starts[i], starts[i + 1] - 1 if i + 1 < len(starts) else ""))
        if buf is None:
            return None
        g = pygrib.fromstring(buf)
        if (g["Nx"], g["Ny"]) != (HRRR_NX, HRRR_NY) or abs(g["latitudeOfFirstGridPointInDegrees"] - SW[0]) > 1e-3:
            raise RuntimeError("the HRRR grid changed; the comparison needs updating")
        out[name] = np.asarray(g.values, dtype=np.float64)
    return out


def _coarsen(a, ny, nx):
    """HRRR 3 km field (row 0 = south) -> page grid (row 0 = north), averaging 2x2 blocks."""
    sub = a[OFF:OFF + 2 * ny, OFF:OFF + 2 * nx].reshape(ny, 2, nx, 2).mean(axis=(1, 3))
    return sub[::-1]


def read(init, steps, ny, nx, log=print, url=URL, name="HRRR"):
    """HRRR run starting at `init` (a UTC datetime), at forecast hours 0, 6, 12, ... for up to `steps` steps.
    `url` and `name` let hrrrcast.py read HRRRCast, which uses the same grid and file layout.

    Returns (fields, n): fields maps t2m (K), d2m (2 m dewpoint, K), tp (mm in the 6 hours ending then; NaN at hour 0) and
    z500 (m) to float arrays [n][row][col]; n is how many steps, from hour 0, were all found.
    """
    t2m, d2m, z500, apcp = [], [], [], []
    for k in range(steps):
        f = 6 * k
        wants = {"t2m": ":TMP:2 m above ground:", "d2m": ":DPT:2 m above ground:", "z500": ":HGT:500 mb:"}
        if f:
            # the index writes whole days as days: "0-6 hour acc", "0-1 day acc", "0-36 hour acc", "0-2 day acc"
            wants["apcp"] = f":APCP:surface:0-{f // 24} day acc" if f % 24 == 0 else f":APCP:surface:0-{f} hour acc"
        m = _messages(url.format(d=init, f=f), wants)
        if m is None:
            log(f"{name} {init:%Y-%m-%d %H}Z f{f:02d}: not available (yet)")
            break
        t2m.append(_coarsen(m["t2m"], ny, nx))
        d2m.append(_coarsen(m["d2m"], ny, nx))
        z500.append(_coarsen(m["z500"], ny, nx))
        apcp.append(_coarsen(m["apcp"], ny, nx) if f else np.zeros((ny, nx)))
    n = len(t2m)
    if not n:
        return {}, 0
    tp = [np.full((ny, nx), np.nan)] + [np.maximum(apcp[k] - apcp[k - 1], 0) for k in range(1, n)]
    return {"t2m": np.stack(t2m), "d2m": np.stack(d2m), "tp": np.stack(tp), "z500": np.stack(z500)}, n
