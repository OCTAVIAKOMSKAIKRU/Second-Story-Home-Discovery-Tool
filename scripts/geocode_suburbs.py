"""Geocode each listing suburb once and cache it in data/suburb_geocodes.csv.

Runs in GitHub Actions (this needs network access to OpenStreetMap Nominatim).
Respects the Nominatim usage policy: one request per second, an identifying
User-Agent, results cached so each suburb is only ever looked up once.
Coordinates are suburb centres, not listing addresses. Only OpenStreetMap *place*
results are accepted (suburb, neighbourhood, town...); a road, school or shop with the
suburb's name is rejected, because "near the suburb" is not the suburb.
"""
import os
import re
import sys
from datetime import datetime, timezone

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from logic.geo import haversine_km  # noqa: E402
from logic.location import parse_location  # noqa: E402

LISTINGS = "data/property24_listings.csv"
HISTORY = "data/listing_history.csv"  # every listing ever seen; preferred when present
CACHE = "data/suburb_geocodes.csv"
# Points a person checked on a map for suburbs OpenStreetMap does not have. Used before Nominatim.
OVERRIDES = "data/suburb_overrides.csv"
OVERRIDE_COLUMNS = ["suburb_key", "suburb", "lat", "lon", "source", "checked_by", "checked_on"]
GAUTENG = dict(lat=(-27.0, -25.0), lon=(27.0, 29.2))  # generous box; a point outside it is a typo
COLUMNS = ["suburb_key", "suburb", "town", "province", "lat", "lon", "match", "osm_type", "precision", "rule", "status",
           "geocoded_at"]
# Rule v2 (2026-12-13): "residential" results were estates or roads named like the suburb, so only
# settlement types count, and the result's address must name the expected town.
# Rule v3 (2026-12-13): portal towns such as Roodepoort and Randburg are not municipalities, and OSM
# often files their suburbs under the metro ("City of Johannesburg"), so v2 rejected Fleurhof and others.
# The address may now name the town OR the metro that contains it. v2 'ok' rows stay valid.
# Checked points (data/suburb_overrides.csv) are stored with rule "override" and precision "checked".
# Rule v4 (2026-12-13): 22 suburbs were still not found.
#  - The result's own name must match the suburb (spaces and case ignored), so a fuzzy hit on the town is refused
#    and "Wilro Park" also matches OSM's "Wilropark".
#  - Portal towns cross council lines (Tshepisong is listed under Krugersdorp but lies in Johannesburg), so a
#    result is also in the right area when it is within NEAR_KM of suburbs already placed for that town.
#  - An estate ("... Estate") may match a named residential area, because the estate is the place.
#  - "X North/South/East/West/Central" not in OSM falls back to X, recorded as precision "parent area".
#  - Lookup errors are recorded as status "error", not "not_found"; both are retried on the next run.
RULE = "place-v4"
KEEP_RULES = {"place-v2", "place-v3", "place-v4", "override"}
METRO = {
    "roodepoort": "city of johannesburg", "randburg": "city of johannesburg", "johannesburg": "city of johannesburg",
    "sandton": "city of johannesburg", "soweto": "city of johannesburg", "midrand": "city of johannesburg",
    "centurion": "city of tshwane", "pretoria": "city of tshwane",
    "krugersdorp": "mogale city", "germiston": "ekurhuleni", "boksburg": "ekurhuleni", "benoni": "ekurhuleni",
    "kempton park": "ekurhuleni", "alberton": "ekurhuleni",
}
PLACE_TYPES = {"suburb", "neighbourhood", "quarter", "city_district", "town", "village", "hamlet", "city"}
ESTATE_TYPES = {"residential", "estate"}
NEAR_KM = 15
DIRECTIONS = re.compile(r"\s+(north|south|east|west|central|extension|ext)$", re.I)


def _norm(name):
    return re.sub(r"[^a-z0-9]", "", str(name).lower())


def variants(suburb):
    """Names to try, most literal first: as listed, compound joined or split at 'park', 'AH' dropped."""
    name = suburb[:-3] if suburb.endswith(" Ah") else suburb  # "AH" = agricultural holdings
    out = [name]
    joined = re.sub(r"\s+(park|dal|rand|rif|hof|kloof|ville)$", lambda m: m.group(1).lower(), name, flags=re.I)
    split = re.sub(r"(?<=[a-z])(park)$", r" \1", name, flags=re.I)
    for v in (joined, split):
        if v not in out:
            out.append(v)
    return out


def _hit_name(hit):
    return hit.raw.get("name") or hit.address.split(",")[0]


def _place(results, town, names, near=None, estate=False):
    """First result that is the named place in the expected area, else None.

    names: acceptable spellings; near: (lat, lon) of suburbs already placed in this town, or None."""
    wanted = {_norm(n) for n in names}
    areas = {town.lower()} | ({METRO[town.lower()]} if town.lower() in METRO else set())
    types = PLACE_TYPES | (ESTATE_TYPES if estate else set())
    for hit in results or []:
        if _norm(_hit_name(hit)) not in wanted or hit.raw.get("addresstype") not in types:
            continue
        in_area = any(a in hit.address.lower() for a in areas)
        if not in_area and near is not None:
            in_area = haversine_km(hit.latitude, hit.longitude, *near) <= NEAR_KM
        if in_area:
            return hit
    return None


def _why(results):
    """Short reason a lookup found nothing usable, for the log."""
    if not results:
        return "no results"
    return "; ".join(f"{_hit_name(h)} [{h.raw.get('addresstype')}] {h.address[:70]}" for h in results[:3])


def locate(row, geocode, near=None):
    """(hit, precision, note) for one suburb. Raises on lookup errors so they are not mistaken for 'not found'."""
    estate = "estate" in row.suburb.lower()
    attempts = [(variants(row.suburb), "suburb")]
    parent = DIRECTIONS.sub("", row.suburb)
    if parent != row.suburb:
        attempts.append((variants(parent), "parent area"))
    seen = []
    for names, precision in attempts:
        for name in names:
            for q in (f"{name}, {row.town}, {row.province}", f"{name}, {row.province}"):
                results = geocode(q, country_codes="za", exactly_one=False, limit=5)
                hit = _place(results, row.town, names, near, estate)
                if hit:
                    return hit, precision, q
                seen.append(f"{q!r}: {_why(results)}")
    return None, "", " | ".join(seen[-2:])


def town_centres(cache):
    """Mean position of suburbs already placed in each town: the 'right area' check for towns that cross councils."""
    ok = cache[(cache["status"] == "ok") & cache["lat"].notna()]
    return {t: (g["lat"].mean(), g["lon"].mean()) for t, g in ok.groupby(ok["town"].str.lower())}


def overrides(path=OVERRIDES):
    """Checked points keyed by suburb_key. A row counts only with a point inside Gauteng, a source and a checker."""
    if not os.path.exists(path):
        return {}
    out = {}
    for _, o in pd.read_csv(path, dtype=str).fillna("").iterrows():
        if not (o["lat"] or o["lon"]):
            continue  # still to be checked
        try:
            lat, lon = float(o["lat"]), float(o["lon"])
        except ValueError:
            print(f"{o['suburb_key']}: override ignored, lat/lon are not numbers")
            continue
        if not (GAUTENG["lat"][0] <= lat <= GAUTENG["lat"][1] and GAUTENG["lon"][0] <= lon <= GAUTENG["lon"][1]):
            print(f"{o['suburb_key']}: override ignored, {lat}, {lon} is outside Gauteng (lat and lon swapped?)")
            continue
        if not (o["source"].strip() and o["checked_by"].strip()):
            print(f"{o['suburb_key']}: override ignored, it needs a source and who checked it")
            continue
        out[o["suburb_key"]] = dict(lat=round(lat, 6), lon=round(lon, 6),
                                    match=f"checked by {o['checked_by'].strip()}: {o['source'].strip()}")
    return out


def main(geocode=None):
    listings = pd.read_csv(HISTORY if os.path.exists(HISTORY) else LISTINGS)
    locs = [parse_location(u) for u in listings["URL"]]
    wanted = pd.DataFrame([l for l in locs if l]).drop_duplicates("suburb_key")
    cache = pd.read_csv(CACHE) if os.path.exists(CACHE) else pd.DataFrame(columns=COLUMNS)
    for col in ("rule", "precision"):
        if col not in cache:
            cache[col] = ""
    cache = cache[cache["rule"].isin(KEEP_RULES)]  # rows made under an older rule are redone
    checked = overrides()
    cache = cache[~((cache["rule"] == "override") & ~cache["suburb_key"].isin(checked))]  # override removed: look up again
    done = set(cache.loc[cache["status"] == "ok", "suburb_key"])
    rows = [dict(suburb_key=r.suburb_key, suburb=r.suburb, town=r.town, province=r.province, osm_type="",
                 precision="checked", rule="override", status="ok", **checked[r.suburb_key],
                 geocoded_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
            for r in wanted.itertuples() if r.suburb_key in checked]
    for x in rows:
        print(f"{x['suburb_key']}: ok (checked point) {x['match']}")
    todo = wanted[~wanted["suburb_key"].isin(done | set(checked))]
    print(f"{len(wanted)} suburbs in listings, {len(rows)} from checked points, {len(todo)} to geocode")

    if geocode is None:
        from geopy.extra.rate_limiter import RateLimiter
        from geopy.geocoders import Nominatim
        geocode = RateLimiter(
            Nominatim(user_agent="second-story-home-discovery/0.4 (github-actions batch geocoder)", timeout=15).geocode,
            min_delay_seconds=1.1, max_retries=2, swallow_exceptions=False,
        )
    centres = town_centres(cache)
    for _, r in todo.iterrows():
        try:
            hit, precision, note = locate(r, geocode, centres.get(r.town.lower()))
            status = "ok" if hit else "not_found"
        except Exception as e:  # network, rate limit or server error: try again next run
            hit, precision, note, status = None, "", f"{type(e).__name__}: {str(e)[:120]}", "error"
        rows.append(dict(
            suburb_key=r.suburb_key, suburb=r.suburb, town=r.town, province=r.province,
            lat=round(hit.latitude, 6) if hit else None, lon=round(hit.longitude, 6) if hit else None,
            match=hit.address if hit else "", osm_type=hit.raw.get("addresstype", "") if hit else "",
            precision=precision, rule=RULE, status=status,
            geocoded_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        ))
        label = f"ok ({precision}) via {note}" if hit else f"{status}: {note}"
        print(f"{r.suburb_key}: {label}")

    out = pd.concat([cache[~cache["suburb_key"].isin([x["suburb_key"] for x in rows])], pd.DataFrame(rows)], ignore_index=True)
    out.loc[(out["status"] == "ok") & (out["precision"].isna() | (out["precision"] == "")), "precision"] = "suburb"
    tmp = CACHE + ".tmp"
    out[COLUMNS].sort_values("suburb_key").to_csv(tmp, index=False)
    os.replace(tmp, CACHE)  # atomic: an interrupted run never leaves a half-written cache
    print(f"cache now {len(out)} suburbs, {(out['status'] == 'ok').sum()} with coordinates, "
          f"{(out['status'] == 'error').sum()} lookup errors (retried next run)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
