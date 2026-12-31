"""Data for the HRRRCast ensemble page (site/ensemble.html): all 18 members, their statistics and the
published probabilities, for the HRRRCast run that starts with the Nested-EAGLE run on the main page.

Everything is on the page's 6 km grid (2x2 block means, as in hrrr.py), at hours 0, 6, ..., 48.
Written to site/data/ens/ (row 0 = north; [time][row][col] unless noted):
  {who}_{field}.u8.gz    who: m00..m17, or mean, min, max, sd (standard deviation) over the members
      t2m, d2m, hi       degF + 60                          (sd: degF * 10)
      tp                 6-hour precipitation, sqrt(mm) * 18
      ap                 total since the start, sqrt(mm) * 10     (statistics only)
      refc               composite reflectivity, dBZ * 3    (sd: dBZ * 8)
  {who}_z500.d16.gz      500 mb height, as build.encode_z500;  sd_z500.u8.gz is metres * 2
  {who}_zlines.json.gz   contour lines (contours.py), for the members and the mean
  prob_{field}_{limit}.u8.gz   HRRRCast's own probability (%) of more than `limit` (tp, refc) or below it (t2m)
  pt/{row}_{col}.gz      every member's values for one 16x16-square tile, for the box plots: t2m, d2m, hi,
                         tp, refc as above, uint8 [time][member][row][col] each; then for z500 one uint16
                         (little-endian, metres above 4000) per time, and uint8 steps of 2 m above it.
255 = missing in every uint8 file except the probability files' 0-100 and the z500 steps. The statistics are
worked out from the stored (rounded) member values, so the maps and the box plots always agree.
"""
import gzip, multiprocessing, os, shutil
from concurrent.futures import ProcessPoolExecutor, ThreadPoolExecutor

import numpy as np

import contours
import hrrr
import thermo

URL = ("https://noaa-gsl-experimental-pds.s3.amazonaws.com/HRRRCast/"
       "{{d:%Y%m%d}}/{{d:%H}}/hrrrcast.{who}.t{{d:%H}}z.pgrb2.f{{f:02d}}")
MEMBERS = 18
TILE = 16
PROB = {"tp": [12.7, 25.4, 50.8, 76.2, 127], "refc": [10, 20, 30, 40, 50],   # more than: mm in 6 hours; dBZ
        "t2m": [32]}                                                         # below, degF: the only one published
U8 = ["t2m", "d2m", "hi", "tp", "refc"]                                      # order in the tile files


def _code(v, f):
    """Values -> uint8 codes, rounding halves up as the page does."""
    with np.errstate(invalid="ignore"):
        c = np.floor(f(v) + 0.5)
    return np.where(np.isnan(c), 255, np.clip(c, 0, 254)).astype(np.uint8)


ENC = {"t": lambda v: v + 60, "tp": lambda v: np.sqrt(np.maximum(v, 0)) * 18,
       "ap": lambda v: np.sqrt(np.maximum(v, 0)) * 10, "refc": lambda v: v * 3}
DEC = {"t": lambda c: c - 60.0, "tp": lambda c: (c / 18.0) ** 2, "refc": lambda c: c / 3.0}
SD = {"t": lambda s: s * 10, "refc": lambda s: s * 8, "tp": ENC["tp"], "ap": ENC["ap"], "z500": lambda s: s * 2}
kind = lambda name: "t" if name in ("t2m", "d2m", "hi") else name


def _decode(name, codes):
    return np.where(codes == 255, np.nan, DEC[kind(name)](codes.astype(np.float32)))


def _save(path, data):
    with open(path, "wb") as fh:
        fh.write(gzip.compress(data if isinstance(data, bytes) else data.tobytes(), 6))
    return os.path.getsize(path)


def _encode_z500(z):
    from build import encode_z500  # build.py imports this module, so not at the top
    return encode_z500(z)


def _member(job):
    """Download one member, write its map files, and return its codes."""
    out, init, m, steps, ny, nx = job
    url, F, before = URL.format(who=f"m{m:02d}"), [], np.zeros((ny, nx))
    for k in range(steps):
        f = 6 * k
        wants = {"t2m": ":TMP:2 m above ground:", "d2m": ":DPT:2 m above ground:", "z500": ":HGT:500 mb:",
                 "refc": ":REFC:entire atmosphere:"}
        if f:
            wants["apcp"] = f":APCP:surface:0-{f // 24} day acc" if f % 24 == 0 else f":APCP:surface:0-{f} hour acc"
        got = hrrr._messages(url.format(d=init, f=f), wants)
        if got is None:
            break
        g = {name: hrrr._coarsen(a, ny, nx) for name, a in got.items()}
        g["tp"] = np.maximum(g["apcp"] - before, 0) if f else np.full((ny, nx), np.nan)
        before = g.pop("apcp", before)
        F.append(g)
    if not F:
        return None
    F = {name: np.stack([g[name] for g in F]) for name in F[0]}
    codes = {"t2m": _code(thermo.k_to_f(F["t2m"]), ENC["t"]), "d2m": _code(thermo.k_to_f(F["d2m"]), ENC["t"]),
             "hi": _code(thermo.heat_index_f(F["t2m"], F["d2m"]), ENC["t"]),
             "tp": _code(F["tp"], ENC["tp"]), "refc": _code(F["refc"], ENC["refc"])}
    who, sizes = f"m{m:02d}", {}
    for name, c in codes.items():
        sizes[f"{who}_{name}"] = _save(f"{out}/{who}_{name}.u8.gz", c)
    sizes[f"{who}_z500"] = _save(f"{out}/{who}_z500.d16.gz", _encode_z500(F["z500"]))
    sizes[f"{who}_zlines"] = _save(f"{out}/{who}_zlines.json.gz", contours.encode(F["z500"]))
    codes["z500"] = np.floor(F["z500"] - 4000 + 0.5).astype(np.uint16)
    return codes, sizes


def _statistics(out, C, n):
    """Mean, lowest, highest and standard deviation over the members, from their stored values."""
    sizes, S = {}, {}
    for name in U8 + ["ap", "z500"]:
        rows = {w: [] for w in ("mean", "min", "max", "sd")}
        total = 0
        for t in range(n):
            if name == "ap":
                if t:
                    total = total + _decode("tp", np.stack([c["tp"][t] for c in C]))
                v = total if t else np.zeros((len(C), *C[0]["tp"].shape[1:]), np.float32)
            elif name == "z500":
                v = np.stack([c["z500"][t] for c in C]).astype(np.float32) + 4000
            else:
                v = _decode(name, np.stack([c[name][t] for c in C]))
            for w, f in (("mean", np.mean), ("min", np.min), ("max", np.max), ("sd", np.std)):
                rows[w].append(f(v, axis=0, dtype=np.float64) if w in ("mean", "sd") else f(v, axis=0))
        for w in rows:
            a = np.stack(rows[w])
            if w == "sd":
                S[f"sd_{name}", ".u8.gz"] = _code(a, SD[kind(name)])
            elif name == "z500":
                S[f"{w}_z500", ".d16.gz"] = _encode_z500(a)
                if w == "mean":
                    S["mean_zlines", ".json.gz"] = contours.encode(a)
            else:
                S[f"{w}_{name}", ".u8.gz"] = _code(a, ENC[kind(name)])
    with ThreadPoolExecutor(4) as ex:
        for (stem, _), size in zip(S, ex.map(lambda i: _save(f"{out}/{i[0][0]}{i[0][1]}", i[1]), S.items())):
            sizes[stem] = size
    return sizes


def _tiles(out, C, n):
    os.makedirs(f"{out}/pt")
    A = {name: np.stack([c[name][:n] for c in C], axis=1) for name in U8 + ["z500"]}   # [time][member][row][col]
    ny, nx = A["t2m"].shape[2:]

    def one(rc):
        r, c = rc
        box = (slice(None), slice(None), slice(r * TILE, (r + 1) * TILE), slice(c * TILE, (c + 1) * TILE))
        z = A["z500"][box].astype(np.int32)
        base = z.min(axis=(1, 2, 3))
        steps = np.minimum((z - base[:, None, None, None] + 1) // 2, 255).astype(np.uint8)
        return _save(f"{out}/pt/{r}_{c}.gz", b"".join([*(A[name][box].tobytes() for name in U8),
                                                      base.astype("<u2").tobytes(), steps.tobytes()]))
    with ThreadPoolExecutor(8) as ex:
        return sum(ex.map(one, [(r, c) for r in range(-(-ny // TILE)) for c in range(-(-nx // TILE))]))


def _prob_hour(job):
    init, f, ny, nx = job
    when = f"{f} hour fcst" if f else "anl"
    wants = {("refc", v): f":REFC:entire atmosphere:{when}:prob >{v}:" for v in PROB["refc"]}
    wants["t2m", 32] = f":TMP:2 m above ground:{when}:prob <273.15:"
    if f:
        wants.update({("tp", v): f":APCP:surface:{f - 6}-{f} hour acc fcst:prob >{v}:" for v in PROB["tp"]})
    got = hrrr._messages(URL.format(who="prob").format(d=init, f=f), wants)
    if got is None:
        return None
    return {key: _code(hrrr._coarsen(a, ny, nx), lambda v: v) for key, a in got.items()}


def _probabilities(out, ex, init, n, ny, nx):
    H = list(ex.map(_prob_hour, [(init, 6 * k, ny, nx) for k in range(n)]))
    if any(h is None for h in H):
        print("HRRRCast probabilities: not available for every hour, so left out")
        return {}, {}
    none, sizes = np.full((ny, nx), 255, np.uint8), {}
    for name, limits in PROB.items():
        for v in limits:
            stem = f"prob_{name}_{v:g}"
            sizes[stem] = _save(f"{out}/{stem}.u8.gz", np.stack([h.get((name, v), none) for h in H]))
    return PROB, sizes


def build(data_dir, init, steps, ny, nx, workers=None):
    """Write data_dir/ens/ for the run starting at `init`; returns the "ens" entry for meta.json (n = 0 if none)."""
    out = os.path.join(data_dir, "ens")
    shutil.rmtree(out, ignore_errors=True)
    os.makedirs(out)
    try:
        # spawn, not fork: the caller has threads running
        with ProcessPoolExecutor(workers or min(8, 2 * (os.cpu_count() or 2)),
                                 mp_context=multiprocessing.get_context("spawn")) as ex:
            R = list(ex.map(_member, [(out, init, m, steps, ny, nx) for m in range(MEMBERS)]))
            n = 0 if any(r is None for r in R) else min(len(r[0]["t2m"]) for r in R)
            if not n:
                raise RuntimeError("not every member is available")
            prob, sizes = _probabilities(out, ex, init, n, ny, nx)
        C = [r[0] for r in R]
        for r in R:
            sizes.update(r[1])
        sizes.update(_statistics(out, C, n))
        points = _tiles(out, C, n)
    except Exception as e:  # the main page still updates without it
        print("HRRRCast ensemble could not be built:", e)
        shutil.rmtree(out, ignore_errors=True)
        return {"n": 0}
    print(f"HRRRCast ensemble {init:%Y-%m-%d %H}Z: {MEMBERS} members, {n} of {steps} times, "
          f"maps {sum(sizes.values()) / 1e6:.0f} MB, box plots {points / 1e6:.0f} MB")
    return {"n": n, "members": MEMBERS, "tile": TILE, "prob": prob, "sizes": sizes}
