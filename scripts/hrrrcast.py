"""HRRRCast forecasts on the Nested-EAGLE grid, for the comparison.

HRRRCast is NOAA GSL's experimental AI version of HRRR. It runs every hour out to 48 hours, as an
18-member ensemble, on exactly HRRR's 3 km grid, and writes GRIB2 files with .idx indexes like HRRR's,
so it is read with hrrr.read (byte ranges, then 2x2 block means onto the 6 km grid). The page uses the
ensemble mean ("avg" files). NOAA keeps only the last few days of runs in this public bucket.
"""
import hrrr

URL = ("https://noaa-gsl-experimental-pds.s3.amazonaws.com/HRRRCast/"
       "{d:%Y%m%d}/{d:%H}/hrrrcast.avg.t{d:%H}z.pgrb2.f{f:02d}")


def read(init, steps, ny, nx, log=print):
    """Same as hrrr.read, for the HRRRCast ensemble mean starting at `init`."""
    return hrrr.read(init, steps, ny, nx, log, url=URL, name="HRRRCast")
