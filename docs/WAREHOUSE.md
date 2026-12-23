# Homes warehouse (BigQuery + Dataform)

**Status (23 Dec 2026):** loaded after every nightly by `scripts/load_warehouse.py` on the PC (§3). `homes_core` and
`homes_marts` are **views**, so they show each load the moment it lands; nothing needs rebuilding. After every load the
loader runs the assertions and records every step, with what it checks, why it failed and when, in
`homes_assertions.warehouse_events` (§3.2). Exit gate §5: all four checks pass on the 22 Dec data (§5.1).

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
| `homes_core` (views) | `homes_runs` | scrape run | ledger |
| | `homes_listings` | sale listing: suburb key, valid price, availability | `logic/location.py`, `assumptions.py`, `availability.py` |
| | `homes_rents` | rent advert: is_home, in range, size band | `logic/rents.py` |
| | `homes_source_parity` | file: raw rows, distinct ids, core rows | |
| `homes_marts` (views) | `homes_suburb_rent` | suburb × band (+ all): n, median, p25, p75, usable | `rents.medians()` |
| | `homes_suburb_buy_vs_rent` | suburb: listings shown, median price, local rent | |
| | `homes_run_health` | run vs its 7-run baseline; days since last saved run | PHASE3 §4.2 |
| | `homes_warehouse_status` | the latest event per table load and per assertion | §3.2 |
| `homes_assertions` | `assert_homes_runs` | saved runs balanced | PHASE3 §4.1a |
| | `assert_homes_data` | timestamps parse, suburb key present, parity | |
| | `assert_homes_fresh` | a saved run in the last 2 days | PHASE3 §4.3 |
| | `warehouse_events` (table) | one table load or one assertion, per loader run | `schemas/warehouse_events.bq.json` |

**Why views.** The data is small (under 1 MB) and changes once a night, so a view costs nothing to recompute and is
never stale: there is no build step to forget or to fail between the load and the marts. Every assertion returns `id`
and `problem` (the reason in words), so a failure explains itself. If the data or the readers grow, a Dataform release
can switch the core tables back to `type: "table"` without changing any reader.

**One set of rules.** The SQL's thresholds and patterns live in `warehouse/includes/homes.js`, and
`tests/test_warehouse_rules.py` fails if they differ from `logic/*.py`. The test also checks that the SQL's suburb-key
pattern gives the same key as `parse_location()` for every real listing URL.

## 3. Load (the only writer to `homes_raw`)

`scripts/load_warehouse.py` is the only writer. `scripts/scheduled_scrape.py` runs it after the nightly commit when
`HOMES_GCP_PROJECT` is set in the PC's environment (never in this repository); unset, the load is skipped and logged.
It signs in as whoever `bq` is signed in as (`gcloud auth login` on the PC; an attached service account in a cloud
job), so no key file exists anywhere.

Once, before the first load (the loader refuses to create datasets or the events table):

```bash
bq --project_id="$HOMES_GCP_PROJECT" mk --dataset --location=africa-south1 --label=brand:homes --label=data_class:public homes_raw
```

```bash
bq --project_id="$HOMES_GCP_PROJECT" --location=africa-south1 mk --table --time_partitioning_field=event_at --clustering_fields=kind,object --label=brand:homes homes_assertions.warehouse_events schemas/warehouse_events.bq.json
```

By hand:

```bash
python scripts/load_warehouse.py --dry-run
```

```bash
python scripts/load_warehouse.py
```

Per table: **validate** the file against `schemas/*.bq.json` (header, type and mode of every value, unique ids) →
**guard** (the file may not have fewer rows than the loaded table: the history only grows) → **stage** with
`bq load --replace` into `homes_raw._stage_<table>` → **reconcile** rows, distinct ids and column sums against the file →
**swap** with one atomic `MERGE` that empties the table and inserts the staged rows (a copy job would drop
`scrape_runs`' partitioning), then remove the stage table. A table that fails any step is skipped and the loaded copy
stays as it was; the other tables still load. Transient BigQuery errors are retried 3 times with backoff; a sign-in
or permission error is not. Re-running is safe: each load is the whole file (idempotent, PHASE3 §2). No expiry on
`homes_*`: public adverts with no personal data, and the value is in the history.

### 3.2 Checks and events after every load

After the loads, the loader runs every assertion in `warehouse/definitions/assertions/` in one query (one per
assertion if that fails, so a broken view is named) and appends one row per table load and one per assertion to
`homes_assertions.warehouse_events`, all sharing one `load_id`:

| Column | Load row | Assertion row |
|---|---|---|
| `status` | `ok`, `failed`, `skipped` | `pass`, `fail`, `error` |
| `code` | the loader's problem code (`schema_drift`, `shrink`, `reconcile_mismatch`, ...) | `check_failed`, `check_error` |
| `description` | what the load guarantees | the assertion's description from its `.sqlx` |
| `reason` | the loader's message | each `problem` with its count, most frequent first |
| `details` | rows, distinct ids, sums | up to 5 failing ids per problem |
| `started_at`, `event_at` | UTC | UTC |

Exit codes: `0` loaded and every check passed; `1` a table failed to load; `3` every table loaded but a check failed or
could not run. The nightly log then ends `warehouse loaded, checks failed`. Start from the latest status:

```sql
SELECT event_at_sast, kind, object, status, code, reason FROM homes_marts.homes_warehouse_status ORDER BY kind, object
```

The events are written with a load job from a temporary file, so no SQL is built from values. A missing events table
or a failed write is reported (`events.events_missing`, `events.write_failed`) and never fails the load.

### 3.1 When the nightly does not land

`scripts/nightly_doctor.py` runs before each nightly (and by hand, without `--repair`, to diagnose only). It names the
cause and repairs only what is mechanical and safe:

| Finding | Cause | Repair |
|---|---|---|
| `push_pending` | an earlier push failed, so every later pull fails | push, if the commits are the nightly's own |
| `diverged_data` | as above, and a PR merged meanwhile, on other files | rebase the nightly commits, push |
| `dirty_data` | a run stopped after scraping, before the data check | stash (kept, recoverable) |
| `diverged_mixed`, `dirty_code`, `not_on_main` | your work, or both sides changed the data | none: stops and says what to run |
| `last_run_stopped`, `no_run_logs` | the newest log's stop reason, or the task never ran here | none: the evidence |
| `missed_nights`, `stale` | nights with no ledger record, or only refused runs | none: missed nights cannot be backfilled |

## 4. Build

The objects are created from the compiled Dataform SQL (`CREATE OR REPLACE VIEW`). They only change when a definition
changes, not on each load. A Dataform repository connected to this GitHub repository (root `warehouse/`, release from
`main`) is the Phase 3b way to apply definition changes. Until then, compile locally and apply the changed views:

```bash
cd warehouse && npx @dataform/cli@3.3.0 compile .
```

## 5. Exit gate

1. Parity: `homes_source_parity` distinct ids = core rows for all three files.
2. `assert_homes_runs` and `assert_homes_data` return 0 rows.
3. `homes_suburb_rent` equals `logic.rents.medians()` on the same file, same day (n, median, p25, p75 per suburb and band).
4. `assert_homes_fresh` fails while the nightly is down, and passes the day after it recovers.

### 5.1 First build result (22 Dec 2026)

| Check | Result |
|---|---|
| Raw load reconciled with the files (rows, distinct ids, price / first price / bedroom / rent / tile sums, pages, saved runs, max `last_seen`) | 13 of 13 match |
| 1. Parity: runs 22 = 22, listings 775 = 775, rents 219 = 219 | pass |
| 2. `assert_homes_runs`, `assert_homes_data` | 0 rows, pass |
| 3. `homes_suburb_rent` vs `logic.rents.medians()` | 74 of 74 rows; n, median, p25, p75 sums and order-weighted checksums identical, pass |
| 4. `assert_homes_fresh` | fails for both sources (last saved run 19 Dec), as designed |

Reload, 22 Dec 2026 (after the nightly's stuck 21 Dec commit was pushed): the 134 changed or new listings, 45 rents and
2 runs were staged, reconciled and merged; the full tables then equal the files (runs 24, listings 901, rents 264, all
sums and max `last_seen` equal). Parity, `assert_homes_runs` and `assert_homes_data` pass; `homes_suburb_rent` equals
`logic.rents.medians()` on all 93 rows; `assert_homes_fresh` passes (last saved run 21 Dec) and fails again if no run
saves by 23 Dec.

Found on the first real run: BigQuery rejects `ARRAY_AGG(... IGNORE NULLS)` as a window function, which `dataform compile`
does not catch. `homes_run_health` now wraps each value in a STRUCT and drops NULLs when unnested.

## 6. Not yet

- **Dataform release in GCP:** definition changes are still applied by hand from the compiled SQL (§4). Data changes
  need nothing: the views follow every load.
- **Alerting:** a failed check is recorded and shown in the nightly log, but nothing notifies a person yet (PHASE3 §4.3).

- **Events** (budget entered, listing shortlisted, portal link opened): need consent in the app first (PHASE3 §5.6).
- **Personal data:** none collected. If buyer events arrive, a buyer is a pseudonymous key, never an income or a name.
