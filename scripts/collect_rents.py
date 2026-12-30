"""Collect advertised rents for the suburbs we list homes in, so the app can put local rent beside the cost of buying.

Source: Property24's /to-rent/<suburb>/<town>/gauteng/<id> area pages, the rental twin of each /for-sale/ area in
config/p24_areas.csv. robots.txt allows them ("Disallow: /to-rent/advanced-search" only; checked 16 Dec 2026).
Fetching is the same polite fetcher as the listings scrape: honest User-Agent, robots.txt obeyed, 30-60 s between
pages, stop after two refusals (scraper/fetch.py). Only page 1 of each area is read.

What is kept per advert: its path, suburb, title (e.g. "2 Bedroom Apartment"), bedrooms, rent, and when we saw it.
No agent or agency names. Skipped, because they are not one home at one rent: development tiles ("From R4 500 to
R6 500"), commercial and industrial property and rooms (logic/rents.py is_home), and rents outside R1 000-R100 000.

Each run asks for the next RENT_PAGES areas after the last one the previous saved rent run fetched (default 5, so 59
areas are covered every 12 runs, well inside the 90 days logic/rents.py counts as current), merges the adverts into
data/rent_listings.csv, and appends a balanced ledger record (source property24-rents) to data/scrape_runs.jsonl,
saved or not. The record's tile_reasons says why each tile did or did not become a rent row (REASONS below).
  RENT_PAGES        rental area pages per run (default 5)
  RENT_START_PAGE   start at this area (1-based row of config/p24_areas.csv) instead of the rotation
  SCRAPE_RAW_DIR    save each fetched page there, redacted, for replay (scraper/raw_store.py)
Exit code 0 when saved, 1 when rejected.
"""
import logging
import os
import re
import sys
from collections import Counter
from datetime import datetime, timezone

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import run_scrape as S  # noqa: E402
from logic import rents as R  # noqa: E402
from logic.availability import listing_key  # noqa: E402
from logic.location import parse_location  # noqa: E402
from scraper import ledger as L  # noqa: E402
from scraper.fetch import FetchConfig, PoliteFetcher  # noqa: E402
from scraper.scraper import Property24Scraper, crosscheck_problems  # noqa: E402

DEFAULT_PAGES_PER_RUN = 5
# Parser health: the share of tiles that carry any price at all. A changed layout loses the price on every tile; a
# commercial or industrial advert still has one, and is skipped on purpose, so skipped tiles are not failures here.
# (Gating on kept homes rejected good runs on 17 and 18 Dec 2026: Die Hoewes and Allens Nek are mostly commercial.)
MIN_PRICED_SHARE = 0.5
log = logging.getLogger("scrape")


def rent_urls(areas_path=S.AREAS_FILE):
    """The /to-rent/ twin of every /for-sale/ area, without the sale price filter."""
    return [u.split("?")[0].replace(f"{S.SITE}/for-sale/", f"{S.SITE}/to-rent/", 1) for u in S.load_areas(areas_path)]


KEPT = "kept"
# Why a scraped tile gave no rent row, checked in this order; a tile gets the first that applies. Only no_price can be
# the parser losing tiles. The others are adverts skipped on purpose (see the module docstring) and duplicates.
REASONS = {
    "no_price": "no price read (POA, or a price the parser cannot read)",
    "not_rental": "links to a development or other page, not one rental",
    "not_home": "commercial, industrial, land, a room or another non-home title",
    "rent_out_of_range": f"rent outside R{R.MIN_RENT:,}-R{R.MAX_RENT:,} (a mis-read or a development range)",
    "no_location": "no suburb in the advert's address",
    "duplicate": "the same advert shown twice",
}


def reasons(df):
    """One label per scraped tile: KEPT, or the first REASONS key that stops it becoming a rent row."""
    if df.empty:
        return pd.Series(dtype=object)
    out = pd.Series(KEPT, index=df.index, dtype=object)
    rules = [
        ("no_price", ~(df["Price"] > 0)),
        ("not_rental", ~df["URL"].str.startswith(f"{S.SITE}/to-rent/")),
        ("not_home", ~df["Title"].map(R.is_home)),
        ("rent_out_of_range", ~df["Price"].between(R.MIN_RENT, R.MAX_RENT)),
        ("no_location", df["URL"].map(lambda u: not (parse_location(u) or {}).get("suburb_key"))),
    ]
    for name, failed in rules:
        out[(out == KEPT) & failed] = name
    repeat = df.loc[out == KEPT, "URL"].map(listing_key).duplicated()
    out[repeat[repeat].index] = "duplicate"
    return out


def breakdown(why, tiles_seen):
    """Counts per outcome, with tiles the parser returned nothing for as 'unparsed', e.g.
    {'tiles': 70, 'kept': 38, 'not_home': 25, 'no_price': 4, 'unparsed': 0, ...}; zero counts left out."""
    counts = {"tiles": int(tiles_seen), KEPT: int((why == KEPT).sum())}
    counts.update({k: int((why == k).sum()) for k in REASONS if (why == k).any()})
    unparsed = int(tiles_seen) - len(why)
    if unparsed:
        counts["unparsed"] = unparsed
    return counts


def describe(counts):
    """'70 tiles: 38 kept; skipped on purpose: 25 not_home; not read: 4 no_price, 1 unparsed'."""
    skipped = [f"{counts[k]} {k}" for k in ("not_rental", "not_home", "rent_out_of_range", "no_location", "duplicate")
               if counts.get(k)]
    lost = [f"{counts[k]} {k}" for k in ("no_price", "unparsed") if counts.get(k)]
    return (f"{counts['tiles']} tiles: {counts[KEPT]} kept; skipped on purpose: {', '.join(skipped) or 'none'}; "
            f"not read: {', '.join(lost) or 'none'}")


def to_rows(df, seen_at):
    """Scraped tiles -> rent_listings rows; drops tiles that are not one home at one rent (see reasons)."""
    if df.empty:
        return pd.DataFrame(columns=R.COLUMNS)
    df = df[reasons(df) == KEPT].copy()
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
    after = S.resume_after(L.read(ledger_path), "property24-rents", urls)
    pages = S.plan_pages(len(urls), {"SCRAPE_PAGES": env.get("RENT_PAGES") or str(DEFAULT_PAGES_PER_RUN),
                                     "SCRAPE_START_PAGE": env.get("RENT_START_PAGE", "")}, resume_after=after)
    run = L.RunLedger.start("property24-rents", f"{S.SITE}/to-rent/ area pages ({S.AREAS_FILE}, {len(urls)} areas)",
                            fetcher.config.as_dict())
    run.runner = S.runner(env)
    log.info("rents run %s: areas %s (%s)", run.run_id, pages,
             "start page set" if env.get("RENT_START_PAGE") else f"after area {after}" if after else "by date")
    outcome = "error"
    try:
        raw = Property24Scraper(base_url=S.SITE, fetcher=fetcher, page_urls=urls).scrape(pages, ledger=run,
                                                                                         raw_dir=S.raw_dir(env))
        seen_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        rows = to_rows(raw, seen_at)
        why = reasons(raw)
        counts = breakdown(why, run.tiles_seen)
        run.tile_reasons = counts
        log.info("rents tiles: %s", describe(counts))
        # Titles are property types ("Commercial Property"), never names: logged so a home type the filter misses shows.
        not_home = Counter(re.sub(r"^\d+(\.\d+)? Bedroom ", "", t) for t in raw.loc[why == "not_home", "Title"]) \
            if not raw.empty else Counter()
        if not_home:
            log.info("rents skipped as not a home, by title: %s", ", ".join(f"{t} ({n})" for t, n in not_home.most_common(8)))
        # Skipped tiles (developments, commercial, rooms, out-of-range rents) count as not parsed: they gave no usable
        # row. A repeat of an advert already kept counts as a duplicate, so parsed = unique + duplicate still balances.
        run.rows_duplicate = counts.get("duplicate", 0)
        run.rows_unique = len(rows)
        run.rows_parsed = run.rows_unique + run.rows_duplicate
        run.rows_parse_failed = run.tiles_seen - run.rows_parsed
        problems = [f"ledger: {p}" for p in run.imbalances()] + crosscheck_problems(run.crosscheck)
        if run.count("ok") == 0:
            problems.append("no rental page was fetched")
        else:
            priced = int((raw["Price"] > 0).sum()) if "Price" in raw else 0
            if run.tiles_seen and priced / run.tiles_seen < MIN_PRICED_SHARE:
                problems.append(f"only {priced} of {run.tiles_seen} tiles carry a price: the page layout may have changed "
                                f"({describe(counts)})")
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
