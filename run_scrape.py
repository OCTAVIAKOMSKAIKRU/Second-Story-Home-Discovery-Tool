"""Scheduled scrape entry point (used by .github/workflows/scrape.yml and maintenance.yml).

This script always scrapes, validates the result, and replaces the CSV only when the new snapshot passes
every gate. A failed gate exits non-zero so the workflow goes red instead of silently committing bad data.

Fetching is polite and configurable through SCRAPE_* environment variables (scraper/fetch.py), pages are
rotated daily so partial runs still cover every page within a few days, and every run appends a balanced
ledger record to data/scrape_runs.jsonl (scraper/ledger.py), whether it saved data or not.
  SCRAPE_PAGES       pages in the search to cycle through (default 5)
  SCRAPE_START_PAGE  start on this page instead of today's rotation (e.g. to re-run page 3 by hand)
"""
import logging
import os
import sys
from datetime import datetime, timezone

import pandas as pd

from logic.availability import history_from_legacy, listing_key, upsert_history
from logic.validation import validate
from scraper import ledger as L
from scraper.fetch import FetchConfig, PoliteFetcher
from scraper.scraper import Property24Scraper, rotated_pages

DATA_FILE = "data/property24_listings.csv"
HISTORY_FILE = "data/listing_history.csv"   # every listing ever seen, with first_seen / last_seen
PRICE_BAND = (300_000, 700_000)   # the search filter; validation checks every price falls inside it
BASE_URL = (
    "https://www.property24.com/for-sale/advanced-search/results"
    f"?sp=cid%3d767%2c3%2c7%2c8%2c5%26pf%3d{PRICE_BAND[0]}%26pt%3d{PRICE_BAND[1]}"
    "&PropertyCategory=House%2cApartmentOrFlat"
)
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


def plan_pages(env=None, today=None):
    env = os.environ if env is None else env
    n = int(env.get("SCRAPE_PAGES") or 5)
    start = int(env["SCRAPE_START_PAGE"]) if env.get("SCRAPE_START_PAGE") else None
    if n < 1 or (start is not None and not 1 <= start <= n):
        raise ValueError(f"SCRAPE_PAGES must be >= 1 and SCRAPE_START_PAGE within 1..{n}")
    today = today or datetime.now(timezone.utc).date()
    return rotated_pages(n, today.toordinal(), start)


def main(fetcher=None, env=None, ledger_path=None):
    ledger_path = ledger_path or L.LEDGER_FILE
    fetcher = fetcher or PoliteFetcher(FetchConfig.from_env(env))
    pages = plan_pages(env)
    run = L.RunLedger.start("property24", BASE_URL, fetcher.config.as_dict())
    log.info("run %s: pages %s, %.0f-%.0f s apart", run.run_id, pages, fetcher.config.delay_min_s, fetcher.config.delay_max_s)
    outcome = "error"
    try:
        df = Property24Scraper(base_url=BASE_URL, fetcher=fetcher).scrape(pages, ledger=run)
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

        # The ledger is a gate too: rows that do not add up are never saved.
        run.gate_problems = [f"ledger: {p}" for p in run.imbalances()] + validate(df, PRICE_BAND)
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
