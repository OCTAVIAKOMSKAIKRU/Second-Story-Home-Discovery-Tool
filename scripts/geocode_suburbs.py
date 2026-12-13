"""Geocode each listing suburb once and cache it in data/suburb_geocodes.csv.

Runs in GitHub Actions (this needs network access to OpenStreetMap Nominatim).
Respects the Nominatim usage policy: one request per second, an identifying
User-Agent, results cached so each suburb is only ever looked up once.
Coordinates are suburb centres, not listing addresses. Only OpenStreetMap *place*
results are accepted (suburb, neighbourhood, town...); a road, school or shop with the
suburb's name is rejected, because "near the suburb" is not the suburb.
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
HISTORY = "data/listing_history.csv"  # every listing ever seen; preferred when present
CACHE = "data/suburb_geocodes.csv"
COLUMNS = ["suburb_key", "suburb", "town", "province", "lat", "lon", "match", "osm_type", "rule", "status", "geocoded_at"]
# Rule v2 (2026-12-13): "residential" results were estates or roads named like the suburb, so only
# settlement types count, and the result's address must name the expected town.
RULE = "place-v2"
PLACE_TYPES = {"suburb", "neighbourhood", "quarter", "city_district", "town", "village", "hamlet", "city"}


def _place(results, town):
    """First settlement-type result whose address names the expected town, else None."""
    for hit in results or []:
        if hit.raw.get("addresstype") in PLACE_TYPES and town.lower() in hit.address.lower():
            return hit
    return None


def main():
    listings = pd.read_csv(HISTORY if os.path.exists(HISTORY) else LISTINGS)
    locs = [parse_location(u) for u in listings["URL"]]
    wanted = pd.DataFrame([l for l in locs if l]).drop_duplicates("suburb_key")
    cache = pd.read_csv(CACHE) if os.path.exists(CACHE) else pd.DataFrame(columns=COLUMNS)
    if "rule" not in cache:
        cache["rule"] = ""
    cache = cache[cache["rule"] == RULE]  # rows made under an older rule are redone
    todo = wanted[~wanted["suburb_key"].isin(cache.loc[cache["status"] == "ok", "suburb_key"])]
    print(f"{len(wanted)} suburbs in listings, {len(todo)} to geocode")

    geocode = RateLimiter(
        Nominatim(user_agent="second-story-home-discovery/0.3 (github-actions batch geocoder)", timeout=15).geocode,
        min_delay_seconds=1.1, max_retries=2,
    )
    rows = []
    for _, r in todo.iterrows():
        name = r.suburb[:-3] if r.suburb.endswith(" Ah") else r.suburb  # "AH" = agricultural holdings
        hit = None
        for q in (f"{name}, {r.town}, {r.province}", f"{name}, {r.province}"):
            hit = _place(geocode(q, country_codes="za", exactly_one=False, limit=5), r.town)
            if hit:
                break
        rows.append(dict(
            suburb_key=r.suburb_key, suburb=r.suburb, town=r.town, province=r.province,
            lat=round(hit.latitude, 6) if hit else None, lon=round(hit.longitude, 6) if hit else None,
            match=hit.address if hit else "", osm_type=hit.raw.get("addresstype", "") if hit else "", rule=RULE,
            status="ok" if hit else "not_found",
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
