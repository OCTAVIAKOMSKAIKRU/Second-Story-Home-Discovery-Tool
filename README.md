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
  listings.py           load snapshot + geocodes, rank, summarise by suburb
  validation.py         snapshot gates shared by the scrape and the app
ui/                     Same structure as Second Story Finance
  theme.py              page styling from the shared tokens
  components.py         interactive components (Streamlit components v2, no build step)
  map3d.py              3D suburb map (pydeck/deck.gl, ships with Streamlit, no API key)
  web/                  tokens.css + motion.js (copied from Finance), homes.js/.css, vendor/gsap.min.js
scraper/scraper.py      listing parser
run_scrape.py           scheduled scrape: validate, then replace the snapshot atomically or keep the old one
scripts/                geocode_suburbs.py (OSM Nominatim, cached), capture_tiles.py (live-page diagnostic)
data/                   property24_listings.csv (snapshot), suburb_geocodes.csv (cache)
tests/                  27 tests: maths, parsers, validation, data loading, app boot + budget flow
docs/                   PHASE3_DATA_STANDARDS.md, DATA_SOURCING.md
.github/workflows/      tests.yml (every push), scrape.yml (nightly), maintenance.yml (geocode + diagnostic)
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

The app reads the committed snapshot, so it doesn't scrape on start. The 3D basemap tiles load from Carto's public CDN in the user's browser.

## Known limits

- **No Cape Town data yet.** Sourcing is the Phase 3 priority ([docs/DATA_SOURCING.md](docs/DATA_SOURCING.md)).
- **Live refresh is blocked:** the source returns HTTP 503 after the first page. The nightly job keeps the last good snapshot rather than saving a bad one.
- **Map coverage:** 31 of 48 suburbs are on the map, placed at suburb centres, not addresses. The other 17 had no safe OpenStreetMap match and appear in Compare only.
- **Shortlist** lives in the browser session only; download it to keep it.
- **"Mentions backup power"** is a keyword match on listing text, not a verified feature.
- `data/market_summary.csv` is a Phase 1 artefact with a known-wrong figure (R519bn average price). Nothing reads it.

General information, not financial advice.
