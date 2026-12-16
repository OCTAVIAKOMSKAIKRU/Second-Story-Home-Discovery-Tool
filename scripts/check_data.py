"""Check the committed data files before anything is committed or served.

Each rule here exists because its failure happened, or nearly happened:
- merge conflict markers committed into area_profile.csv (13 Dec 2026), so every suburb appeared twice;
- a partial Gautrain station set (1 of 10) used for distances (13 Dec 2026);
- keys that must be unique, coordinates that must be in Gauteng, timestamps that must parse and not be in the future.

Run: python scripts/check_data.py [data_dir]. Prints every problem and exits 1 if there is any.
The workflows run it before committing data, and tests/test_data_files.py runs it on every push.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from logic.geo import haversine_km  # noqa: E402

GAUTENG = dict(lat=(-27.0, -25.0), lon=(27.0, 29.2))  # generous box; outside it is a swap or a wrong match
STATIONS_EXPECTED = 10
MARKERS = ("<<<<<<< ", "=======", ">>>>>>> ")
UNIQUE = {  # file -> column that identifies a row
    "area_profile.csv": "suburb_key", "suburb_geocodes.csv": "suburb_key", "suburb_overrides.csv": "suburb_key",
    "listing_history.csv": "listing_id", "gautrain_stations.csv": "name", "property24_listings.csv": "URL",
    "drive_times.csv": "suburb_key", "rent_listings.csv": "listing_id",
}
TIMESTAMPS = {
    "area_profile.csv": ["computed_at"], "suburb_geocodes.csv": ["geocoded_at"],
    "listing_history.csv": ["first_seen", "last_seen", "Scraped_At"], "property24_listings.csv": ["Scraped_At"],
    "drive_times.csv": ["computed_at"], "rent_listings.csv": ["first_seen", "last_seen"],
}
DISTANCE_TOLERANCE_KM = 0.2  # area_profile rounds to 0.1 km


def _in_gauteng(lat, lon):
    return GAUTENG["lat"][0] <= lat <= GAUTENG["lat"][1] and GAUTENG["lon"][0] <= lon <= GAUTENG["lon"][1]


def _markers(path):
    with open(path, encoding="utf-8") as f:
        return [i for i, line in enumerate(f, 1) if line.startswith(MARKERS)]


def _coords(name, df, out, where=None):
    rows = df if where is None else df[where]
    for _, r in rows.iterrows():
        if pd.isna(r["lat"]) or pd.isna(r["lon"]) or not _in_gauteng(float(r["lat"]), float(r["lon"])):
            key = r.get("suburb_key", r.get("name"))
            out.append(f"{name}: {key} has coordinates outside Gauteng or missing ({r['lat']}, {r['lon']})")


def problems(data_dir="data", now=None):
    """Every problem found, as plain sentences. An empty list means the data is fit to commit."""
    now = now or datetime.now(timezone.utc)
    out, frames = [], {}
    for name in sorted(os.listdir(data_dir)):
        if not name.endswith(".csv"):
            continue
        path = os.path.join(data_dir, name)
        lines = _markers(path)
        if lines:
            out.append(f"{name}: merge conflict markers on lines {lines[:5]}; resolve the merge, do not commit markers")
            continue
        try:
            frames[name] = pd.read_csv(path)
        except Exception as e:  # unreadable is a problem to report, not a crash
            out.append(f"{name}: cannot be read ({type(e).__name__}: {e})")

    for name, col in UNIQUE.items():
        df = frames.get(name)
        if df is None or col not in df:
            continue
        dups = df.loc[df[col].duplicated(keep=False) & df[col].notna(), col].unique()
        if len(dups):
            out.append(f"{name}: {len(dups)} duplicated {col} value(s), e.g. {list(dups[:3])}")

    for name, cols in TIMESTAMPS.items():
        df = frames.get(name)
        for col in cols if df is not None else []:
            if col not in df:
                continue
            raw = df[col].dropna()
            ts = pd.to_datetime(raw, utc=True, errors="coerce", format="ISO8601")
            if ts.isna().any():
                out.append(f"{name}: {int(ts.isna().sum())} {col} value(s) are not timestamps, e.g. {raw[ts.isna()].iloc[0]!r}")
            future = ts > pd.Timestamp(now + timedelta(days=1))
            if future.any():
                out.append(f"{name}: {int(future.sum())} {col} value(s) are in the future, e.g. {raw[future].iloc[0]}")

    hist = frames.get("listing_history.csv")
    if hist is not None and {"first_seen", "last_seen"} <= set(hist):
        f, l = (pd.to_datetime(hist[c], utc=True, errors="coerce", format="ISO8601") for c in ("first_seen", "last_seen"))
        bad = (l < f).sum()
        if bad:
            out.append(f"listing_history.csv: {bad} listing(s) last seen before they were first seen")
    if hist is not None and "Price" in hist and (pd.to_numeric(hist["Price"], errors="coerce") < 0).any():
        out.append("listing_history.csv: negative prices")

    geo = frames.get("suburb_geocodes.csv")
    if geo is not None:
        unknown = set(geo["status"].dropna()) - {"ok", "not_found", "error"}
        if unknown:
            out.append(f"suburb_geocodes.csv: unknown status values {sorted(unknown)}")
        _coords("suburb_geocodes.csv", geo, out, where=geo["status"] == "ok")

    ovr = frames.get("suburb_overrides.csv")
    if ovr is not None:
        filled = ovr["lat"].notna() | ovr["lon"].notna()
        _coords("suburb_overrides.csv", ovr, out, where=filled)
        for _, r in ovr[filled].iterrows():
            if pd.isna(r.get("source")) or pd.isna(r.get("checked_by")):
                out.append(f"suburb_overrides.csv: {r['suburb_key']} has a point but no source or checker")

    st = frames.get("gautrain_stations.csv")
    if st is not None:
        if len(st) != STATIONS_EXPECTED:
            out.append(f"gautrain_stations.csv: {len(st)} stations, expected {STATIONS_EXPECTED} (a partial set skews every distance)")
        _coords("gautrain_stations.csv", st, out)

    area = frames.get("area_profile.csv")
    if area is not None and st is not None and geo is not None and len(st) == STATIONS_EXPECTED:
        placed = geo[geo["status"] == "ok"].set_index("suburb_key")
        for _, r in area.dropna(subset=["gautrain_km"]).iterrows():
            if r["suburb_key"] not in placed.index:
                continue  # suburb since un-placed; the next area run drops it
            g = placed.loc[r["suburb_key"]]
            nearest = min(haversine_km(g["lat"], g["lon"], s["lat"], s["lon"]) for _, s in st.iterrows())
            if abs(nearest - r["gautrain_km"]) > DISTANCE_TOLERANCE_KM:
                out.append(f"area_profile.csv: {r['suburb_key']} says {r['gautrain_km']} km to the nearest station, "
                           f"the stations file gives {nearest:.1f} km (stale or measured to a partial station set)")
    drive = frames.get("drive_times.csv")
    if drive is not None:
        for col in [c for c in drive.columns if c.startswith("min_")]:
            bad = drive[col].notna() & ~drive[col].between(1, 300)
            if bad.any():
                out.append(f"drive_times.csv: {int(bad.sum())} {col} value(s) outside 1-300 minutes")
            hub, road = col[4:], f"roadkm_{col[4:]}"
            if area is not None and road in drive and f"km_{hub}" in area:
                j = drive[["suburb_key", road]].merge(area[["suburb_key", f"km_{hub}"]], on="suburb_key").dropna()
                short = j[j[road] < j[f"km_{hub}"] * 0.95 - 0.3]
                if len(short):
                    out.append(f"drive_times.csv: {len(short)} road distance(s) to {hub} shorter than the straight line, "
                               f"e.g. {short['suburb_key'].iloc[0]}")
    out += _shape_problems(data_dir, geo, now)
    out += _ledger_problems(data_dir, now)
    return out


def _ledger_problems(data_dir, now):
    """data/scrape_runs.jsonl (scraper/ledger.py): readable lines, unique run ids, sane times, and any run
    that saved data must balance. A run that was rejected may be unbalanced: that is why it was rejected."""
    path = os.path.join(data_dir, "scrape_runs.jsonl")
    if not os.path.exists(path):
        return []
    out, seen = [], set()
    with open(path, encoding="utf-8") as f:
        for n, line in enumerate(f, 1):
            if not line.strip():
                continue
            try:
                r = json.loads(line)
            except ValueError:
                out.append(f"scrape_runs.jsonl: line {n} is not JSON")
                continue
            rid = r.get("run_id")
            if rid in seen:
                out.append(f"scrape_runs.jsonl: run_id {rid} appears twice")
            seen.add(rid)
            ts = pd.to_datetime(r.get("started_at"), utc=True, errors="coerce")
            if pd.isna(ts) or ts > pd.Timestamp(now + timedelta(days=1)):
                out.append(f"scrape_runs.jsonl: line {n} started_at {r.get('started_at')!r} is not a past timestamp")
            if r.get("outcome") not in ("saved", "rejected", "error"):
                out.append(f"scrape_runs.jsonl: line {n} outcome {r.get('outcome')!r} unknown")
            if r.get("outcome") == "saved" and not r.get("balanced"):
                out.append(f"scrape_runs.jsonl: run {rid} saved data but its ledger does not balance")
    return out


def _shape_problems(data_dir, geo, now):
    """data/suburb_shapes.geojson: readable, one feature per suburb, outlines in Gauteng around their suburb."""
    path = os.path.join(data_dir, "suburb_shapes.geojson")
    if not os.path.exists(path):
        return []
    name = "suburb_shapes.geojson"
    try:
        with open(path, encoding="utf-8") as f:
            feats = json.load(f)["features"]
    except Exception as e:
        return [f"{name}: cannot be read ({type(e).__name__}: {e})"]
    out, seen = [], set()
    points = geo[geo["status"] == "ok"].set_index("suburb_key") if geo is not None else None
    for ft in feats:
        p, g = ft.get("properties", {}), ft.get("geometry")
        key = p.get("suburb_key")
        if key in seen:
            out.append(f"{name}: duplicated suburb_key {key}")
        seen.add(key)
        when = pd.to_datetime(p.get("fetched_at"), utc=True, errors="coerce", format="ISO8601")
        if pd.isna(when) or when > pd.Timestamp(now + timedelta(days=1)):
            out.append(f"{name}: {key} has a bad fetched_at {p.get('fetched_at')!r}")
        if p.get("status") != "ok":
            continue
        if not g or g.get("type") not in ("Polygon", "MultiPolygon"):
            out.append(f"{name}: {key} is marked ok but has no polygon")
            continue
        rings = [g["coordinates"][0]] if g["type"] == "Polygon" else [q[0] for q in g["coordinates"]]
        pts = [pt for r in rings for pt in r]
        if not all(_in_gauteng(lat, lon) for lon, lat in pts):
            out.append(f"{name}: {key} outline leaves Gauteng (lon/lat order?)")
        elif points is not None and key in points.index:
            lat, lon = points.loc[key, ["lat", "lon"]]
            xs, ys = [q[0] for q in pts], [q[1] for q in pts]
            if not (min(xs) - 0.02 <= lon <= max(xs) + 0.02 and min(ys) - 0.02 <= lat <= max(ys) + 0.02):
                out.append(f"{name}: {key} outline is nowhere near its geocoded point (wrong suburb?)")
    return out


def main(argv=()):
    data_dir = argv[0] if argv else "data"
    found = problems(data_dir)
    for p in found:
        print(f"DATA PROBLEM: {p}")
    print(f"checked {data_dir}: {len(found)} problem(s)")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
