# Homes warehouse (BigQuery + Dataform)

**Status:** built and compiled, **not loaded**. No BigQuery dataset for Homes exists yet. Proposed until the exit gate
in §5 passes.

Built only on this repository's own files. It follows the same engineering pattern as the group's other products
(raw → core → marts → assertions, parity, reconciliation, freshness) but reads and writes **only** `homes_*` datasets.

## 1. Outcome it serves

A first-time buyer sees which homes they can afford, where, and whether buying beats renting in that suburb, from data
that is fresh and checked. The warehouse adds what the files alone can't: history kept indefinitely, a dashboard, and an
alert when the nightly collection stops (as it did after 19 Dec 2026, unnoticed for three days).

## 2. Layers

| Dataset | Object | One row per | Rule source |
|---|---|---|---|
| `homes_raw` | `scrape_runs`, `listing_history`, `rent_listings` | file row, as loaded | `schemas/*.bq.json` |
| `homes_core` | `homes_runs` | scrape run | ledger |
| | `homes_listings` | sale listing: suburb key, valid price, availability | `logic/location.py`, `assumptions.py`, `availability.py` |
| | `homes_rents` | rent advert: is_home, in range, size band | `logic/rents.py` |
| | `homes_source_parity` (view) | file: raw rows, distinct ids, core rows | |
| `homes_marts` | `homes_suburb_rent` | suburb × band (+ all): n, median, p25, p75, usable | `rents.medians()` |
| | `homes_suburb_buy_vs_rent` | suburb: listings shown, median price, local rent | |
| | `homes_run_health` | run vs its 7-run baseline; days since last saved run | PHASE3 §4.2 |
| `homes_assertions` | `assert_homes_runs` | saved runs balanced | PHASE3 §4.1a |
| | `assert_homes_data` | timestamps parse, suburb key present, parity | |
| | `assert_homes_fresh` | a saved run in the last 2 days | PHASE3 §4.3 |

**One set of rules.** The SQL's thresholds and patterns live in `warehouse/includes/homes.js`, and
`tests/test_warehouse_rules.py` fails if they differ from `logic/*.py`. The test also checks that the SQL's suburb-key
pattern gives the same key as `parse_location()` for every real listing URL.

## 3. Load (the only writer to `homes_raw`)

Run after `scripts/check_data.py` passes. Signed in with your own Google account (`gcloud auth login`), so no key file
exists anywhere. `PROJECT` is your GCP project id; it isn't written in this public repository.

```bash
bq --project_id="$PROJECT" mk --dataset --location=africa-south1 --label=brand:homes --label=data_class:public homes_raw
```

```bash
bq --project_id="$PROJECT" load --replace --source_format=NEWLINE_DELIMITED_JSON homes_raw.scrape_runs data/scrape_runs.jsonl schemas/scrape_runs.bq.json
```

```bash
bq --project_id="$PROJECT" load --replace --source_format=CSV --skip_leading_rows=1 homes_raw.listing_history data/listing_history.csv schemas/listing_history.bq.json
```

```bash
bq --project_id="$PROJECT" load --replace --source_format=CSV --skip_leading_rows=1 homes_raw.rent_listings data/rent_listings.csv schemas/rent_listings.bq.json
```

`--replace` is safe here: the files are the complete, append-only history, so each load is the whole truth
(idempotent, PHASE3 §2). No expiry on `homes_*`: public adverts with no personal data, and the value is in the history.

## 4. Build

Dataform repository connected to this GitHub repository with `warehouse/` as its root directory, release from `main`,
tag `homes`, daily after the nightly load. Until then, compile locally:

```bash
cd warehouse && npx @dataform/cli@3.3.0 compile .
```

## 5. Exit gate

1. Parity: `homes_source_parity` distinct ids = core rows for all three files.
2. `assert_homes_runs` and `assert_homes_data` return 0 rows.
3. `homes_suburb_rent` equals `logic.rents.medians()` on the same file, same day (n, median, p25, p75 per suburb and band).
4. `assert_homes_fresh` fails while the nightly is down, and passes the day after it recovers.

## 6. Not yet

- **Events** (budget entered, listing shortlisted, portal link opened): need consent in the app first (PHASE3 §5.6).
- **Personal data:** none collected. If buyer events arrive, a buyer is a pseudonymous key, never an income or a name.
