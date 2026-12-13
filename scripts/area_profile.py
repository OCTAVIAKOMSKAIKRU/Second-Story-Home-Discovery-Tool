"""Build data/area_profile.csv: what is around each suburb for someone who works in Gauteng.

Per geocoded suburb centre:
- distance to the nearest Gautrain station and to each job hub station (straight line, km);
- counts of places mapped in OpenStreetMap within AROUND_M: health, schools, parks and sport,
  shops, food and leisure, bus and train stops.

Sources: OpenStreetMap via the Overpass API (ODbL), one query per suburb, 2 s apart, honest
User-Agent, cached for MAX_AGE_DAYS. OSM coverage is uneven: townships and new estates are
often under-mapped, so a low count can mean missing map data rather than missing services.
Straight-line distance is not travel time; the app says so.

Safety is deliberately not here: it needs SAPS station statistics joined to police precinct
boundaries and population (docs/DATA_SOURCING.md, "Area profile").
"""
import math
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import pandas as pd
import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from logic.geo import haversine_km  # noqa: E402

GEOCODES = "data/suburb_geocodes.csv"
OUT = "data/area_profile.csv"
STATIONS_OUT = "data/gautrain_stations.csv"
# Public instances listed on the OSM wiki; the second is tried when the first is busy (502/504/429).
OVERPASS = ["https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter",
            "https://overpass.kumi.systems/api/interpreter"]
GAUTENG_BBOX = "-26.95,27.30,-25.10,28.95"   # south, west, north, east
UA = {"User-Agent": "second-story-home-discovery/0.3 (github-actions area profile; low-rate, cached)"}
AROUND_M = 2000
MAX_AGE_DAYS = 90
RULE = "area-v1"
# Gautrain stations next to the main job nodes, matched by name in the OSM station list.
HUBS = {"Sandton": "sandton", "Rosebank": "rosebank", "Johannesburg CBD (Park)": "park",
        "Midrand": "midrand", "Centurion": "centurion", "Pretoria CBD": "pretoria", "Hatfield": "hatfield"}
GROUPS = {
    "health": 'nwr(around:{r},{lat},{lon})[amenity~"^(clinic|hospital|doctors|pharmacy)$"];',
    "schools": 'nwr(around:{r},{lat},{lon})[amenity~"^(school|college|university|kindergarten)$"];',
    "parks_sport": 'nwr(around:{r},{lat},{lon})[leisure~"^(park|sports_centre|fitness_centre|pitch)$"];',
    "shops": 'nwr(around:{r},{lat},{lon})[shop~"^(supermarket|mall|convenience)$"];',
    "food_leisure": 'nwr(around:{r},{lat},{lon})[amenity~"^(restaurant|cafe|bar|pub|cinema|theatre)$"];',
    "transit_stops": 'nwr(around:{r},{lat},{lon})[highway=bus_stop];nwr(around:{r},{lat},{lon})[railway~"^(station|halt)$"];',
}


def overpass(q):
    """POST a query, backing off on busy servers; raises after every endpoint and retry fails."""
    last = None
    for attempt in range(3):
        for url in OVERPASS:
            time.sleep(2 + attempt * 15)
            try:
                r = requests.post(url, data={"data": q}, headers=UA, timeout=120)
                if r.status_code in (429, 502, 503, 504):
                    last = f"{url} HTTP {r.status_code}"
                    print("  overpass busy:", last)
                    continue
                r.raise_for_status()
                return r.json()["elements"]
            except (requests.RequestException, ValueError) as exc:  # ValueError: an HTML error page, not JSON
                last = f"{url} {type(exc).__name__}: {str(exc)[:120]}"
                print("  overpass failed:", last)
    raise RuntimeError(f"overpass unavailable: {last}")


def stations():
    b = GAUTENG_BBOX
    # Stations tagged as Gautrain, plus the stops of any Gautrain route relation (tagging varies).
    q = (f'[out:json][timeout:90];('
         f'nwr[railway=station][network~"Gautrain",i]({b});nwr[railway=station][operator~"Gautrain",i]({b});'
         f'nwr[railway=station][name~"Gautrain",i]({b});'
         f'nwr[public_transport=station][network~"Gautrain",i]({b});)->.a;'
         f'relation[route~"^(train|light_rail|railway)$"][network~"Gautrain",i]({b})->.r;'
         f'node(r.r)[railway~"^(station|stop|halt)$"]->.s;node(r.r)[public_transport~"^(station|stop_position)$"]->.p;'
         f'(.a;.s;.p;);out center tags;')
    rows = []
    for e in overpass(q):
        lat = e.get("lat", e.get("center", {}).get("lat"))
        lon = e.get("lon", e.get("center", {}).get("lon"))
        name = e.get("tags", {}).get("name", "")
        if lat and lon and name:
            rows.append(dict(name=name, lat=lat, lon=lon, osm_id=f"{e['type']}/{e['id']}"))
    df = pd.DataFrame(rows, columns=["name", "lat", "lon", "osm_id"])
    # A route's stop positions repeat per platform: one point per station name (strip 'Gautrain' and 'Station').
    df["name"] = df["name"].str.replace(r"(?i)\bgautrain\b|\bstation\b", "", regex=True).str.strip(" -")
    df = df[df["name"] != ""].groupby("name", as_index=False).agg(lat=("lat", "mean"), lon=("lon", "mean"), osm_id=("osm_id", "first"))
    print(f"{len(df)} Gautrain stations:", ", ".join(sorted(df["name"])) or "none")
    return df


def counts(lat, lon):
    body = "".join(f"({g.format(r=AROUND_M, lat=lat, lon=lon)});out count;" for g in GROUPS.values())
    els = overpass(f"[out:json][timeout:90];{body}")
    totals = [int(e["tags"]["total"]) for e in els if e.get("type") == "count"]
    if len(totals) != len(GROUPS):
        raise ValueError(f"expected {len(GROUPS)} counts, got {len(totals)}")
    return dict(zip(GROUPS, totals))


def main():
    geo = pd.read_csv(GEOCODES)
    geo = geo[geo["status"] == "ok"]
    st_df = stations()
    if st_df.empty:
        print("no Gautrain stations returned; leaving files unchanged")
        return 1
    st_df.to_csv(STATIONS_OUT, index=False)
    hubs = {label: st_df[st_df["name"].str.lower().str.contains(key)] for label, key in HUBS.items()}
    missing = [k for k, v in hubs.items() if v.empty]
    if missing:
        print("hub stations not matched in OSM:", missing)

    cache = pd.read_csv(OUT) if os.path.exists(OUT) else pd.DataFrame(columns=["suburb_key", "computed_at", "rule"])
    fresh_after = datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)
    ok = cache[(cache["rule"] == RULE) & (pd.to_datetime(cache["computed_at"], utc=True, errors="coerce") > fresh_after)]
    todo = geo[~geo["suburb_key"].isin(ok["suburb_key"])]
    print(f"{len(geo)} placed suburbs, {len(todo)} to profile")

    rows = []
    for _, g in todo.iterrows():
        d = [(haversine_km(g.lat, g.lon, s.lat, s.lon), s["name"]) for _, s in st_df.iterrows()]
        near_km, near_name = min(d)
        row = dict(suburb_key=g.suburb_key, nearest_gautrain=near_name, gautrain_km=round(near_km, 1))
        for label, hs in hubs.items():
            row[f"km_{label}"] = round(min(haversine_km(g.lat, g.lon, s.lat, s.lon) for _, s in hs.iterrows()), 1) if not hs.empty else math.nan
        try:
            row.update(counts(g.lat, g.lon))
        except Exception as exc:  # leave the suburb for the next run rather than store a wrong zero
            print(f"{g.suburb_key}: overpass failed ({exc}); skipped")
            continue
        row.update(around_m=AROUND_M, rule=RULE, computed_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        rows.append(row)
        print(f"{g.suburb_key}: {near_name} {near_km:.1f} km | " + " ".join(f"{k}={row[k]}" for k in GROUPS))

    out = pd.concat([ok[~ok["suburb_key"].isin([r["suburb_key"] for r in rows])], pd.DataFrame(rows)], ignore_index=True)
    tmp = OUT + ".tmp"
    out.sort_values("suburb_key").to_csv(tmp, index=False)
    os.replace(tmp, OUT)
    print(f"saved {OUT}: {len(out)} suburbs")
    return 0


if __name__ == "__main__":
    sys.exit(main())
