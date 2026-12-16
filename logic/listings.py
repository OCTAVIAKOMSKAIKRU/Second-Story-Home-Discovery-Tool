"""Load the listing snapshot, attach location and coordinates, and summarise by suburb."""
import os

import pandas as pd

from logic import assumptions as A
from logic.affordability import assess, max_price, rent_benchmark
from logic.availability import annotate, history_from_legacy, price_moves
from logic.location import parse_location
from logic import rents as R

LISTINGS_FILE = "data/property24_listings.csv"
HISTORY_FILE = "data/listing_history.csv"
GEOCODES_FILE = "data/suburb_geocodes.csv"
APPROX = "parent area"  # geocode precision for suburbs placed on the area they belong to


def load(listings_file=LISTINGS_FILE, geocodes_file=GEOCODES_FILE, history_file=HISTORY_FILE, now=None):
    """Every listing we have seen, with location, coordinates and availability (logic/availability.py).
    Reads the history when it exists; otherwise the snapshot, dated by its own Scraped_At or the legacy date."""
    if history_file and os.path.exists(history_file):
        df = pd.read_csv(history_file)
    else:
        df = history_from_legacy(pd.read_csv(listings_file))
    loc = pd.DataFrame([parse_location(u) or {} for u in df["URL"]], index=df.index)
    for col in ("suburb", "town", "province", "suburb_key"):
        df[col] = loc[col] if col in loc else None
    # The URL slug is the primary source; fall back to the tile's own suburb text.
    df["suburb"] = df["suburb"].fillna(df["Suburb"].where(df["Suburb"] != "Unknown"))
    df["price"] = df["Price"].where(df["Price"].between(A.MIN_VALID_PRICE, A.MAX_VALID_PRICE))
    df["bedrooms"] = df["Bedrooms"].where(df["Bedrooms"] > 0)
    df["listing_id"] = df["URL"].str.split("?").str[0]
    df = df.drop_duplicates("listing_id").reset_index(drop=True)
    if os.path.exists(geocodes_file):
        geo = pd.read_csv(geocodes_file)
        geo = geo.loc[geo["status"] == "ok"].copy()
        for col in ("precision", "match"):
            if col not in geo:
                geo[col] = ""
        # "parent area": OSM lacks the suburb, so it stands on the area it belongs to (e.g. Krugersdorp North on Krugersdorp)
        approx = geo["precision"].eq(APPROX)
        geo["placed_at"] = geo["match"].fillna("").str.split(",").str[0].where(approx, "")
        df = df.merge(geo[["suburb_key", "lat", "lon", "placed_at"]], on="suburb_key", how="left")
        df["placed_at"] = df["placed_at"].fillna("")
    else:
        df["lat"] = df["lon"] = float("nan")
        df["placed_at"] = ""
    if "Scraped_At" not in df:
        df["Scraped_At"] = None
    for col, default in (("Price_Reduced", "No"), ("Listing_Status", "available")):
        df[col] = df[col].fillna(default) if col in df else default
    df["price_move"] = price_moves(df)
    return annotate(df, now)


def with_affordability(df, buyer, rent_table=None):
    """Each listing's monthly cost for this buyer, beside the advertised rent of similar homes in its suburb
    (logic/rents.py; rent_table from R.medians) and the buyer's own rent when they gave it."""
    rows = [assess(None if pd.isna(p) else float(p), buyer) for p in df["price"]]
    out = pd.concat([df, pd.DataFrame(rows, index=df.index).drop(columns="price_known")], axis=1)
    out["rent_benchmark"] = [rent_benchmark(p, pr) if pd.notna(p) else None for p, pr in zip(out["price"], out["province"])]
    out = R.compare(out, rent_table)
    out["buy_minus_my_rent"] = (out["monthly_total"] - buyer.current_rent).round(2) if buyer.current_rent > 0 else float("nan")
    order = {"comfortable": 0, "stretch": 1, "over": 2, "unknown": 3}
    return out.assign(_o=out["verdict"].map(order)).sort_values(["_o", "monthly_total"]).drop(columns="_o")


def suburbs(df, buyer):
    """One row per suburb: counts, median and lowest price, and how many listings fit the buyer."""
    ceiling = max_price(buyer)
    if "placed_at" not in df:
        df = df.assign(placed_at="")
    g = df.groupby("suburb_key", dropna=True)
    out = g.agg(
        suburb=("suburb", "first"), town=("town", "first"), province=("province", "first"),
        lat=("lat", "first"), lon=("lon", "first"), placed_at=("placed_at", "first"),
        listings=("listing_id", "count"), priced=("price", "count"),
        median_price=("price", "median"), lowest_price=("price", "min"),
    ).reset_index()
    fit = df[df["price"] <= ceiling].groupby("suburb_key")["listing_id"].count()
    out["within_budget"] = out["suburb_key"].map(fit).fillna(0).astype(int)
    out["fit_share"] = (out["within_budget"] / out["priced"].where(out["priced"] > 0)).fillna(0).round(3)
    # Asking-price movement on listings we watch: a negotiation signal, not a valuation or a growth rate.
    moves = df.get("price_move", pd.Series("", index=df.index))
    for move, col in (("cut", "price_cuts"), ("rise", "price_rises")):
        out[col] = out["suburb_key"].map(df[moves == move].groupby("suburb_key")["listing_id"].count()).fillna(0).astype(int)
    return out.sort_values(["within_budget", "listings"], ascending=False).reset_index(drop=True)


def location_note(row):
    """Plain words for a suburb placed approximately, else ''."""
    placed = row.get("placed_at", "") if hasattr(row, "get") else ""
    if not isinstance(placed, str) or not placed:
        return ""
    return (f"Approximate location: OpenStreetMap has no {row['suburb']}, so it is placed at {placed}. "
            "Its position and commute distances may be a few kilometres out.")
