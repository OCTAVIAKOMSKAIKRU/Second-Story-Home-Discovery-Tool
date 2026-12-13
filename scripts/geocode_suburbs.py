"""Geocode each listing suburb once and cache it in data/suburb_geocodes.csv.

Runs in GitHub Actions (this needs network access to OpenStreetMap Nominatim).
Respects the Nominatim usage policy: one request per second, an identifying
User-Agent, results cached so each suburb is only ever looked up once.
Coordinates are suburb centres, not listing addresses.
"""
import os
import sys
from datetime import datetime, timezone

import pandas as pd
from geopy.extra.rate_limiter import RateLimiter
from geopy.geocoders import Nominatim

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from logic.location import parse_location  # noqa: E402

LISTINGS = "data/property24_listings.csv"
CACHE = "data/suburb_geocodes.csv"
COLUMNS = ["suburb_key", "suburb", "town", "province", "lat", "lon", "match", "status", "geocoded_at"]


def main():
    listings = pd.read_csv(LISTINGS)
    locs = [parse_location(u) for u in listings["URL"]]
    wanted = pd.DataFrame([l for l in locs if l]).drop_duplicates("suburb_key")
    cache = pd.read_csv(CACHE) if os.path.exists(CACHE) else pd.DataFrame(columns=COLUMNS)
    todo = wanted[~wanted["suburb_key"].isin(cache.loc[cache["status"] == "ok", "suburb_key"])]
    print(f"{len(wanted)} suburbs in listings, {len(todo)} to geocode")

    geocode = RateLimiter(
        Nominatim(user_agent="second-story-home-discovery/0.3 (github-actions batch geocoder)", timeout=15).geocode,
        min_delay_seconds=1.1, max_retries=2,
    )
    rows = []
    for _, r in todo.iterrows():
        hit = geocode(f"{r.suburb}, {r.town}, {r.province}, South Africa", country_codes="za")
        if hit is None:  # fall back to suburb + province only
            hit = geocode(f"{r.suburb}, {r.province}, South Africa", country_codes="za")
        rows.append(dict(
            suburb_key=r.suburb_key, suburb=r.suburb, town=r.town, province=r.province,
            lat=round(hit.latitude, 6) if hit else None, lon=round(hit.longitude, 6) if hit else None,
            match=hit.address if hit else "", status="ok" if hit else "not_found",
            geocoded_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        ))
        print(f"{r.suburb_key}: {'ok' if hit else 'not_found'}")

    out = pd.concat([cache[~cache["suburb_key"].isin([x["suburb_key"] for x in rows])], pd.DataFrame(rows)], ignore_index=True)
    out[COLUMNS].sort_values("suburb_key").to_csv(CACHE, index=False)
    found = (out["status"] == "ok").sum()
    print(f"cache now {len(out)} suburbs, {found} with coordinates")
    return 0


if __name__ == "__main__":
    sys.exit(main())
