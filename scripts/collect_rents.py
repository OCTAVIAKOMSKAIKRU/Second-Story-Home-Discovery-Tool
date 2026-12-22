"""Collect advertised rents for the suburbs we list homes in, so the app can put local rent beside the cost of buying.

Source: Property24's /to-rent/<suburb>/<town>/gauteng/<id> area pages, the rental twin of each /for-sale/ area in
config/p24_areas.csv. robots.txt allows them ("Disallow: /to-rent/advanced-search" only; checked 16 Dec 2026).
Fetching is the same polite fetcher as the listings scrape: honest User-Agent, robots.txt obeyed, 30-60 s between
pages, stop after two refusals (scraper/fetch.py). Only page 1 of each area is read.

What is kept per advert: its path, suburb, title (e.g. "2 Bedroom Apartment"), bedrooms, rent, and when we saw it.
No agent or agency names. Skipped, because they are not one home at one rent: development tiles ("From R4 500 to
R6 500"), commercial and industrial property and rooms (logic/rents.py is_home), and rents outside R1 000-R100 000.

Each run asks for the next RENT_PAGES areas (default 5, so 59 areas are covered every 12 days, well inside the 90
days logic/rents.py counts as current), merges the adverts into data/rent_listings.csv, and appends a balanced
ledger record (source property24-rents) to data/scrape_runs.jsonl, saved or not.
  RENT_PAGES        rental area pages per run (default 5)
  RENT_START_PAGE   start at this area (1-based row of config/p24_areas.csv) instead of today's rotation
Exit code 0 when saved, 1 when rejected.
"""
import logging
import os
import sys
from datetime import datetime, timezone

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import run_scrape as S  # noqa: E402
from logic import rents as R  # noqa: E402
from logic.availability import listing_key  # noqa: E402
from logic.location import parse_location  # noqa: E402
from scraper import ledger as L  # noqa: E402
from scraper.fetch import FetchConfig, PoliteFetcher  # noqa: E402
from scraper.scraper import Property24Scraper  # noqa: E402

DEFAULT_PAGES_PER_RUN = 5
# Parser health: the share of tiles that carry any price at all. A changed layout loses the price on every tile; a
# commercial or industrial advert still has one, and is skipped on purpose, so skipped tiles are not failures here.
# (Gating on kept homes rejected good runs on 17 and 18 Dec 2026: Die Hoewes and Allens Nek are mostly commercial.)
MIN_PRICED_SHARE = 0.5
log = logging.getLogger("scrape")


def rent_urls(areas_path=S.AREAS_FILE):
    """The /to-rent/ twin of every /for-sale/ area, without the sale price filter."""
    return [u.split("?")[0].replace(f"{S.SITE}/for-sale/", f"{S.SITE}/to-rent/", 1) for u in S.load_areas(areas_path)]


def to_rows(df, seen_at):
    """Scraped tiles -> rent_listings rows; drops tiles that are not one home at one rent."""
    if df.empty:
        return pd.DataFrame(columns=R.COLUMNS)
    df = df[df["URL"].str.startswith(f"{S.SITE}/to-rent/") & df["Price"].between(R.MIN_RENT, R.MAX_RENT)
            & df["Title"].map(R.is_home)].copy()
    loc = [parse_location(u) or {} for u in df["URL"]]
    out = pd.DataFrame({
        "listing_id": df["URL"].map(listing_key).values,
        "suburb_key": [x.get("suburb_key") for x in loc], "suburb": [x.get("suburb") for x in loc],
        "town": [x.get("town") for x in loc], "title": df["Title"].values,
        "bedrooms": [R.bedrooms_of(b, t) for b, t in zip(df["Bedrooms"], df["Title"])], "rent": df["Price"].astype(int).values,
        "first_seen": seen_at, "last_seen": seen_at,
    })
    return out.dropna(subset=["suburb_key"]).drop_duplicates("listing_id").reset_index(drop=True)


def merge(existing, new):
    """Upsert by listing_id: a re-seen advert keeps first_seen and takes the new rent and last_seen. Nothing is deleted;
    old adverts age out of the medians on their own (logic/rents.py MAX_AGE_DAYS)."""
    if existing is None or existing.empty:
        return new[R.COLUMNS].copy(), len(new), 0
    known = existing.set_index("listing_id")
    updated = new["listing_id"].isin(known.index)
    new = new.copy()
    new.loc[updated, "first_seen"] = known.loc[new.loc[updated, "listing_id"], "first_seen"].values
    merged = pd.concat([existing[~existing["listing_id"].isin(new["listing_id"])], new])[R.COLUMNS]
    return merged.sort_values(["suburb_key", "listing_id"]).reset_index(drop=True), int((~updated).sum()), int(updated.sum())


def main(fetcher=None, env=None, ledger_path=None, areas_path=None, rent_file=R.RENT_FILE):
    env = os.environ if env is None else env
    ledger_path = ledger_path or L.LEDGER_FILE
    fetcher = fetcher or PoliteFetcher(FetchConfig.from_env(env))
    urls = rent_urls(areas_path or S.AREAS_FILE)
    pages = S.plan_pages(len(urls), {"SCRAPE_PAGES": env.get("RENT_PAGES") or str(DEFAULT_PAGES_PER_RUN),
                                     "SCRAPE_START_PAGE": env.get("RENT_START_PAGE", "")})
    run = L.RunLedger.start("property24-rents", f"{S.SITE}/to-rent/ area pages ({S.AREAS_FILE}, {len(urls)} areas)",
                            fetcher.config.as_dict())
    run.runner = S.runner(env)
    log.info("rents run %s: areas %s", run.run_id, pages)
    outcome = "error"
    try:
        raw = Property24Scraper(base_url=S.SITE, fetcher=fetcher, page_urls=urls).scrape(pages, ledger=run)
        seen_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows = to_rows(raw, seen_at)
        # Skipped tiles (developments, commercial, rooms, out-of-range rents) count as not parsed: they gave no usable row.
        run.rows_parsed, run.rows_parse_failed = len(rows), run.tiles_seen - len(rows)
        run.rows_unique, run.rows_duplicate = len(rows), 0
        problems = [f"ledger: {p}" for p in run.imbalances()]
        if run.count("ok") == 0:
            problems.append("no rental page was fetched")
        else:
            priced = int((raw["Price"] > 0).sum()) if "Price" in raw else 0
            if run.tiles_seen and priced / run.tiles_seen < MIN_PRICED_SHARE:
                problems.append(f"only {priced} of {run.tiles_seen} tiles carry a price: the page layout may have changed")
        run.gate_problems = problems
        if problems:
            for p in problems:
                log.error("rents rejected: %s", p)
            outcome = "rejected"
            return 1
        merged, run.rows_new, run.rows_updated = merge(R.load(rent_file), rows)
        S._write(merged, rent_file)
        log.info("saved %s: %d adverts (%d new, %d updated)", rent_file, len(merged), run.rows_new, run.rows_updated)
        outcome = "saved"
        return 0
    finally:
        run.finish(outcome, fetcher)
        L.append(run, ledger_path)
        log.info("ledger %s: %s, %d/%d pages ok, %d tiles, %d rents kept%s", run.run_id, outcome, run.count("ok"),
                 len(pages), run.tiles_seen, run.rows_parsed, f", stopped: {run.stop_reason}" if run.stop_reason else "")


if __name__ == "__main__":
    sys.exit(main())
