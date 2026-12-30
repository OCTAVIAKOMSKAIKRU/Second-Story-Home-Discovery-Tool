# Phase 3 Data & Analytics Engineering Standards

**Status:** Draft v0.1, 2026-12-13. Proposed, not yet adopted.
**Applies to:** Second Story Home Discovery Tool first. Written so the same rules can serve the other Second Story products (Finance, etc.).
**Built on:** the Mamba standard: understand before changing, protect the data, make the smallest reliable change, verify the result, report the truth.

This document sets the engineering rules for Phase 3. It does not restate the Phase 3 product strategy, which is still to be confirmed.

Each standard has three parts:
- **Rule:** what must hold.
- **Why:** the incident or risk the rule prevents.
- **In this repo today:** the honest current state.

---

## 0. Where this comes from

Four incidents in this repo shaped these rules:

| Date | Incident | Standard it produced |
|---|---|---|
| 2026-01-18 | A local scrape and the nightly bot wrote the same CSV, and the merge conflict markers were committed. | §1.4 Single writer, §3 Validation gates |
| 2026-01-19 → 2026-12-12 | The nightly job failed for ~11 months without anyone noticing. | §4 Logging & alerting |
| Phase 1 | "Gross yield" was calculated from rent, which was itself estimated from price × a constant. The number looked like insight but carried none. | §6 Metric honesty |
| Phase 1 | A R519 billion "average price" was caused by concatenated price strings. | §2 Parsing, §3 Validation |

---

## 1. Ingestion & parsing

**1.1 Land raw, then parse.** Keep the raw value next to the parsed one, for example `price_raw` (the text) and `price` (the integer). A parser bug should then be fixable by re-parsing stored data, without re-scraping.
*Today:* only parsed values are stored. Phase 3 should add the raw fields.

**1.2 Parse at the boundary, fail loudly.** A value that cannot be parsed becomes `NULL` with a reason code. It never becomes a plausible-looking number. `POA` is not `0`.
*Today:* the scraper writes `0` for POA listings and for parse failures, so the two can't be told apart.

**1.3 Version the parser.** Every row records `parser_version` and `scraped_at` (UTC).
*Today:* `Scraped_At` per row (13 Dec 2026); `parser_version` per run in the ledger (`data/scrape_runs.jsonl`, 14 Dec 2026). Per row is still to come.

**1.4 Single writer per dataset.** Exactly one process writes each dataset: the scheduled job. Local runs write to a scratch path and are never committed over production data.
*Why:* the 2026-01-18 conflict.

**1.5 Test the parser with saved HTML.** Store a few sanitised listing tiles (standard, promo, development, POA) as test files, with expected outputs. Page layouts change; the tests tell you when they do.
*Today:* no tests exist.

**1.6 Source with permission.** Check a site's terms of service and robots.txt before scraping it, keep request rates polite, and prefer an official feed or API when one exists. A product built on data it isn't allowed to use is not an asset.
*Today:* robots.txt is read and obeyed automatically on every run, and pacing is 30-60 s between requests (`scraper/fetch.py`, 14 Dec 2026). The Property24 terms of service have still not been read by a person. This is an open risk.

## 2. Backfill

**2.1 Snapshots are append-only.** Each run adds a dated partition, for example `data/snapshots/YYYY-MM-DD.csv` or a table partitioned by `scraped_at`. "Latest" is a view over the history. Overwriting destroys the history that price trends and days-on-market depend on.
*Today:* each run overwrites the single CSV.

**2.2 Backfills are idempotent.** Re-running a date replaces that date's partition and nothing else.

**2.3 Dry run by default.** Backfill and migration scripts print what they would change. Only `--apply` writes, matching the pattern in the Finance repo's `migrate_phase2b.py`.

**2.4 Backfill only from real captures.** Web data cannot be recreated after the fact. The only backfill source for this repo is the git history of the CSV (bot snapshots 2026-01-12 → 2026-01-18), and those snapshots must pass §3 before they are loaded. Some don't: the 2026-01-18 bot side had 9.8 trillion-rand prices.

**2.5 Record coverage gaps.** Keep a coverage table: dates with data, dates missing, and why. 2026-01-19 → 2026-12-12 is a known gap.
*Today (30 Dec 2026):* `homes_marts.homes_run_nights` (one row per source and night, covered / failed / missed) and `assert_homes_nightly`; raw pages are captured nightly for replay (`scripts/replay_raw.py`, read-only), docs/WAREHOUSE.md §3.3.

## 3. Validation

**3.1 Two classes of check:**
- **Gates** block the save. The run exits non-zero and the previous data is kept.
- **Warnings** are logged and the run continues.

**3.2 Minimum gates for any dataset:** schema present, row count ≥ floor, no duplicate primary keys, values in range, share of unknowns ≤ ceiling.
*Today:* `run_scrape.py` enforces columns, ≥20 rows, ≤25% bad prices and ≤25% unknown suburbs, and de-duplicates by listing path.

**3.3 Reconcile to a source of truth.** Every mart states which source it should match, and a check proves the match. Examples: listing count against the portal's own result count; dashboard totals against the warehouse total. A query that claims "dashboard parity" must show the comparison.

**3.4 Atomic writes.** Write to a temporary file or table, then swap it in. Readers never see half-written data.
*Today:* done in `run_scrape.py`.

## 4. Logging, anomaly detection & alerting

**4.1 Structured run log.** Each run writes one record: `run_id`, start/end (UTC), source, `rows_raw`, `rows_saved`, each gate's result, `parser_version`, `outcome`. Keep these records as a run-history table.
*Today (14 Dec 2026):* built for the listing scrape. `data/scrape_runs.jsonl`, one JSON line per run, saved or rejected, with a BigQuery schema in `schemas/scrape_runs.bq.json` that a test keeps in step with the code. Not yet built for geocoding, outlines, area profile or drive times.

**4.1a Row ledger: every stage balances.** A run accounts for every page and row the way a ledger accounts for money:
`pages planned = ok + refused + error + disallowed + not attempted`, `tiles seen = parsed + parse failed`,
`parsed = unique + duplicate`, and on save `unique = new + updated`. An unbalanced ledger is a gate failure: the
snapshot is not saved. A run that saved data with an unbalanced ledger fails `check_data.py`.
*Why:* end-of-run checks ("is the snapshot OK?") cannot see rows lost between stages. Balances can.
*Today:* built for the listing scrape (`scraper/ledger.py`).

**4.2 Anomaly = deviation from your own baseline.** Fixed thresholds catch breakage. Baselines catch drift. Compare each run to the median of the last 7 runs:
- row count outside ±50% → warning
- median price moves more than 15% → warning
- unknown-suburb share doubles → warning

Tune the thresholds after 30 runs of history.

**4.3 A failure must reach a person.** A red CI run that nobody sees is not an alert. Name an owner, and send failures to a channel the owner reads (email or Slack). Two consecutive failures escalate.
*Why:* ~283 consecutive failures went unseen.

**4.4 Logs carry no personal data.** Log counts and IDs, never names, emails or phone numbers.

## 5. Governance & privacy

**5.1 Classify every field:**
- **Public:** price, suburb, bedrooms
- **Personal:** individual agent names, any user email or phone number
- **Sensitive:** financial records, ID numbers

Personal and sensitive fields fall under POPIA (Protection of Personal Information Act, South Africa). Collect only what the feature needs.

**5.2 No real personal data in repos, fixtures, screenshots or saved queries.** QA filters such as `WHERE email LIKE '%name%'` are typed at runtime and never committed. Test data is synthetic and labelled as synthetic.

**5.3 Secrets live in a secret manager or CI secrets, never in git.** If one is committed, rotating it is mandatory: removing the file does not remove it from history.
*Today:* the Finance repo's Phase 2 PR found a tracked `.env` and flagged that the database password must be rotated. That rotation is still owed.

**5.4 Least privilege.** Read-only credentials for analysis. Write credentials only for the scheduled job that owns the dataset.

**5.5 Retention.** Each dataset states how long it is kept and why. Personal data has the shortest retention that still serves its purpose.

**5.6 Consent before tracking.** Product analytics fire only after consent, enforced in one place, not per container or per page.

## 6. Metric honesty

**6.1 Label how every metric was derived:**
- **Observed:** taken from the source
- **Derived:** calculated from observed values
- **Assumed:** a benchmark or estimate

The UI must show which one a number is.

**6.2 A metric that cannot vary is not insight.** The current `Yield_Pct` is a constant per city (11.4% / 9% / 10.2%). Until it uses real rent data (for example, rental listings in the same suburb), it is labelled "benchmark assumption" and kept out of ranking or colour-coding.

**6.3 Keyword flags are claims and need precision checks.** `Power_Resilient` matches "solar"/"inverter"/"battery" anywhere in the listing text, so "no solar" counts as resilient. Hand-label a sample of 50 listings and record the measured precision before the feature is promoted.

**6.4 Show freshness.** Every view shows "data as of `scraped_at`" and the source's known lag.

## 7. Querying standard (SQL / BigQuery)

| # | Rule | Why |
|---|---|---|
| Q1 | Anchor the universe in one CTE and reuse it. | One definition of "in scope". |
| Q2 | Parameters (`DECLARE campaign_id, start_ts, end_ts`), never repeated literals. | One edit, no drift between copies. |
| Q3 | Half-open time ranges: `ts >= start AND ts < end_exclusive`. Never `BETWEEN … '23:59:59'`. | `BETWEEN` drops sub-second events in the last second. |
| Q4 | State the timezone. Convert at the edges (`TIMESTAMP(…, 'Africa/Johannesburg')`). | Stored UTC vs campaign-local days shifts the window boundary by 2 hours. |
| Q5 | Put a partition or date filter directly on every large table, not only through a join. | BigQuery scans the whole table otherwise. Dry-run and check bytes before running. |
| Q6 | Parse JSON with typed functions (`JSON_VALUE` on a known path). Use regex on `TO_JSON_STRING` only as a fallback, and comment it. | Regex returns the first match, silently. |
| Q7 | Window functions get a deterministic tie-breaker (`ORDER BY ts, stage_rank, event_id`). | Same-second events otherwise reorder between runs. |
| Q8 | Unknown is `NULL`, not `0`. Time-in-stage for the last event is unknown, not zero. | Zeros pull averages down silently. |
| Q9 | Aggregates that pick a value (`MAX(email)`) must be justified, or replaced with an explicit rule (first or last by time). | `MAX` picks alphabetically. |
| Q10 | Inner joins that can drop rows get a count check (rows before vs after). | Silent loss is the most common query bug. |
| Q11 | Keep the event taxonomy in a mapping table, not in `CASE` literals tied to one campaign's step numbers. | Reuse across campaigns. |
| Q12 | Shareable outputs exclude or hash personal fields. | §5.2 |

## 8. Delivery standard (Mamba)

Every change reports, in this order:
1. what changed
2. which files
3. why
4. which checks ran
5. the actual results
6. what is still untested or incomplete
7. the next step

Status words carry meaning and are never inflated: **Implemented**, **Tested**, **Verified end to end**, **Deployed**, **Incomplete**.

## 9. Caching: every expensive or rate-limited result is computed once, keyed, and traceable

Caching here is a data-engineering decision, not a speed trick. Every cache is a dataset: it has a key, a rule for when
it goes stale, and provenance columns that say where each row came from. A cache that cannot answer "what produced this
row, and when?" is a silent data-quality risk.

**9.1 Rules**
- **Key on what changes the answer.** Input identity (suburb key, extract month), rule version (`rule` column), and engine version (OSRM image digest). Bumping a rule version re-computes only the rows it affects.
- **Stale by policy, not by accident.** Each cache states its refresh window in code (a named constant), and the window matches how fast the source changes.
- **Failures are cached as failures.** `error` and `not_found` are different states with different retry rules. An error is retried next run; a confirmed absence waits for its window.
- **Verify on restore.** A restored artefact is checked (checksum, `check_data.py`) before use, and a bad restore is discarded, never repaired in place.
- **Writes are atomic and resumable.** tmp file + `os.replace`; save after each unit of work, so a timeout keeps what was done.
- **Provenance travels with the row:** `rule`, `status`, `*_at` timestamps (UTC, ISO 8601), `source` / `osm_extract` / `profile`.
- **A cache is never the only copy of a human decision.** Checked overrides live in their own file and win over any cache.

**9.2 Inventory (13 Dec 2026, as built)**

| Cache | Where | Key | Refresh | Provenance | Saves |
|---|---|---|---|---|---|
| Suburb geocodes | `data/suburb_geocodes.csv` (git) | `suburb_key` + `rule` (`place-v4`) | once per suburb; `error`/`not_found` retried each run; a new rule re-geocodes | `match`, `precision`, `rule`, `status`, `geocoded_at` | Nominatim's 1 request/s limit |
| Checked points | `data/suburb_overrides.csv` (git) | `suburb_key` | by hand | `source`, `checked_by`, `checked_on` | not a cache: the human source of truth |
| Suburb outlines | `data/suburb_shapes.geojson` (git) | `suburb_key` + `rule` (`shape-v2`) | errors next run; "no outline" after 30 days (`RETRY_NONE_DAYS`) | `rule`, `status`, `note`, `fetched_at` | Nominatim polygon calls |
| Area profile | `data/area_profile.csv` (git) | `suburb_key` + `rule` (`area-v1`) | 90 days (`MAX_AGE_DAYS`); suburbs without counts retried each run within a time budget | `rule`, `computed_at` | Overpass, which often times out |
| Drive times | `data/drive_times.csv` (git) | whole table per run | monthly workflow | `computed_at`, `osm_extract`, `profile`, `note` | running a routing server when the app is used |
| OSM extract | GitHub Actions cache | `osm-south-africa-YYYY-MM` | per calendar month; GitHub evicts after 7 days unused; per branch (a branch can read main's) | `sa.osm.pbf.md5`, `sa.osm.pbf.source` | ~7.5-min download from Geofabrik |
| App data | Streamlit `st.cache_data` (memory) | modification times of the 7 data files | when any file changes | the files themselves | re-reading CSVs on every click |

Deliberately **not** cached: the OSRM road graph (builds in ~1 min; caching it adds a key on extract + image + bbox +
profile for little gain) and listing scrapes (each run is a new observation; `listing_history.csv` is the history,
not a cache).

**9.3 Known weaknesses**
- The git CSVs are both cache and published dataset. Every refresh is a commit, so history grows and two writers can conflict (§0, the January incident). The shared `data-writes-*` concurrency group is the guard today.
- The Actions cache md5 proves a restore is whole, not that the publisher's file was genuine: the publisher's `.md5` is checked only on the original download, from the same server as the file.
- No cache records hit/miss counts. Run logs show them, but nothing aggregates them (§4.1).

**9.4 Phase 3 cloud mapping (proposed, not decided; see §10)**

| Today | Phase 3 target | Why |
|---|---|---|
| Large binaries in the Actions cache | Cloud Storage bucket, object path keyed like the cache (`osm/south-africa/2026-12/…`), lifecycle rule deletes after N months, object versioning on | Survives the 7-day eviction, readable from any job or branch, auditable |
| Reference CSVs in git (geocodes, outlines, area, drive times) | BigQuery tables, one per dataset, with the same key + `rule` + `*_at` columns; `MERGE` on the key; partition by `computed_at` month | Dedup by key instead of by file rewrite; history kept without git growth; queryable (§7) |
| `rule` / `status` / retry constants in scripts | Same constants, plus a run-history table (§4.1) that records hits, misses, errors per run | Cache health becomes a metric with a baseline (§4.2) |
| `data/scrape_runs.jsonl` (run ledger) | BigQuery table `scrape_runs` loaded as newline-delimited JSON with `schemas/scrape_runs.bq.json`, partitioned by `started_at` day | Run history becomes queryable: success rate, pages refused, rows per run, the §4.2 baselines |
| `SCRAPE_*` environment variables | The same variables on a Cloud Run job, set per environment (dev, prod); no code change | Configuration lives with the deployment, not the code (§5.3, §5.4) |
| Streamlit memory cache | Unchanged for the app; plus a materialised suburb view in BigQuery that the app reads once per data refresh | Cheap reads; no per-click warehouse cost |
| Scheduled GitHub Actions | Cloud Scheduler + Cloud Run jobs (or keep Actions, writing to GCS/BigQuery with a least-privilege service account, §5.4) | One writer per dataset, credentials outside git |

Cost guard: BigQuery reads must hit partitioned, filtered tables (§7 Q5), and Storage lifecycle rules cap how many old
extracts are kept. Each needs a budget alert before it goes live.

## 10. Open decisions (owner: Thabang)

- Phase 3 product strategy and target user. The engineering rules above hold whichever is chosen.
- Whether Property24's terms permit the current scraping. If not, which licensed or official sources replace it.
- Storage target for snapshots and caches: git CSV (current), Cloud Storage, or BigQuery (§9.4 proposes a split).
- Alert channel and owner for failed runs.
