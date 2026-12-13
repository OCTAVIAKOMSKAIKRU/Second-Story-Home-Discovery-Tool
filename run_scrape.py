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

from scraper.scraper import Property24Scraper

DATA_FILE = "data/property24_listings.csv"
BASE_URL = (
    "https://www.property24.com/for-sale/advanced-search/results"
    "?sp=cid%3d767%2c3%2c7%2c8%2c5%26pf%3d300000%26pt%3d700000"
    "&PropertyCategory=House%2cApartmentOrFlat"
)
REQUIRED_COLUMNS = [
    "Title", "Price", "Suburb", "City", "Bedrooms", "Bathrooms", "Parking",
    "Power_Resilient", "No_Transfer_Duty", "Agent", "URL",
]
MIN_ROWS = 20                 # fewer listings than this means the page layout or access broke
MAX_PRICE = 50_000_000        # above this the price string was mis-parsed
MAX_BAD_PRICE_SHARE = 0.25    # share of rows with price 0 or above MAX_PRICE we tolerate
MAX_UNKNOWN_SUBURB_SHARE = 0.25

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("scrape")


def validate(df):
    """Return a list of gate failures; empty means the snapshot is safe to save."""
    problems = []
    if df.empty:
        return ["scrape returned 0 rows: site unreachable, blocked, or page layout changed"]
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        return [f"missing columns: {missing}"]
    if len(df) < MIN_ROWS:
        problems.append(f"only {len(df)} rows (minimum {MIN_ROWS})")
    if len(df):
        bad_price = ((df["Price"] <= 0) | (df["Price"] > MAX_PRICE)).mean()
        unknown_suburb = (df["Suburb"] == "Unknown").mean()
        if bad_price > MAX_BAD_PRICE_SHARE:
            problems.append(f"{bad_price:.0%} of rows have price 0 or above R{MAX_PRICE:,}")
        if unknown_suburb > MAX_UNKNOWN_SUBURB_SHARE:
            problems.append(f"{unknown_suburb:.0%} of rows have suburb 'Unknown'")
    return problems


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
        "validated %d rows | price 0: %d | price > R%s: %d | suburb Unknown: %d",
        len(df), (df["Price"] == 0).sum(), f"{MAX_PRICE:,}",
        (df["Price"] > MAX_PRICE).sum(), (df["Suburb"] == "Unknown").sum(),
    )
    os.makedirs(os.path.dirname(DATA_FILE), exist_ok=True)
    tmp = DATA_FILE + ".tmp"
    df.to_csv(tmp, index=False)
    os.replace(tmp, DATA_FILE)  # atomic: readers never see a half-written file
    log.info("saved %s", DATA_FILE)
    return 0


if __name__ == "__main__":
    sys.exit(main())
