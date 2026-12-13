"""Scheduled scrape entry point (used by .github/workflows/scrape.yml).

app.py only scrapes when the CSV is missing, so the nightly job never refreshed
data. This script always scrapes, validates the result, and replaces the CSV
only when the new snapshot passes every gate. A failed gate exits non-zero so
the workflow goes red instead of silently committing bad data.
"""
import logging
import os
import sys
from datetime import datetime, timezone

import pandas as pd

from logic.availability import history_from_legacy, upsert_history
from logic.validation import validate
from scraper.scraper import Property24Scraper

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


def update_history(snapshot, seen_at):
    """Upsert the snapshot into the history; seed it from the legacy CSV the first time."""
    if os.path.exists(HISTORY_FILE):
        history = pd.read_csv(HISTORY_FILE)
    elif os.path.exists(DATA_FILE):
        history = history_from_legacy(pd.read_csv(DATA_FILE))
    else:
        history = None
    merged = upsert_history(history, snapshot, seen_at)
    _write(merged, HISTORY_FILE)
    log.info("history: %d listings, %d seen in this snapshot", len(merged), len(snapshot))


def main():
    df = Property24Scraper(base_url=BASE_URL, start_page=1, end_page=5).scrape()
    log.info("scraped %d raw rows", len(df))

    if not df.empty:
        # A listing appears once per snapshot: tracking params differ, the path does not.
        df["Listing_Path"] = df["URL"].str.split("?").str[0]
        before = len(df)
        df = df.drop_duplicates(subset="Listing_Path").drop(columns="Listing_Path")
        log.info("dropped %d duplicate listings", before - len(df))
        seen_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        df["Scraped_At"] = seen_at

    problems = validate(df, PRICE_BAND)
    if problems:
        for p in problems:
            log.error("validation failed: %s", p)
        log.error("keeping existing %s unchanged", DATA_FILE)
        return 1

    log.info(
        "validated %d rows | price 0 (POA): %d | suburb Unknown: %d",
        len(df), (df["Price"] == 0).sum(), (df["Suburb"] == "Unknown").sum(),
    )
    update_history(df, seen_at)   # before the snapshot replaces the legacy file it may seed from
    _write(df, DATA_FILE)
    log.info("saved %s", DATA_FILE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
