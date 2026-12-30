# Data Sourcing: from scraped listings to data we can defend

**Status:** Draft v0.1, 2026-12-13. A proposal for Phase 3, not yet adopted.

**Why this exists:** this product was started by two people who struggled to buy an affordable home in Cape Town while underpaid. It is for first-time buyers looking in from outside the property economy. For them, a wrong number is worse than no number. Every figure must trace back to a source we could name to the buyer, a bank or a regulator.

---

## 1. Where we are (verified 2026-12-13)

| Fact | Evidence |
|---|---|
| All 108 listings are in **Gauteng** (Randburg, Roodepoort, Centurion, Krugersdorp, Bedfordview). **None are in Cape Town.** | `data/property24_listings.csv`: town parsed from listing URLs |
| The listings come from one portal, scraped from its search pages. | `scraper/scraper.py` |
| The portal returned HTTP 200 for page 1 and **HTTP 503 for page 2**, i.e. it is throttling or blocking automated requests. | Diagnostic workflow run, 2026-12-13 |
| The portal removed the `.p24_location` element, so every scraped suburb read "Unknown" until the URL-path fix. | Same run |
| Until today the scraper sent a random browser User-Agent to look like a person. | `scraper/scraper.py` before commit on 2026-12-13 |
| We have not checked whether the portal's terms allow scraping. | Open decision |

The mission is Cape Town. The data is Gauteng, and the source is pushing back. Phase 3 has to fix sourcing before it adds features.

### Update, later on 2026-12-13: is a listing still for sale?

| Finding | Evidence | What we did |
|---|---|---|
| The snapshot the app showed was **last updated 18 Jan 2026**, so most links led to "no longer available". | Git history of the CSV (commit 55c4930); user report | Every listing now carries `last_seen`; anything not seen for 7 days is hidden unless the buyer asks for it (`logic/availability.py`). |
| Search results list active listings and badge price cuts (`p24_reducedBanner`). | Probe of the live page | The scraper records `Price_Reduced` and matches sold / under-offer wording generically (`Listing_Status`). |
| **Individual listing pages answer automated requests with HTTP 503**, old and new alike, even at one request per 4 s. | Same probe, 7 listing pages | We do not check listings one by one, and we do not disguise requests to do so. Availability comes from appearing in search results. |
| The price parser joined "1" from "1 Bedroom" onto R 699 000, reading 6 990 001. The R50k-R50m range check let it through. | Live run log | The parser takes the first rand amount; validation now fails when more than 10% of prices fall outside the search's own price filter. |

`data/listing_history.csv` keeps every listing ever seen with `first_seen`, `last_seen` and `times_seen`. Rows are never deleted: a listing that leaves the results ages out of view on its own.

### Local rent (added 16 Dec 2026)

Property24's rental area pages (`/to-rent/<suburb>/<town>/gauteng/<id>`) are allowed by robots.txt, which disallows
only `/to-rent/advanced-search` (checked 16 Dec 2026). `scripts/collect_rents.py` reads page 1 of each suburb's rental
results with the same polite fetcher and records per advert: path, suburb, title, bedrooms, rent and when it was seen.
No agent or agency names. Development tiles (a price range) are skipped. The app shows the median of adverts seen in
the last 90 days, by bedroom band, only where at least 3 adverts exist. These are asking rents, not leases.

### Area profile: commute, services, and why safety is not scored yet

| Signal | Source | Status |
|---|---|---|
| Distance to the nearest Gautrain station and to job-hub stations (Sandton, Rosebank, Park, Midrand, Centurion, Pretoria, Hatfield) | OpenStreetMap via Overpass (ODbL); Nominatim fallback for the ten station locations | Pipeline built (`scripts/area_profile.py`). On 13 Dec 2026 every public Overpass instance failed both from GitHub Actions and from a home connection (read timeouts, 502s, non-JSON pages). Stations come from the saved `data/gautrain_stations.csv` while it holds all ten (`--refresh-stations` queries again), else Overpass, else Nominatim. A lookup that finds only part of the network is rejected: on 13 Dec 2026 Nominatim found only Pretoria and every suburb was measured to it. The profile is saved after each suburb, so an interrupted run resumes. Straight-line km, not travel time. |
| Clinics, schools, parks, shops, restaurants, bus and train stops within 2 km | OpenStreetMap via Overpass | Needs Overpass. When it fails, the suburb is saved with distances only and its counts are left empty (never zero), then retried on the next run. After 3 failed suburbs in a row the run stops asking. `OVERPASS_URL` points the script at another instance. Townships and new estates are under-mapped, so the app labels low counts as possibly missing data. |
| Safety rate | SAPS station crime statistics ([saps.gov.za/services/crimestats.php](https://www.saps.gov.za/services/crimestats.php); history at [DataFirst](https://www.datafirst.uct.ac.za/node/648952)) joined to police precinct boundaries ([open.africa](https://open.africa/dataset/police-station-boundaries), dated 2015-2018; check SAPS for current) and population | **Not scored.** A count per station is not a rate, and the nearest station is not always the precinct that covers a suburb. We show nothing until all three are joined and checked. |

## 2. Sources that carry their own authority

Use each source for what it is accredited to say. Confirm access terms and licence for every one before ingesting it.

| Need | Source | What it gives | Access |
|---|---|---|---|
| Interest rate | South African Reserve Bank (MPC statements) | Repo rate; prime = repo + 3.5. The SARB has consulted on retiring prime. | Public |
| Transfer duty | SARS transfer duty table | Duty by price bracket | Public |
| First-time buyer subsidy | First Home Finance (formerly FLISP), NHFC | Eligibility: household income R3,501–R22,000/month, plus other conditions | Public. Subsidy amounts conflict between secondary sources: use the NHFC's own table. |
| What homes actually sold for | Deeds Office registrations; commercial resellers of deeds data | Registered price and date per erf: the true market, not asking prices | Paid / licensed |
| Municipal value | City of Cape Town general valuation roll | Municipal valuation per property, which also drives rates | Public lookup. Bulk use needs the City's terms. |
| City data | City of Cape Town Open Data Portal | Suburb boundaries, services and other civic datasets | Open licence, per dataset |
| Safety | SAPS crime statistics | Quarterly crime by police station, not by suburb: map with care | Public |
| Prices and inflation | Stats SA (CPI; check what residential price series it currently publishes) | Context for affordability over time | Public |
| Live listings | Portals via a **data partnership or licensed feed**, not scraping | What is for sale now | Commercial agreement |

**The strongest pairing for first-time buyers:** asking prices from listings, checked against registered sale prices from the deeds data for the same suburb. That tells a buyer whether an asking price is fair. Asking prices alone can't.

## 3. Scraping: the defender's view, and why we stop there

### How sites detect and block scrapers

Understanding this explains our 503:
- **Rate:** many requests from one address in a short window.
- **Identity signals:** request headers, TLS and browser fingerprints, cookies and JavaScript challenges, and the reputation of the IP address (datacenter ranges such as CI runners are often flagged).
- **Behaviour:** no scrolling, perfectly regular timing, deep pagination.
- **Response:** throttle (429/503), challenge, or serve different markup.

### What we will not build

Rotating proxies, residential IP pools, randomised or spoofed fingerprints, CAPTCHA solving, or anything else designed to get past a site's refusal. Three reasons:
- It breaks the access rules the site has set.
- It can expose Second Story to legal risk under the site's terms and South African law.
- It contradicts the product's promise. A buyer can't trust a number we weren't allowed to collect.

The random User-Agent was a first step down that road, and it has been removed.

### What we build instead

Each point is either already in the repo or a short step from it.
1. **Ask first.** Contact the portal about a data partnership or licensed feed, and check robots.txt and the terms before any automated request.
2. **Identify honestly, ask slowly** (done 14 Dec 2026, `scraper/fetch.py`). A fixed User-Agent that names the project.
   30-60 s between requests (was about 1 s, which Property24 refused after page 1). On 429/503: wait for
   `Retry-After`, else 60 s then 120 s, at most 2 retries; a longer wait than 5 minutes gives the page up. Two failed
   pages in a row stop the run (we stop asking when told no). robots.txt is read first and obeyed (RFC 9309: an
   unreachable robots.txt counts as "disallow all"). Every run writes a balanced ledger record to `data/scrape_runs.jsonl`.
   **Ask only where allowed** (14 Dec 2026). The first live run read robots.txt and found
   `Disallow: /for-sale/advanced-search`: the search we had always used. The source is now the suburb area pages
   (`/for-sale/<suburb>/<town>/gauteng/<id>?sp=pf...pt...`), which robots.txt allows, listed in
   `config/p24_areas.csv`. The list was seeded from the 59 suburbs already in `data/listing_history.csv`; edit it to
   add or drop areas. 10 areas a night cover the list every 6 days, inside the 7-day "seen recently" window.
   Known limits: only page 1 of each area is read (an area with more in-band listings than one page holds is
   under-counted, visible as a full page in the ledger's `tiles`), and a suburb not in the list is never discovered.
3. **Expect change.** Markup will change without notice. Defend against it with:
   - parsing from stable signals: URL paths over CSS classes (done)
   - parser tests built from synthetic test pages (done)
   - validation gates that refuse a bad snapshot (done)
   - a manual diagnostic workflow that reports page structure without committing page HTML (done)
4. **Alert a person.** A failed run opens a GitHub issue (`scripts/alert.sh`, done 13 Dec 2026).
5. **Prefer records to scrapes.** Deeds, valuation rolls and official tables (section 2) don't change their markup overnight, and they carry authority.

## 4. Security and privacy when collecting

- Collect only what the feature needs. Agent names are personal information under POPIA. They are no longer collected or stored (removed 16 Dec 2026); buyers contact agents on the listing page. Earlier versions of the CSVs remain in git history.
- No page HTML in git (diagnostic HTML is a 3-day CI artifact only). The nightly keeps a redacted copy of each page it fetched for 30 days on the machine that ran it (`raw/`, git-ignored, never uploaded): agent, agency and contact elements and scripts are removed before anything is written (`scraper/raw_store.py`), so it holds what the listings already hold. It exists so a parser fix can be replayed without asking the site again. No secrets in code: use CI secrets or a secret manager.
- Geocoding: one request per second, an identifying User-Agent and a permanent cache, per the OpenStreetMap Nominatim policy. A match must carry the suburb's own name (spaces and case ignored, so "Wilro Park" finds OSM's "Wilropark"), be a settlement-type place (or, for an "... Estate", the named residential area), and lie in the expected town, its metro, or within 15 km of suburbs already placed for that town (portal towns cross council lines). "X North/West/Central" that OSM lacks falls back to X and is recorded with `precision` = `parent area`. Lookup errors are recorded as `error`, not `not_found`, and both are retried every run. Anything else stays off the map rather than appearing in the wrong place.
- Suburb outlines (`scripts/suburb_shapes.py` -> `data/suburb_shapes.geojson`): each suburb placed by name is looked up
  once more on Nominatim with its boundary (simplified to about 20 m). An outline is kept only if its OSM name matches,
  it is a polygon under 15 km across, and it contains the suburb's point (or its centre is within 1.5 km). Parent-area and
  checked-point suburbs get none. A suburb with no outline in OSM is asked again after 30 days and keeps its column.
  Outlines are for display, not surveying. Licence: OpenStreetMap contributors, ODbL.
- Drive times (`scripts/drive_times.py` -> `data/drive_times.csv`, workflow `drive_times.yml`): the runner downloads the
  Geofabrik South Africa extract (checksum verified), cuts out Gauteng with osmium, builds an OSRM car graph (image pinned
  by digest) and asks one table request: every placed suburb to every hub's Gautrain station. Minutes are free-flow, no
  traffic, and the app says so. A suburb point more than 1.5 km from a road, or a road distance shorter than the straight
  line, gets no time. Nothing calls a public routing server. Road data: OpenStreetMap contributors, ODbL.
  The verified extract is kept in the GitHub Actions cache for the calendar month (key `osm-south-africa-YYYY-MM`), so
  re-runs skip the ~7.5-minute download; the monthly run always starts a new key. See PHASE3_DATA_STANDARDS.md §9.
- Suburbs OpenStreetMap does not have: `data/suburb_overrides.csv` lists them. To place one, open the suburb on a map, take a point near its middle, and fill `lat` (negative, about -26), `lon` (about 28), `source` (e.g. "Google Maps, suburb label"), `checked_by` and `checked_on`. The next maintenance run uses it instead of Nominatim (`precision` = `checked`). A row without a source or checker, or with a point outside Gauteng, is ignored and the log says why. Delete the row's values to go back to Nominatim. The app and demo label `parent area` suburbs as approximate; checked points are not labelled.
- No usage telemetry from the app (`gatherUsageStats = false`).

## 5. Phase 3 sourcing decisions (owner: Thabang and Kamo)

1. Cape Town first? If so, which sources for listings and for sale prices (section 2)?
2. Approach the portal for a feed, or stop live listings until there is one?
3. Budget for licensed deeds data: which provider, at what cost and on what licence terms?
4. Alert channel and owner for failed data runs.
