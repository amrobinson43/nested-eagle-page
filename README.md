# Nested-EAGLE latest run: web map

An interactive map of the newest NOAA Nested-EAGLE CONUS forecast (experimental AI model, 6 km):
2 m temperature, precipitation and 500 mb height every 6 hours out to 240 hours, with point forecasts and a city table.
The map zooms (scroll, pinch, double-click or the + and − buttons) and pans by dragging, and an address
search jumps to any place on the map.

A GitHub Action checks Planetary Computer every hour. When a newer run is out, it downloads that run's
three fields (about 200 MB read, about 25 seconds), packs them into `site/data/` (about 10 MB) and redeploys
the page on GitHub Pages. Nothing runs on the WordPress server; WordPress shows the page in a frame.

## Files

| Path | What it is |
|---|---|
| `site/index.html` | The page. Loads only its own files: no fonts, scripts or trackers from other sites. |
| `site/data/geo.json` | Map outlines, lower-48 mask and city grid squares. Made once by `scripts/make_geo.py`; committed. |
| `site/data/meta.json`, `*.u8.gz` | The current run (`z500.u8.gz` is fetched only when a visitor opens the 500 mb view). Made by `scripts/build.py` on every update; not committed. |
| `scripts/build.py` | Finds the newest run and writes the data files. |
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
- GitHub pauses scheduled workflows after 60 days without repository activity. The workflow re-enables
  itself once a day to prevent that; if it is ever paused anyway, use **Actions → Enable workflow**.
- Actions minutes: unlimited for a public repository; about 1,000 a month for a private one.
- Temperature is stored to the nearest 1 °F; precipitation on a square-root scale (finer for small amounts);
  500 mb height to the nearest 6 m. The page contours heights every 60 m on a smoothed half-resolution copy.
