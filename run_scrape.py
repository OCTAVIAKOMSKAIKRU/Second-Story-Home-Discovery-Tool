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

from logic.validation import validate
from scraper.scraper import Property24Scraper

DATA_FILE = "data/property24_listings.csv"
BASE_URL = (
    "https://www.property24.com/for-sale/advanced-search/results"
    "?sp=cid%3d767%2c3%2c7%2c8%2c5%26pf%3d300000%26pt%3d700000"
    "&PropertyCategory=House%2cApartmentOrFlat"
)
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("scrape")


def main():
    df = Property24Scraper(base_url=BASE_URL, start_page=1, end_page=5).scrape()
    log.info("scraped %d raw rows", len(df))

    if not df.empty:
        # A listing appears once per snapshot: tracking params differ, the path does not.
        df["Listing_Path"] = df["URL"].str.split("?").str[0]
        before = len(df)
        df = df.drop_duplicates(subset="Listing_Path").drop(columns="Listing_Path")
        log.info("dropped %d duplicate listings", before - len(df))
        df["Scraped_At"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    problems = validate(df)
    if problems:
        for p in problems:
            log.error("validation failed: %s", p)
        log.error("keeping existing %s unchanged", DATA_FILE)
        return 1

    log.info(
        "validated %d rows | price 0 (POA): %d | suburb Unknown: %d",
        len(df), (df["Price"] == 0).sum(), (df["Suburb"] == "Unknown").sum(),
    )
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    tmp = DATA_FILE + ".tmp"
    df.to_csv(tmp, index=False)
    os.replace(tmp, DATA_FILE)  # atomic: readers never see a half-written file
    log.info("saved %s", DATA_FILE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
