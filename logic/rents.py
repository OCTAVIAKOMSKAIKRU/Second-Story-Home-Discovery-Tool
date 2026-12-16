"""Local rent: what similar homes in the same suburb are advertised to rent for, beside the monthly cost of buying.

Source: data/rent_listings.csv, collected by scripts/collect_rents.py from Property24's /to-rent/ area pages
(robots.txt allows them; checked 16 Dec 2026). These are ADVERTISED rents, not signed leases, from one portal.

A listing is compared with rentals of the same size band in its suburb. When fewer than MIN_SAMPLE such rentals
were seen, it falls back to every rental in the suburb, and with fewer than that it shows nothing rather than a
number built on one or two adverts. Pure functions: no Streamlit, no network.
"""
import os
import re

import pandas as pd

RENT_FILE = "data/rent_listings.csv"
COLUMNS = ["listing_id", "suburb_key", "suburb", "town", "title", "bedrooms", "rent", "first_seen", "last_seen"]
MIN_RENT, MAX_RENT = 1_000, 100_000   # a monthly rent outside this is a mis-read or a room, not a home
MIN_SAMPLE = 3                        # fewer adverts than this is an anecdote, not a local rent
MAX_AGE_DAYS = 90                     # adverts older than this no longer describe the market
ALL = "all"
# A home someone could live in. The rental results also carry commercial and industrial property with no bedroom count
# (82 of 241 adverts on 16 Dec 2026, median R30k+), and rooms in shared houses: neither is the home a buyer compares.
HOME = re.compile(r"\b(apartment|flat|townhouse|house|cottage|duplex|simplex|penthouse|loft)\b", re.I)
NOT_HOME = re.compile(r"\b(commercial|industrial|office|retail|warehouse|farm|vacant land|room)\b", re.I)
STUDIO = re.compile(r"\b(studio|bachelor)\b", re.I)


def is_home(title):
    return isinstance(title, str) and bool(HOME.search(title)) and not NOT_HOME.search(title)


def bedrooms_of(bedrooms, title):
    """Bedroom count for banding: a studio is 1; any other advert without a count has an unknown size (None)."""
    if bedrooms is not None and not pd.isna(bedrooms) and float(bedrooms) > 0:
        return float(bedrooms)
    return 1.0 if isinstance(title, str) and STUDIO.search(title) else None


def size_band(bedrooms):
    """'1' (studio or one bedroom), '2', '3' (three or more); None when unknown."""
    if bedrooms is None or pd.isna(bedrooms):
        return None
    b = float(bedrooms)
    return "1" if b <= 1 else "2" if b < 3 else "3"


def band_label(band):
    return {"1": "studio or 1-bed", "2": "2-bed", "3": "3+ bed", ALL: "all sizes"}[band]


def load(path=RENT_FILE):
    if not path or not os.path.exists(path):
        return pd.DataFrame(columns=COLUMNS)
    return pd.read_csv(path)


def medians(rents, now=None, max_age_days=MAX_AGE_DAYS):
    """One row per (suburb_key, band) plus (suburb_key, 'all'): n, median, p25, p75, newest, from recent adverts."""
    cols = ["suburb_key", "band", "n", "median", "p25", "p75", "newest"]
    if rents is None or rents.empty:
        return pd.DataFrame(columns=cols)
    now = pd.Timestamp(now or pd.Timestamp.now(tz="UTC"))
    now = now.tz_localize("UTC") if now.tzinfo is None else now
    df = rents.copy()
    df["seen"] = pd.to_datetime(df["last_seen"], utc=True, errors="coerce")
    df = df[df["rent"].between(MIN_RENT, MAX_RENT) & (df["seen"] >= now - pd.Timedelta(days=max_age_days))
            & df["title"].map(is_home)]
    if df.empty:
        return pd.DataFrame(columns=cols)
    df["band"] = [size_band(bedrooms_of(b, t)) for b, t in zip(df["bedrooms"], df["title"])]
    both = pd.concat([df.dropna(subset=["band"]), df.assign(band=ALL)])
    g = both.groupby(["suburb_key", "band"])
    out = g.agg(n=("rent", "size"), median=("rent", "median"), newest=("seen", "max"))
    out["p25"] = g["rent"].quantile(0.25)
    out["p75"] = g["rent"].quantile(0.75)
    return out.reset_index()[cols]


def local_rent(suburb_key, bedrooms, table, min_sample=MIN_SAMPLE):
    """(median, n, band) for a home: same size band first, then all sizes; None when the sample is too small."""
    if table is None or table.empty or not isinstance(suburb_key, str):
        return None
    here = table[table["suburb_key"] == suburb_key].set_index("band")
    for band in (size_band(bedrooms), ALL):
        if band in here.index and here.loc[band, "n"] >= min_sample:
            r = here.loc[band]
            return float(r["median"]), int(r["n"]), band
    return None


def compare(df, table, min_sample=MIN_SAMPLE):
    """Add rent_local, rent_n, rent_band and buy_minus_rent (monthly_total - rent_local) to listings."""
    out = df.copy()
    hits = [local_rent(k, b, table, min_sample) for k, b in zip(out["suburb_key"], out["bedrooms"])]
    out["rent_local"] = [h[0] if h else None for h in hits]
    out["rent_n"] = [h[1] if h else 0 for h in hits]
    out["rent_band"] = [h[2] if h else None for h in hits]
    total = pd.to_numeric(out["monthly_total"], errors="coerce") if "monthly_total" in out else pd.Series(float("nan"), index=out.index)
    out["buy_minus_rent"] = (total - pd.to_numeric(out["rent_local"], errors="coerce")).round(2)
    return out
