"""Fetch each placed suburb's boundary from OpenStreetMap (Nominatim) and cache it in data/suburb_shapes.geojson.

The map draws these shapes instead of a column on a centre point, so buyers see the area a suburb covers.
A shape is accepted only when it is the suburb itself:
- its OSM name matches the suburb (same spellings as the geocoder: "Wilro Park" = "Wilropark"),
- it is a polygon, not a point, and smaller than MAX_SPAN_KM across (a suburb, not a metro),
- it contains the suburb's geocoded point, or its centre is within NEAR_KM of it.
Suburbs placed on a parent area or from a checked point get no shape: borrowing the parent's outline would mislead.
No shape keeps the column on the map. Same Nominatim policy as the geocoder: 1 request per second, identified, cached.
Shapes are simplified by Nominatim (polygon_threshold) to keep the file small; they are for display, not surveying.
"""
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from geocode_suburbs import _norm, variants  # noqa: E402
from logic.geo import haversine_km  # noqa: E402

GEOCODES = "data/suburb_geocodes.csv"
SHAPES = "data/suburb_shapes.geojson"
NOMINATIM = "https://nominatim.openstreetmap.org/search"
USER_AGENT = "second-story-home-discovery/0.4 (github-actions suburb shapes)"
RULE = "shape-v2"  # v2: records why a suburb has no outline (note); refetches v1 rows once
SIMPLIFY_DEG = 0.0002   # ~20 m: Nominatim drops detail finer than this
MAX_SPAN_KM = 15
NEAR_KM = 1.5
RETRY_NONE_DAYS = 30    # a suburb OSM has no outline for is asked again after this
SOURCE = "OpenStreetMap contributors (ODbL), via Nominatim"


def _now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _rings(geom):
    """Outer rings of a Polygon or MultiPolygon, as lists of [lon, lat]."""
    if geom.get("type") == "Polygon":
        return [geom["coordinates"][0]]
    if geom.get("type") == "MultiPolygon":
        return [p[0] for p in geom["coordinates"]]
    return []


def inside(lon, lat, ring):
    """Ray casting: is the point inside the ring?"""
    hit = False
    for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
        if (y1 > lat) != (y2 > lat) and lon < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            hit = not hit
    return hit


def span_km(rings):
    xs = [p[0] for r in rings for p in r]
    ys = [p[1] for r in rings for p in r]
    return haversine_km(min(ys), min(xs), max(ys), max(xs))


def pick(results, names, lat, lon):
    """The result that is this suburb's outline, else None."""
    wanted = {_norm(n) for n in names}
    for r in results or []:
        rings = _rings(r.get("geojson") or {})
        if not rings or _norm(r.get("name", "")) not in wanted or span_km(rings) > MAX_SPAN_KM:
            continue
        near = haversine_km(lat, lon, float(r["lat"]), float(r["lon"])) <= NEAR_KM
        if near or any(inside(lon, lat, ring) for ring in rings):
            return r
    return None


def why_not(results, names, lat, lon):
    """Why no result was accepted, one short phrase per candidate, for the log and the cache's note."""
    if not results:
        return "no results"
    wanted, out = {_norm(n) for n in names}, []
    for r in results[:3]:
        name, kind = r.get("name", ""), (r.get("geojson") or {}).get("type", "no geometry")
        rings = _rings(r.get("geojson") or {})
        if _norm(name) not in wanted:
            reason = "other name"
        elif not rings:
            reason = f"only a {kind.lower()}"
        elif span_km(rings) > MAX_SPAN_KM:
            reason = f"too large ({span_km(rings):.0f} km)"
        else:
            reason = "does not contain the point"
        out.append(f"{name or '?'} [{r.get('category', r.get('class', ''))}/{r.get('type', '')}]: {reason}")
    return "; ".join(out)


def _round(geom):
    def rnd(x):
        return [rnd(v) for v in x] if isinstance(x, list) else round(x, 5)
    return dict(type=geom["type"], coordinates=rnd(geom["coordinates"]))


def fetch(get, q):
    r = get(NOMINATIM, params=dict(q=q, countrycodes="za", format="jsonv2", polygon_geojson=1,
                                   polygon_threshold=SIMPLIFY_DEG, limit=5),
            headers={"User-Agent": USER_AGENT}, timeout=20)
    r.raise_for_status()
    return r.json()


def due(feature, now):
    """Is this cached feature to be fetched again?"""
    p = feature["properties"]
    if p.get("rule") != RULE or p.get("status") == "error":
        return True
    if p.get("status") == "none":
        when = pd.to_datetime(p.get("fetched_at"), utc=True, errors="coerce")
        return pd.isna(when) or when < now - timedelta(days=RETRY_NONE_DAYS)
    return False


def load(path=SHAPES):
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        return {ft["properties"]["suburb_key"]: ft for ft in json.load(f)["features"]}


def save(features, path=SHAPES):
    fc = dict(type="FeatureCollection", source=SOURCE, features=[features[k] for k in sorted(features)])
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(fc, f, separators=(",", ":"))
    os.replace(tmp, path)  # atomic


def main(get=None, sleep=None, now=None):
    if get is None:
        import requests
        get = requests.get
    sleep = sleep or time.sleep
    now = now or datetime.now(timezone.utc)
    geo = pd.read_csv(GEOCODES)
    geo = geo[(geo["status"] == "ok") & geo["precision"].fillna("suburb").isin(["suburb", ""])]
    features = {k: v for k, v in load().items() if k in set(geo["suburb_key"])}  # un-placed suburbs drop out
    todo = [r for r in geo.itertuples() if r.suburb_key not in features or due(features[r.suburb_key], now)]
    print(f"{len(geo)} suburbs placed by name, {len(todo)} to fetch")
    first = True
    for r in todo:
        names = variants(r.suburb)
        hit, err, reasons = None, "", []
        try:
            for name in names:
                for q in (f"{name}, {r.town}, {r.province}", f"{name}, {r.province}"):
                    if not first:
                        sleep(1.1)  # Nominatim usage policy: at most one request per second
                    first = False
                    results = fetch(get, q)
                    hit = pick(results, names, r.lat, r.lon)
                    if hit:
                        break
                    reasons.append(f"{q!r}: {why_not(results, names, r.lat, r.lon)}")
                if hit:
                    break
        except Exception as e:  # network or server: record and retry next run, never guess a shape
            err = f"{type(e).__name__}: {str(e)[:100]}"
        status = "ok" if hit else ("error" if err else "none")
        props = dict(suburb_key=r.suburb_key, suburb=r.suburb, status=status, rule=RULE, fetched_at=_now(),
                     osm_id=f"{hit.get('osm_type')}/{hit.get('osm_id')}" if hit else "",
                     note=err or ("" if hit else " | ".join(reasons)[:400]))
        features[r.suburb_key] = dict(type="Feature", properties=props, geometry=_round(hit["geojson"]) if hit else None)
        print(f"{r.suburb_key}: {status} {props['note']}".rstrip())
        save(features)  # after each suburb, so an interrupted run keeps what it fetched
    if not todo:
        save(features)
    got = sum(1 for f in features.values() if f["properties"]["status"] == "ok")
    print(f"saved {SHAPES}: {len(features)} suburbs, {got} with a shape")
    return 0


if __name__ == "__main__":
    sys.exit(main())
