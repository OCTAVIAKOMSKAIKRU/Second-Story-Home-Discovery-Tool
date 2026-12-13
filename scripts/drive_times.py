"""Drive times from each placed suburb to each work hub, from a self-hosted OSRM, cached in data/drive_times.csv.

OSRM (Open Source Routing Machine) routes on OpenStreetMap roads. The drive_times workflow builds a Gauteng road
graph from the Geofabrik South Africa extract, starts OSRM on the runner, and runs this script against it. Nothing
calls a public routing server, and the app never routes live: it reads the cached table.

What the numbers are: car travel time and road distance with no traffic (OSRM's car profile, free-flow speeds),
to the hub's Gautrain station. Peak-hour Gauteng is slower; the app says so. Not a promise of a commute.
A suburb whose point is more than MAX_SNAP_M from a road, or whose road distance comes out shorter than the straight
line (impossible), gets no time rather than a wrong one.

Run: OSRM_URL=http://localhost:5000 OSM_EXTRACT=2026-12-13 python scripts/drive_times.py
"""
import os
import sys
from datetime import datetime, timezone

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from logic import area as AR  # noqa: E402
from logic.geo import haversine_km  # noqa: E402

GEOCODES = "data/suburb_geocodes.csv"
OUT = "data/drive_times.csv"
OSRM_URL = os.environ.get("OSRM_URL") or "http://localhost:5000"
MAX_SNAP_M = 1500   # suburb point to the nearest routable road
PROFILE = "OSRM car profile, free-flow (no traffic)"


def table(get, suburbs, hubs):
    """One OSRM table request: suburbs (sources) x hubs (destinations). Returns the parsed JSON."""
    coords = ";".join(f"{lon:.6f},{lat:.6f}" for lat, lon in suburbs + hubs)
    n, m = len(suburbs), len(hubs)
    url = (f"{OSRM_URL}/table/v1/driving/{coords}?sources={';'.join(map(str, range(n)))}"
           f"&destinations={';'.join(map(str, range(n, n + m)))}&annotations=duration,distance")
    r = get(url, timeout=60)
    r.raise_for_status()
    data = r.json()
    if data.get("code") != "Ok":
        raise RuntimeError(f"OSRM answered {data.get('code')}: {data.get('message', '')}")
    return data


def main(get=None, now=None):
    if get is None:
        import requests
        get = requests.get
    now = now or datetime.now(timezone.utc)
    geo = pd.read_csv(GEOCODES)
    geo = geo[(geo["status"] == "ok") & geo["lat"].notna()].reset_index(drop=True)
    stations = AR.load_stations()
    hubs = {h: AR.hub_station(stations, h) for h in AR.HUBS} if stations is not None else {}
    hubs = {h: s for h, s in hubs.items() if s is not None}
    if geo.empty or not hubs:
        print("nothing to route: no placed suburbs or no hub stations; leaving the file unchanged")
        return 1
    names = list(hubs)
    data = table(get, list(zip(geo["lat"], geo["lon"])), [(hubs[h][1], hubs[h][2]) for h in names])
    rows, skipped = [], 0
    for i, g in geo.iterrows():
        row = dict(suburb_key=g["suburb_key"], computed_at=now.strftime("%Y-%m-%dT%H:%M:%SZ"),
                   osm_extract=os.environ.get("OSM_EXTRACT", ""), profile=PROFILE, note="")
        snap = float(data["sources"][i].get("distance") or 0)
        off_road = snap > MAX_SNAP_M
        failed = []
        for j, h in enumerate(names):
            sec, metres = data["durations"][i][j], data["distances"][i][j]
            straight = haversine_km(g["lat"], g["lon"], hubs[h][1], hubs[h][2])
            ok = not off_road and sec is not None and metres is not None and metres / 1000 >= straight * 0.95
            if not ok and not off_road:
                failed.append(h)
            row[f"min_{h}"] = round(sec / 60) if ok else None
            row[f"roadkm_{h}"] = round(metres / 1000, 1) if ok else None
        row["note"] = (f"point is {snap:.0f} m from a road" if off_road else
                       f"no usable route to {', '.join(failed)}" if failed else "")
        skipped += bool(row["note"])
        rows.append(row)
        print(f"{g['suburb_key']}: " + (row["note"] or " · ".join(f"{h} {row[f'min_{h}']} min" for h in names[:3]) + " ..."))
    tmp = OUT + ".tmp"
    pd.DataFrame(rows).to_csv(tmp, index=False)
    os.replace(tmp, OUT)  # atomic
    print(f"saved {OUT}: {len(rows)} suburbs x {len(names)} hubs, {skipped} with a note (no time given)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
