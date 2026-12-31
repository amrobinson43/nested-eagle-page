"""500 mb height contour lines for the page, smoothed with MetPy.

Height fields are smoothed with metpy.calc.smooth_gaussian (MetPy's version of GEMPAK's GWFS filter, the usual
way to clean up height and pressure contours) before the lines are traced with contourpy, the tracer matplotlib
uses. Every model gets the same smoothing. Only the lines are smoothed: the map's colours, the point values and
the difference maps use the unsmoothed heights.
"""
import json

import contourpy
import numpy as np
from metpy.calc import smooth_gaussian

STEP = 60      # metres between lines
DEGREE = 20    # MetPy's n: features n grid squares across (n * 6 km = 120 km) are cut to about 1/e


def lines(z_m, degree=DEGREE):
    """One height field [row][col] in metres (row 0 = north) -> [[level, [x, y] points], ...] in map
    coordinates: grid squares from the map's top-left corner, so a square's centre is at +0.5."""
    if not np.isfinite(z_m).all():  # none in practice; a gap would spread through the filter
        return []
    s = np.asarray(smooth_gaussian(z_m.astype(np.float64), degree))
    ny, nx = s.shape
    gen = contourpy.contour_generator(np.arange(nx) + 0.5, np.arange(ny) + 0.5, s)
    first, last = np.ceil(s.min() / STEP) * STEP, s.max()
    return [[int(lev), q] for lev in np.arange(first, last, STEP) for q in gen.lines(lev)]


def encode(z_m):
    """Heights [time][row][col] -> JSON bytes: for each time, [level, x0, y0, dx1, dy1, ...] per line, in
    tenths of a grid square (whole numbers; each point after the first is the change from the one before)."""
    out = []
    for z in z_m:
        t = []
        for lev, q in lines(z):
            p = np.round(q * 10).astype(int)
            d = np.vstack([p[:1], np.diff(p, axis=0)])
            keep = np.r_[True, (d[1:] != 0).any(axis=1)]
            t.append([lev, *d[keep].ravel().tolist()])
        out.append(t)
    return json.dumps(out, separators=(",", ":")).encode()
