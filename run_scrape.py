"""Scheduled scrape entry point (used by .github/workflows/scrape.yml and maintenance.yml).

This script always scrapes, validates the result, and replaces the CSV only when the new snapshot passes
every gate. A failed gate exits non-zero so the workflow goes red instead of silently committing bad data.

Source: Property24 area pages (/for-sale/<suburb>/<town>/gauteng/<id>) listed in config/p24_areas.csv, each
with the R300k-R700k price filter. robots.txt allows these; it disallows the advanced search used before
(checked 2026-12-14: "Disallow: /for-sale/advanced-search"). We ask only where the site says we may.

Fetching is polite and configurable through SCRAPE_* environment variables (scraper/fetch.py). Each run asks
for the next SCRAPE_PAGES areas in the list after the last area the previous saved run fetched, so the whole list
is covered every ceil(areas / SCRAPE_PAGES) runs and a missed night delays the rotation instead of skipping its areas
(resume_after). With no saved run in the ledger the rotation falls back to the date. Every run appends a balanced
ledger record to data/scrape_runs.jsonl (scraper/ledger.py), whether it saved data or not.
  SCRAPE_PAGES       area pages to ask for per run (default 10: 59 areas are covered every 6 runs, inside
                     the 7-day "seen recently" window)
  SCRAPE_START_PAGE  start at this area (1-based row of config/p24_areas.csv) instead of the rotation
  SCRAPE_RAW_DIR     save each fetched page there, redacted, for replay (scraper/raw_store.py); unset: not saved
"""
import logging
import os
import sys
import csv
from datetime import datetime, timezone

import pandas as pd

from logic.availability import history_from_legacy, listing_key, upsert_history
from logic.validation import validate
from scraper import ledger as L
from scraper.fetch import FetchConfig, PoliteFetcher
from scraper.scraper import Property24Scraper, crosscheck_problems

DATA_FILE = "data/property24_listings.csv"
HISTORY_FILE = "data/listing_history.csv"   # every listing ever seen, with first_seen / last_seen
PRICE_BAND = (300_000, 700_000)   # the search filter; validation checks every price falls inside it
SITE = "https://www.property24.com"
AREAS_FILE = "config/p24_areas.csv"   # area pages robots.txt allows; edit to add or drop areas
PRICE_FILTER = f"sp=pf%3d{PRICE_BAND[0]}%26pt%3d{PRICE_BAND[1]}"
DEFAULT_PAGES_PER_RUN = 10
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("scrape")


def _write(df, path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    df.to_csv(tmp, index=False)
    os.replace(tmp, path)  # atomic: readers never see a half-written file


def load_history():
    if os.path.exists(HISTORY_FILE):
        return pd.read_csv(HISTORY_FILE)
    if os.path.exists(DATA_FILE):
        return history_from_legacy(pd.read_csv(DATA_FILE))   # seed from the legacy snapshot the first time
    return None


def update_history(snapshot, seen_at, history=None):
    """Upsert the snapshot into the history. Returns (new, updated) counts for the run ledger."""
    history = load_history() if history is None else history
    known = set(history["listing_id"]) if history is not None and len(history) else set()
    keys = snapshot["URL"].map(listing_key)
    new, updated = int((~keys.isin(known)).sum()), int(keys.isin(known).sum())
    merged = upsert_history(history, snapshot, seen_at)
    _write(merged, HISTORY_FILE)
    log.info("history: %d listings, %d seen in this snapshot (%d new, %d updated)", len(merged), len(snapshot), new, updated)
    return new, updated


def load_areas(path=AREAS_FILE):
    """Area page URLs, in file order, each with the price filter. Fails loudly on a malformed list."""
    with open(path, newline="") as f:
        paths = [row["area_path"].strip() for row in csv.DictReader(f)]
    bad = [p for p in paths if not p.startswith("/for-sale/") or "?" in p or "advanced-search" in p]
    if not paths or bad or len(set(paths)) != len(paths):
        raise ValueError(f"{path}: needs unique /for-sale/... area paths without a query; bad: {bad[:3]}")
    return [f"{SITE}{p}?{PRICE_FILTER}" for p in paths]


def plan_pages(n_areas, env=None, today=None, resume_after=None):
    """Which areas (1-based) to ask for: the next block of SCRAPE_PAGES in the list.

    resume_after (1-based, from resume_after()): start at the area after it, so runs tile the list in order even
    when a night is missed or two runs fall on one day. Without it, day d starts at area (d * k) mod n, so
    consecutive nights tile the list and every area is asked for once every ceil(n / k) days."""
    env = os.environ if env is None else env
    k = int(env.get("SCRAPE_PAGES") or DEFAULT_PAGES_PER_RUN)
    start = int(env["SCRAPE_START_PAGE"]) if env.get("SCRAPE_START_PAGE") else None
    if k < 1 or n_areas < 1 or (start is not None and not 1 <= start <= n_areas):
        raise ValueError(f"SCRAPE_PAGES must be >= 1 and SCRAPE_START_PAGE within 1..{n_areas}")
    today = today or datetime.now(timezone.utc).date()
    if start:
        first = start - 1
    elif resume_after:
        first = resume_after % n_areas
    else:
        first = (today.toordinal() * k) % n_areas
    return [(first + i) % n_areas + 1 for i in range(min(k, n_areas))]


def _path(url):
    return (url or "").split("?")[0].rstrip("/")


def resume_after(records, source, urls):
    """1-based position in urls of the last area that the latest saved run of this source fetched (HTTP 200), or
    None when there is no such run or its area is no longer in the list. Areas a saved run was refused are asked
    for again next time. Matched by address, not page number, so reordering the area list cannot shift it."""
    where = {_path(u): i + 1 for i, u in enumerate(urls)}
    for r in reversed(records or []):
        if r.get("source") != source or r.get("outcome") != "saved":
            continue
        fetched = [where.get(_path(p.get("url"))) for p in r.get("pages", []) if p.get("outcome") == "ok"]
        fetched = [i for i in fetched if i]
        return fetched[-1] if fetched else None
    return None


def raw_dir(env=None):
    env = os.environ if env is None else env
    return env.get("SCRAPE_RAW_DIR") or None


def runner(env=None):
    """Where this run executes, for the ledger. GitHub's servers are refused by Property24 (checked 16 Dec 2026)."""
    env = os.environ if env is None else env
    return env.get("SCRAPE_RUNNER") or ("github" if env.get("GITHUB_ACTIONS") == "true" else "local")


def main(fetcher=None, env=None, ledger_path=None, areas_path=None):
    ledger_path = ledger_path or L.LEDGER_FILE
    fetcher = fetcher or PoliteFetcher(FetchConfig.from_env(env))
    env = os.environ if env is None else env
    areas = load_areas(areas_path or AREAS_FILE)
    after = resume_after(L.read(ledger_path), "property24", areas)
    pages = plan_pages(len(areas), env, resume_after=after)
    run = L.RunLedger.start("property24", f"{SITE} area pages ({AREAS_FILE}, {len(areas)} areas, {PRICE_FILTER})",
                            fetcher.config.as_dict())
    run.runner = runner(env)
    log.info("run %s: areas %s (%s), %.0f-%.0f s apart", run.run_id, pages,
             f"after area {after}, the last one the previous saved run fetched" if after and not env.get("SCRAPE_START_PAGE")
             else "start page set" if env.get("SCRAPE_START_PAGE") else "by date: no saved run to follow",
             fetcher.config.delay_min_s, fetcher.config.delay_max_s)
    outcome = "error"
    try:
        df = Property24Scraper(base_url=SITE, fetcher=fetcher, page_urls=areas).scrape(pages, ledger=run,
                                                                                       raw_dir=raw_dir(env))
        log.info("scraped %d raw rows from %d of %d pages", len(df), run.count("ok"), len(pages))

        seen_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        if not df.empty:
            # A listing appears once per snapshot: tracking params differ, the path does not.
            df["Listing_Path"] = df["URL"].map(listing_key)
            before = len(df)
            df = df.drop_duplicates(subset="Listing_Path").drop(columns="Listing_Path")
            log.info("dropped %d duplicate listings", before - len(df))
            df["Scraped_At"] = seen_at
        run.rows_unique, run.rows_duplicate = len(df), run.rows_parsed - len(df)
        # A POA listing (price 0) is kept on purpose; only tiles the parser returned nothing for are lost.
        run.tile_reasons = {k: int(v) for k, v in {
            "tiles": run.tiles_seen, "kept": run.rows_unique, "duplicate": run.rows_duplicate,
            "poa": int((df["Price"] == 0).sum()) if "Price" in df else 0, "unparsed": run.rows_parse_failed}.items() if v or k in ("tiles", "kept")}

        # The ledger is a gate too: rows that do not add up are never saved.
        run.gate_problems = ([f"ledger: {p}" for p in run.imbalances()] + validate(df, PRICE_BAND)
                             + crosscheck_problems(run.crosscheck))
        if run.gate_problems:
            for p in run.gate_problems:
                log.error("validation failed: %s", p)
            log.error("keeping existing %s unchanged", DATA_FILE)
            outcome = "rejected"
            return 1

        log.info(
            "validated %d rows | price 0 (POA): %d | suburb Unknown: %d",
            len(df), (df["Price"] == 0).sum(), (df["Suburb"] == "Unknown").sum(),
        )
        run.rows_new, run.rows_updated = update_history(df, seen_at)   # before the snapshot replaces the legacy file
        _write(df, DATA_FILE)
        log.info("saved %s", DATA_FILE)
        outcome = "saved"
        return 0
    finally:
        run.finish(outcome, fetcher)
        off = run.imbalances()
        for p in off:
            log.error("ledger does not balance: %s", p)
        L.append(run, ledger_path)
        log.info("ledger %s: %s, %d/%d pages ok, %d tiles, %d parsed, %d unique, %d new, %d updated%s",
                 run.run_id, outcome, run.count("ok"), len(pages), run.tiles_seen, run.rows_parsed,
                 run.rows_unique, run.rows_new, run.rows_updated, f", stopped: {run.stop_reason}" if run.stop_reason else "")
        if off and outcome == "saved":
            raise SystemExit(1)   # saved rows we cannot account for: fail loudly so the alert fires


if __name__ == "__main__":
    sys.exit(main())
