# Nested-EAGLE latest run: web map

An interactive map of the newest NOAA Nested-EAGLE CONUS forecast (experimental AI model, 6 km):
2 m air temperature, 2 m dewpoint, heat index, precipitation and 500 mb height every 6 hours out to 240 hours,
with point forecasts and a city table.
The map zooms (scroll, pinch, double-click or the + and − buttons) and pans by dragging, and an address
search jumps to any place on the map.

**Compare all** shows Nested-EAGLE next to HRRR (NOAA's operational 3 km model), with HRRRCast (NOAA GSL's
experimental AI version of HRRR; the page shows the mean of its 18-member ensemble) below. Both are the runs
that start at the same time as the Nested-EAGLE run, at the same 6-hourly times, out to 48 hours. One slider, one
zoom and one address search drive all the maps; hovering one map shows the value under the cursor on all of them;
the point panel, chart and city table show every model. Link straight to it with `?compare=1`.

**Difference** subtracts any two of the three models, picked with the tick buttons above the map, on a diverging
colour scale (red/blue; green/brown for precipitation), plus the lower-48 average difference and its typical size
(RMS). The order is fixed (Nested-EAGLE, then HRRRCast, then HRRR; the earlier minus the later) and the heading
says what is subtracted from what. Link to it with `?compare=diff`, and to a pair with
`?compare=diff&models=hrrrcast,hrrr` (names: `nested-eagle`, `hrrr`, `hrrrcast`).

NOAA's public HRRRCast bucket (`noaa-gsl-experimental-pds`, `HRRRCast/`) keeps only the last few days, so an
older Nested-EAGLE run may have no matching HRRRCast run; HRRRCast is then greyed out.

**500 mb height: Minus zonal mean** subtracts, from each grid square, the mean height of all squares on the
map in the same 0.25° latitude band (per model and time), leaving troughs, ridges and small-scale detail.
In the Difference view it compares those anomalies, so differences in each model's overall height at a
latitude drop out. **Fit to view** (difference maps and 500 mb height) stretches the colour scale over the
values in the part of the map on screen and follows zoom and pan. Link to them with `?field=z&anom=1&scale=fit`
(add `&compare=diff` for the difference).

Heights are stored to the nearest metre. An earlier version rounded them to 6 m, which caused fine diagonal
stripes in the difference map.

Nested-EAGLE has no dewpoint output, so 2 m dewpoint is derived from its 2 m specific humidity and surface
pressure. Heat index uses the NWS formula and is computed the same way for every model, from 2 m air
temperature and dewpoint (for HRRR, from its own 2 m dewpoint, averaged onto the 6 km grid).

A GitHub Action checks Planetary Computer every hour. When a newer run is out, it downloads that run's
fields (about 330 MB read), plus the matching HRRR fields (about 32 MB read, by byte range, from NOAA's
HRRR archive on AWS) and HRRRCast fields (about 70 MB, by byte range, from NOAA GSL's bucket), packs them into `site/data/` (about 25 MB) and redeploys
the page on GitHub Pages. Nothing runs on the WordPress server; WordPress shows the page in a frame.

## Files

| Path | What it is |
|---|---|
| `site/index.html` | The page. Light mode only. Its font, Proxima Nova, comes from the Adobe Fonts kit that epic.noaa.gov uses (`use.typekit.net/qjp5ifr.css`); everything else is its own files. |
| `site/data/geo.json` | Map outlines, lower-48 mask and city grid squares. Made once by `scripts/make_geo.py`; committed. |
| `site/data/meta.json`, `*.u8.gz` | The current run: `t2m` (2 m air temperature), `d2m` (2 m dewpoint), `hi` (heat index), `tp`, `z500` (`z500.d16.gz`, to the nearest metre, fetched only when a visitor opens the 500 mb view; format in `scripts/build.py`). Made by `scripts/build.py` on every update; not committed. |
| `site/data/hrrr_*.u8.gz`, `hrrr_z500.d16.gz` | The matching HRRR fields (the same five), same formats and grid, times 0 to 48 hours. Not committed. |
| `site/data/hrrrcast_*` | The same five fields from the matching HRRRCast ensemble-mean run, when there is one. Not committed. |
| `scripts/build.py` | Finds the newest run and writes the data files. |
| `scripts/hrrrcast.py` | Reads the HRRRCast ensemble mean with `hrrr.read`: same grid, same GRIB2 layout, different address. |
| `scripts/hrrr.py` | Reads HRRR onto the page's grid. Nested-EAGLE's 6 km grid is the HRRR 3 km grid coarsened by 2, so each square is the average of a 2×2 block of HRRR squares, with no interpolation. Decodes GRIB2 with `pygrib`. |
| `scripts/thermo.py` | Dewpoint from specific humidity and pressure, and the NWS heat index. |
| `scripts/make_geo.py` | One-time outline builder (needs `cartopy shapely` too). Rerun only if the model grid changes; `build.py` stops with a message if it does. |
| `.github/workflows/update.yml` | The hourly job. |
| `wordpress-embed.html` | The code to paste into WordPress. |

## Set up (once)

1. Create a GitHub repository (for example under the EPIC organization) and push this folder to its `main` branch.
2. In the repository: **Settings → Pages → Build and deployment → Source: GitHub Actions**.
3. **Actions → Update Nested-EAGLE page → Run workflow.** After 2 to 3 minutes the page is live at
   `https://<owner>.github.io/<repository>/`; the address also shows on the run's summary.
4. In WordPress, add a **Custom HTML** block to the page and paste `wordpress-embed.html`, with both
   `PAGES_URL` replaced by that address (no trailing slash). The frame sizes itself to the map page.
   The resizing script needs an account allowed to post unfiltered HTML (on a multisite network, a super admin).
   Without the script, the fixed 1500 px height still works, with a scroll bar inside the frame.

## Things to check with the site's web team

- The site's Content Security Policy must allow framing the GitHub Pages address (`frame-src`).
- Any NOAA review needed for embedding content hosted outside noaa.gov, and the disclaimer wording.
  The page says the model is experimental and not an official forecast, and links to weather.gov.
- The address search sends what a visitor types to OpenStreetMap's free Nominatim service
  (only when they press Search). Its usage policy allows light use with attribution, which the page shows;
  if the page gets heavy traffic, switch to a paid or self-hosted geocoder. Typing "lat, lon" needs no service.

## Running it by hand

```bash
python -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python scripts/build.py --site site
cd site && python -m http.server 8000     # then open http://localhost:8000
```

## Notes

- Runs come out every 6 hours, and each appears on Planetary Computer several hours after its start time.
  The hourly check costs a few seconds when nothing is new.
- HRRR's 48-hour forecast is usually published within about 2 hours of its start, before the Nested-EAGLE
  run, so the comparison is normally complete at once. If some HRRR hours are still missing, `meta.json`
  says `"complete": false` and the next hourly check rebuilds the same run to fill them in (it stops
  waiting 12 hours after the start time). If HRRR can't be read at all, the page still updates and the
  HRRR choice is greyed out (**Compare all** and **Difference** too, if HRRRCast is also missing).
- HRRR precipitation is turned into 6-hour amounts by subtracting its running totals, to match Nested-EAGLE.
- GitHub pauses scheduled workflows after 60 days without repository activity. The workflow re-enables
  itself once a day to prevent that; if it is ever paused anyway, use **Actions → Enable workflow**.
- Actions minutes: unlimited for a public repository; about 1,000 a month for a private one.
- Temperature, dewpoint and heat index are stored to the nearest 1 °F; precipitation on a square-root scale (finer for small amounts);
  500 mb height to the nearest metre (it was 6 m, which striped the difference map). The page contours heights every 60 m on a smoothed half-resolution copy.
