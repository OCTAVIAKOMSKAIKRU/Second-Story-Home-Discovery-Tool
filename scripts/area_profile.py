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
import json
import math
import os
import re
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
# Public instances listed on the OSM wiki, tried in order. Override with OVERPASS_URL (comma-separated)
# to point at one instance, or a private one. Instances behind bot protection answer with an HTML page;
# the log shows the start of any such answer so the cause is visible.
OVERPASS = [u.strip() for u in os.environ.get("OVERPASS_URL", "").split(",") if u.strip()] or [
    "https://overpass-api.de/api/interpreter", "https://overpass.private.coffee/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter", "https://overpass.kumi.systems/api/interpreter"]
ROUNDS = 2                 # passes over the endpoint list per query
SERVER_TIMEOUT_S = 60      # [timeout:] given to Overpass
CLIENT_TIMEOUT_S = 90      # total time allowed for one answer: server timeout plus room for queueing
MAX_COUNT_FAILURES = 3     # consecutive suburbs whose service counts failed before counts are skipped for this run
# Total time for service counts in one run. A server that answers only now and then resets the failure
# streak, so without this a run could take hours. Suburbs not reached are done on the next run.
COUNTS_BUDGET_S = int(os.environ.get("AREA_COUNTS_BUDGET_S") or 900)  # empty means default
GAUTENG_BBOX = "-26.95,27.30,-25.10,28.95"   # south, west, north, east
UA = {"User-Agent": "second-story-home-discovery/0.3 (area profile; low-rate, cached)"}
NOMINATIM = "https://nominatim.openstreetmap.org/search"
# The ten Gautrain stations, used only when Overpass cannot return them: each is looked up by name in
# Nominatim and kept only if OSM tags it as a station inside Gauteng.
GAUTRAIN = ["Park", "Rosebank", "Sandton", "Marlboro", "Midrand", "Centurion", "Pretoria", "Hatfield",
            "Rhodesfield", "OR Tambo"]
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


class OverpassError(RuntimeError):
    pass


def _describe(r):
    """Status, content type and the first characters of a response, for the log."""
    body = " ".join(r.text[:160].split())
    return f"HTTP {r.status_code} {r.headers.get('Content-Type', '?')}: {body!r}"


class _Answer:
    """A fully read response: status, headers, text and json(), like requests.Response."""

    def __init__(self, status_code, headers, text):
        self.status_code, self.headers, self.text, self.ok = status_code, headers, text, status_code < 400

    def json(self):
        return json.loads(self.text)


def _post(url, q, deadline_s=CLIENT_TIMEOUT_S):
    """POST and read the whole answer within deadline_s in total.

    requests' timeout only bounds the gap between bytes; a server that keeps trickling bytes while a
    query waits can hold a plain request open indefinitely, so the body is read in chunks against a clock.
    """
    start = time.monotonic()
    with requests.post(url, data={"data": q}, headers=UA, timeout=(15, 30), stream=True) as r:
        chunks = []
        for chunk in r.iter_content(chunk_size=65536):
            chunks.append(chunk)
            if time.monotonic() - start > deadline_s:
                raise requests.Timeout(f"no complete answer within {deadline_s} s")
        return _Answer(r.status_code, r.headers, b"".join(chunks).decode(r.encoding or "utf-8", "replace"))


_blocked = set()  # endpoints that answered with a non-Overpass page (bot check, error page): skipped for this run


def overpass(q, rounds=ROUNDS, sleep=None):
    """POST a query to each endpoint in turn; return its elements or raise OverpassError with every reason."""
    sleep = sleep or time.sleep
    reasons = []
    for attempt in range(rounds):
        for url in OVERPASS:
            if url in _blocked:
                continue
            sleep(2 + attempt * 20)
            try:
                r = _post(url, q)
            except requests.RequestException as exc:
                reasons.append(f"{url} {type(exc).__name__}")
                print(f"  overpass {url}: {type(exc).__name__}: {str(exc)[:120]}")
                continue
            try:
                payload = r.json() if r.ok else None
            except ValueError:
                payload = None
            if payload is None or "elements" not in payload:
                reasons.append(f"{url} HTTP {r.status_code}")
                print(f"  overpass {url}: {_describe(r)}")
                if r.status_code not in (429, 502, 503, 504):  # not a busy signal: this endpoint will not answer
                    _blocked.add(url)
                    print(f"  overpass {url}: skipped for the rest of this run")
                continue
            # A query that ran out of time or memory still answers 200 with a 'remark' and partial elements.
            remark = payload.get("remark", "")
            if "error" in remark.lower():
                reasons.append(f"{url} remark")
                print(f"  overpass {url}: server remark: {remark[:160]}")
                continue
            return payload["elements"]
    raise OverpassError("; ".join(reasons[-len(OVERPASS):]))


def _clean(name):
    return re.sub(r"(?i)\bgautrain\b|\bstation\b", "", name).strip(" -")


def stations_from_overpass():
    b = GAUTENG_BBOX
    # One indexed scan for stations in Gauteng, filtered in memory, plus the stops of Gautrain route relations.
    q = (f'[out:json][timeout:{SERVER_TIMEOUT_S}];nwr[railway=station]({b})->.st;'
         f'(nwr.st[network~"Gautrain",i];nwr.st[operator~"Gautrain",i];nwr.st[name~"Gautrain",i];)->.a;'
         f'relation[route][network~"Gautrain",i]({b})->.r;'
         f'(.a;node(r.r)[railway~"^(station|halt)$"];);out center tags;')
    rows = []
    for e in overpass(q, rounds=1):
        lat = e.get("lat", e.get("center", {}).get("lat"))
        lon = e.get("lon", e.get("center", {}).get("lon"))
        name = _clean(e.get("tags", {}).get("name", ""))
        if lat and lon and name:
            rows.append(dict(name=name, lat=lat, lon=lon, osm_id=f"{e['type']}/{e['id']}", source="overpass"))
    return rows


def _in_gauteng(lat, lon):
    s, w, n, e = map(float, GAUTENG_BBOX.split(","))
    return s <= lat <= n and w <= lon <= e


def stations_from_nominatim(get=None, sleep=None):
    """Look up each known Gautrain station by name; keep only OSM railway stations inside Gauteng."""
    get, sleep = get or requests.get, sleep or time.sleep
    rows = []
    for name in GAUTRAIN:
        sleep(1.1)  # Nominatim policy: at most one request per second
        try:
            r = get(NOMINATIM, params={"q": f"{name} Gautrain Station", "format": "jsonv2", "countrycodes": "za",
                                       "limit": 5}, headers=UA, timeout=30)
            r.raise_for_status()
            hits = r.json()
        except (requests.RequestException, ValueError) as exc:
            print(f"  nominatim {name}: {type(exc).__name__}")
            continue
        for h in hits:
            lat, lon = float(h["lat"]), float(h["lon"])
            if h.get("category") in ("railway", "public_transport") and h.get("type") in ("station", "halt") \
                    and _in_gauteng(lat, lon):
                rows.append(dict(name=name, lat=lat, lon=lon, osm_id=f"{h.get('osm_type')}/{h.get('osm_id')}",
                                 source="nominatim"))
                break
        else:
            print(f"  nominatim {name}: no station result")
    return rows


def _one_per_station(rows):
    """A route's stops repeat per platform: one point per station name."""
    df = pd.DataFrame(rows, columns=["name", "lat", "lon", "osm_id", "source"])
    return df[df["name"] != ""].groupby("name", as_index=False).agg(
        lat=("lat", "mean"), lon=("lon", "mean"), osm_id=("osm_id", "first"), source=("source", "first"))


def stations(refresh=False, fetch_overpass=None, fetch_nominatim=None):
    """The Gautrain stations, never a partial set.

    The saved file is used while it holds the whole network (stations rarely move, and every run that
    re-queries them adds load to busy servers); refresh=True asks Overpass again. A lookup that finds fewer
    stations than the network has is rejected: measuring every suburb to the one station that was found
    gives wrong 'nearest station' distances (seen on 13 Dec 2026: Nominatim found only Pretoria).
    """
    fetch_overpass = fetch_overpass or stations_from_overpass
    fetch_nominatim = fetch_nominatim or stations_from_nominatim
    saved = pd.read_csv(STATIONS_OUT) if os.path.exists(STATIONS_OUT) else pd.DataFrame()
    if not refresh and len(saved) >= len(GAUTRAIN):
        print(f"{len(saved)} Gautrain stations from {STATIONS_OUT} (use --refresh-stations to query again)")
        return saved
    for source, fetch in (("overpass", fetch_overpass), ("nominatim", fetch_nominatim)):
        try:
            df = _one_per_station(fetch())
        except OverpassError as exc:
            print(f"stations: {source} unavailable ({exc})")
            continue
        if len(df) >= len(GAUTRAIN):
            print(f"{len(df)} Gautrain stations from {source}:", ", ".join(sorted(df["name"])))
            return df
        print(f"stations: {source} found only {len(df)} of {len(GAUTRAIN)}; not used")
    if len(saved) >= len(GAUTRAIN):
        print(f"stations: using the saved {STATIONS_OUT}")
        return saved
    return pd.DataFrame(columns=["name", "lat", "lon", "osm_id", "source"])


def counts(lat, lon):
    body = "".join(f"({g.format(r=AROUND_M, lat=lat, lon=lon)});out count;" for g in GROUPS.values())
    els = overpass(f"[out:json][timeout:{SERVER_TIMEOUT_S}];{body}", rounds=1)
    totals = [int(e["tags"]["total"]) for e in els if e.get("type") == "count"]
    if len(totals) != len(GROUPS):
        raise ValueError(f"expected {len(GROUPS)} counts, got {len(totals)}")
    return dict(zip(GROUPS, totals))


def profile_row(g, st_df, hubs, counts_fn):
    """Distances always; service counts if counts_fn succeeds, else left empty (unknown, never zero)."""
    d = [(haversine_km(g.lat, g.lon, s.lat, s.lon), s["name"]) for _, s in st_df.iterrows()]
    near_km, near_name = min(d)
    row = dict(suburb_key=g.suburb_key, nearest_gautrain=near_name, gautrain_km=round(near_km, 1))
    for label, hs in hubs.items():
        row[f"km_{label}"] = round(min(haversine_km(g.lat, g.lon, s.lat, s.lon) for _, s in hs.iterrows()), 1) if not hs.empty else math.nan
    ok = False
    if counts_fn is not None:
        try:
            row.update(counts_fn(g.lat, g.lon))
            ok = True
        except (OverpassError, ValueError) as exc:
            print(f"{g.suburb_key}: service counts unavailable ({exc})")
    if not ok:
        row.update({k: math.nan for k in GROUPS})
    row.update(around_m=AROUND_M, rule=RULE, computed_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
    return row, ok


def complete(df):
    """Rows with every service count present: only these count as done for the cache."""
    return df[list(GROUPS)].notna().all(axis=1) if all(k in df for k in GROUPS) else pd.Series(False, index=df.index)


def _save(ok, rows):
    """Write cached rows plus this run's rows (atomic), so an interrupted run keeps what it has done."""
    out = pd.concat([ok[~ok["suburb_key"].isin([r["suburb_key"] for r in rows])], pd.DataFrame(rows)], ignore_index=True)
    tmp = OUT + ".tmp"
    out.sort_values("suburb_key").to_csv(tmp, index=False)
    os.replace(tmp, OUT)
    return out


def main(argv=()):
    geo = pd.read_csv(GEOCODES)
    geo = geo[geo["status"] == "ok"]
    st_df = stations(refresh="--refresh-stations" in argv)
    if st_df.empty:
        print(f"no complete set of {len(GAUTRAIN)} Gautrain stations from Overpass, Nominatim or a saved file; "
              "leaving files unchanged")
        return 1
    st_df.to_csv(STATIONS_OUT, index=False)
    hubs = {label: st_df[st_df["name"].str.lower().str.contains(key)] for label, key in HUBS.items()}
    missing = [k for k, v in hubs.items() if v.empty]
    if missing:
        print("hub stations not matched:", missing)

    cache = pd.read_csv(OUT) if os.path.exists(OUT) else pd.DataFrame(columns=["suburb_key", "computed_at", "rule"])
    fresh_after = datetime.now(timezone.utc) - timedelta(days=MAX_AGE_DAYS)
    ok = cache[(cache["rule"] == RULE) & (pd.to_datetime(cache["computed_at"], utc=True, errors="coerce") > fresh_after)
               & complete(cache)]
    todo = geo[~geo["suburb_key"].isin(ok["suburb_key"])]
    print(f"{len(geo)} placed suburbs, {len(todo)} to profile")

    rows, failures, counts_fn, started = [], 0, counts, time.monotonic()
    for _, g in todo.iterrows():
        if counts_fn and time.monotonic() - started > COUNTS_BUDGET_S:
            print(f"service counts stopped after {COUNTS_BUDGET_S} s; saving distances only for the rest")
            counts_fn = None
        row, got = profile_row(g, st_df, hubs, counts_fn)
        failures = 0 if got else failures + 1
        if counts_fn and failures >= MAX_COUNT_FAILURES:
            print(f"service counts failed for {failures} suburbs in a row; saving distances only for the rest")
            counts_fn = None
        rows.append(row)
        _save(ok, rows)  # after every suburb: Ctrl+C or a crash loses at most the suburb in progress
        print(f"{g.suburb_key}: {row['nearest_gautrain']} {row['gautrain_km']} km | "
              + (" ".join(f"{k}={row[k]}" for k in GROUPS) if got else "services pending"))

    out = _save(ok, rows)
    print(f"saved {OUT}: {len(out)} suburbs, {int(complete(out).sum())} with service counts")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
