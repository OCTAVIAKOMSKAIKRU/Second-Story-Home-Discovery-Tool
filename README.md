# Second Story Homes: Home Discovery Tool 🇿🇦

**Find a home you can actually afford, and see what is around it.**

A Second Story product, sharing its design system with Second Story Finance. Built for first-time buyers looking in from outside the property economy. It answers one question honestly: *what does this home cost me each month, and can I carry it?* Every figure traces back to a stated source or a stated assumption.

> **Status (13 Dec 2026): Phase 2 prototype, Phase 3 foundations in place.** The listing data is a Gauteng snapshot (108 listings, 48 suburbs). It does **not yet cover Cape Town**, and live refresh is blocked by the source (see [docs/DATA_SOURCING.md](docs/DATA_SOURCING.md)).

---

## The flow

| Step | What the user does | What it shows |
|---|---|---|
| **1 · Budget** | Enters gross income, deposit, monthly levies and rates; can edit rate and term | Price ceiling at 30% of income, how the snapshot splits (comfortable / stretch / over / price on request), First Home Finance eligibility flag |
| **2 · Discover** | Taps a suburb on a 3D map, adjusts a "surrounding area" radius | Suburb columns (height = listings, colour = how many fit the budget), neighbouring suburbs with distance, fit and median price |
| **3 · Compare** | Filters by suburb, verdict, bedrooms; opens cost breakdowns; shortlists | Listings ranked by monthly cost against income, not by price |
| **4 · Shortlist** | Downloads the shortlist as CSV | The shortlist with every figure and the assumptions used, plus what to do before making an offer |

Works on phone and desktop. Step pills scroll on small screens, the map resizes to the viewport, and all motion respects *reduce motion* and data-saver settings.

## How the numbers work

All calculations live in [`logic/`](logic/) as pure, tested functions. Every assumption, with its source, is in [`logic/assumptions.py`](logic/assumptions.py).

| Figure | Basis | Status |
|---|---|---|
| Bond repayment | Standard amortising loan | Tested against a published reference value |
| Default rate | Prime 10.75%, SARB MPC November 2026 | Checked 13 Dec 2026; user-editable; re-check each MPC |
| Comfortable / stretch | ≤ 25% / ≤ 30% of gross income | 30% is the common bank guideline; banks run their own checks |
| Transfer duty | SARS table from April 2025, reported unchanged for 2026/27 | R0 for every listing in this snapshot (all under R1.21m) |
| First Home Finance | Household income R3,501–R22,000/month | Eligibility flag only; no subsidy amount quoted (sources conflict) |
| Monthly levies and rates | **User's estimate**: listings don't carry them | Shown as missing when left at 0 |
| Your rent now | **User's figure** (optional) | Homes whose bond + extras is at or below it are counted and filterable |
| Local rent | Median **advertised** rent of similar homes (same bedroom band, else all sizes) in the same suburb, from Property24 `/to-rent/` area pages seen in the last 90 days ([`scripts/collect_rents.py`](scripts/collect_rents.py), [`logic/rents.py`](logic/rents.py)) | Shown only with ≥ 3 adverts; adverts, not signed leases; renting carries no levies, rates or maintenance |
| Rent benchmark | Phase 1 % of price | **Unverified assumption.** Shown labelled; never ranks or colours anything |
| Not included | Attorney fees, bond registration, moving costs | Stated in the app |

The Phase 1 "gross yield" has been retired as a headline. It was rent estimated from price, divided back by price, so it was the same number for every listing in a city.

## Architecture

```
app.py                  Streamlit entry: the four-step flow (UI only)
logic/                  Pure domain code, no Streamlit
  assumptions.py        every assumed number, with its source
  affordability.py      bond, transfer duty, verdicts, ceiling, First Home Finance band
  location.py           suburb / town / province from the listing URL path
  geo.py                distances and neighbouring suburbs
  availability.py       is it still for sale? last_seen bands, tile status, history upsert
  area.py               commute distances and nearby services per suburb (from data/area_profile.csv)
  listings.py           load history + geocodes + availability, rank, summarise by suburb
  validation.py         snapshot gates shared by the scrape and the app
ui/                     Same structure as Second Story Finance
  theme.py              page styling from the shared tokens
  components.py         interactive components (Streamlit components v2, no build step)
  map3d.py              3D suburb map (pydeck/deck.gl, ships with Streamlit, no API key)
  web/                  tokens.css + motion.js (copied from Finance), homes.js/.css, vendor/gsap.min.js
scraper/scraper.py      listing parser
run_scrape.py           scheduled scrape: validate, then replace the snapshot atomically or keep the old one
scripts/                geocode_suburbs.py (Nominatim, cached), area_profile.py (Overpass, cached), build_demo_data.py,
                        suburb_shapes.py (OSM outlines, cached), drive_times.py (OSRM), check_data.py (data checks), alert.sh (failure alerts), capture_tiles.py (live-page diagnostic)
data/                   property24_listings.csv (latest snapshot), listing_history.csv (every listing, first/last seen),
                        suburb_geocodes.csv, area_profile.csv, gautrain_stations.csv, suburb_shapes.geojson, drive_times.csv (when built)
demo/                   standalone HTML demo: index.html, maths.js (port of affordability.py, parity-tested), data.js (frozen snapshot)
tests/                  maths, JS/Python parity, parsers, availability, validation, area, data loading, app boot
docs/                   PHASE3_DATA_STANDARDS.md, DATA_SOURCING.md, WAREHOUSE.md (BigQuery + Dataform plan)
warehouse/              Dataform project: homes_raw -> homes_core -> homes_marts + assertions (compiles; not loaded yet)
schemas/                BigQuery load schemas for the ledger, listing history and rents
.github/workflows/      tests.yml (every push), scrape.yml (nightly), maintenance.yml (geocode, outlines, area),
                        drive_times.yml (OSRM road graph + drive times, monthly), warehouse.yml (Dataform compile)
```

**Rule carried over from Finance:** Python computes every figure, and the browser only draws and animates. GSAP 3.15.1 is vendored (no CDN) and drives motion. Without it, or with reduced motion on, the built-in helpers render final values.

## Run it

```bash
python -m venv .venv && source .venv/bin/activate
```

```bash
pip install -r requirements.txt -r requirements-dev.txt
```

```bash
streamlit run app.py
```

```bash
python -m pytest -q
```

The app reads the committed snapshot, so it doesn't scrape on start. The basemap is CARTO Voyager (roads, avenues and street names), loaded from CARTO's CDN in the user's browser with no API key. Check CARTO's basemap terms before commercial use. Google Maps tiles were not used: they need a billed API key that would be exposed in the browser.

### In a container

Two images, built and smoke-tested by `.github/workflows/containers.yml` (nothing is pushed or deployed yet). Neither holds `.git`, `.env` or any credential, and both run as a non-root user.

```bash
docker build -f Dockerfile.app -t homes-app . && docker run --rm -p 8080:8080 homes-app   # http://localhost:8080
```

```bash
docker build -f Dockerfile.job -t homes-job . && docker run --rm homes-job   # scrape + checks, no git, no BigQuery
```

The app image shows the `data/` of the commit it was built from. The job image runs `scripts/scheduled_scrape.py --no-git`; add `-e HOMES_GCP_PROJECT=your-gcp-project` to also load BigQuery once `bq` can sign in. Don't run the job image during the nightly window (20:23 SAST): it sends its own requests to Property24.

## The demo

`demo/index.html` is a standalone walkthrough of the same four steps, for showing the product without running Python. It reads a frozen snapshot (`python scripts/build_demo_data.py` rebuilds it) with no listing links, so it can never send anyone to a sold home. Motion uses GSAP 3.12.5 from cdnjs (the Finance demo's version); without it, or with reduced motion, final values render at once. Open it through any static server, for example `python -m http.server -d demo`, then visit `http://localhost:8000`.

## Data checks and alerts

- `python scripts/check_data.py` checks every `data/*.csv`: no merge conflict markers, unique keys, coordinates inside
  Gauteng, ISO timestamps not in the future, all 10 Gautrain stations, and area distances that agree with the stations
  file. It prints each problem and exits 1. Run it before committing data by hand.
- CI runs it on every push (`tests/test_data_files.py`), and both data workflows run it before committing, so bad data is
  never committed by the bot.
- When a data workflow fails, or a step allowed to fail does (listing refresh, area profile), `scripts/alert.sh` opens a
  GitHub issue titled "Data alert: <workflow>", or comments on the open one. Watch the repository's issues (or turn on
  GitHub notifications for it) to get these by email. Close the issue once fixed. The repository is public, so alerts
  name the failed step and link the run, never data rows or settings.
- Every listing scrape, saved or rejected, appends one balanced record to `data/scrape_runs.jsonl`: pages planned and
  how each ended, retries and time waited, tiles seen, rows parsed, duplicates, new and updated listings, gate results.
  A run whose numbers do not add up is not saved. The format loads straight into BigQuery
  (`schemas/scrape_runs.bq.json`).
- The scraper asks slowly (30-60 s between pages), backs off on 429/503, stops after two refusals in a row, obeys
  robots.txt. It reads suburb area pages listed in `config/p24_areas.csv` (robots.txt allows these; it disallows the
  advanced search), 10 a night, so the whole list is covered every 6 days (`scraper/fetch.py`, `run_scrape.py`).
- Optional settings are listed in `.env.example`. None are secrets.

### Nightly scrape on your own machine

Since 14 Dec 2026 Property24 refuses requests from GitHub's servers (HTTP 503), while the same request from other
networks gets 200. The nightly scrape therefore runs on a machine we control, and the GitHub workflow is manual-only.
`scripts/scheduled_scrape.py` runs the workflow's steps: pull, scrape, dashboard smoke test, data check, commit and
push. It also collects advertised rents for 5 areas a night (`scripts/collect_rents.py`, into
`data/rent_listings.csv`; skip with `--no-rents`). A rejected rent run never blocks the listings, but the exit code is
then 1. Each run's output goes to `logs/` (git-ignored), and the ledger records `runner: local`.

Try it once by hand from the repo folder. `conda run` uses the `homes` env without `conda activate`, so it works in
PowerShell and in Git Bash (where `conda activate` needs `conda init bash` first):

```powershell
conda run -n homes --no-capture-output python scripts/scheduled_scrape.py --no-push
```

A preflight step stops the run if the Python it was started with lacks the project's packages. Find the env's Python
path, which the scheduled task needs:

```powershell
conda run -n homes python -c "import sys; print(sys.executable)"
```

Register a daily task at 20:23 (it runs at the next start-up if the machine was off). Replace both paths:

```powershell
$py = "C:\path\to\envs\homes\python.exe"
$repo = "C:\Users\you\Second-Story-Home-Discovery-Tool"
$action = New-ScheduledTaskAction -Execute $py -Argument "scripts\scheduled_scrape.py" -WorkingDirectory $repo
$trigger = New-ScheduledTaskTrigger -Daily -At 20:23
$settings = New-ScheduledTaskSettingsSet -StartWhenAvailable -ExecutionTimeLimit (New-TimeSpan -Minutes 40)
Register-ScheduledTask -TaskName "Second Story nightly scrape" -Action $action -Trigger $trigger -Settings $settings
```

Pushing from the task uses the Git credentials already saved on the machine (Git Credential Manager). The machine
must be on and online, and if a push fails, the next run stops at `git pull` until it is resolved.

## Known limits

- **No Cape Town data yet.** Sourcing is the Phase 3 priority ([docs/DATA_SOURCING.md](docs/DATA_SOURCING.md)).
- **Live refresh is partial:** the source returns HTTP 503 after the first search page, so each run sees about 22 listings. The history accumulates them, and listings not seen for 7 days are hidden.
- **Local rent is advertised rent from one portal**, page 1 of each suburb's rental results only, and many suburbs have fewer than 3 rental adverts in a band. Where the sample is too small the app shows no local rent rather than a guess.
- **Availability is inferred** from search results, not checked on the listing page (those pages refuse automated requests).
- **Price movement is asking prices only:** each listing's first asking price is kept in `data/listing_history.csv` (`First_Price`, from 13 Dec 2026), so cuts and rises show per suburb as listings are re-seen. This is a negotiation signal, not a valuation or capital growth; those need deeds or Lightstone data.
- **No camera glide in the Streamlit map:** Streamlit applies a new view without deck.gl's transition (tested 13 Dec 2026), so the map jumps to a selected suburb. The demo glides.
- **Area profile is partial until Overpass answers:** commute distances come from Gautrain station locations (Overpass, else Nominatim); nearby-service counts need Overpass, which timed out from GitHub and from a home connection on 13 Dec 2026. Suburbs without counts are retried each run. Set `OVERPASS_URL` to try another instance.
- **Safety is not scored.** See docs/DATA_SOURCING.md for what a defensible rate needs.
- **Map coverage:** suburbs are placed at OpenStreetMap suburb centres, not addresses. Some (for example Wilro Park, Ruimsig) have no safe match yet and appear in Compare only.
- **Shortlist** lives in the browser session only; download it to keep it.
- **"Mentions backup power"** is a keyword match on listing text, not a verified feature.
- `data/market_summary.csv` is a Phase 1 artefact with a known-wrong figure (R519bn average price). Nothing reads it.

General information, not financial advice.
