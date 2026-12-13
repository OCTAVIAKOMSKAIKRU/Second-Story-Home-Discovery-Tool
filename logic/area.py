"""What is around a suburb: commute distances and everyday services (built by scripts/area_profile.py).

Figures are observations from OpenStreetMap, never scores we invent: straight-line distances to
Gautrain stations at the main job hubs, and counts of mapped places within 2 km. Comparisons are
against the other suburbs in the data ('more than most'), not against a national standard.
"""
import json
import os

import pandas as pd

AREA_FILE = "data/area_profile.csv"
STATIONS_FILE = "data/gautrain_stations.csv"
SHAPES_FILE = "data/suburb_shapes.geojson"  # scripts/suburb_shapes.py
DRIVE_FILE = "data/drive_times.csv"  # scripts/drive_times.py (OSRM, free-flow)
HUBS = ["Sandton", "Rosebank", "Johannesburg CBD (Park)", "Midrand", "Centurion", "Pretoria CBD", "Hatfield"]
SERVICES = {  # column -> plain label
    "health": "Clinics, doctors, pharmacies",
    "schools": "Schools and colleges",
    "parks_sport": "Parks and sport",
    "shops": "Supermarkets and shops",
    "food_leisure": "Restaurants, cafés, cinemas",
    "transit_stops": "Bus and train stops",
}
REMOTE = "Remote or not decided"


def load_profile(path=AREA_FILE, drive_path=DRIVE_FILE):
    """Area profile per suburb, with drive times (min_<hub>, roadkm_<hub>, drive_note) joined on when built."""
    prof = pd.read_csv(path) if os.path.exists(path) else None
    if not os.path.exists(drive_path):
        return prof
    drive = pd.read_csv(drive_path)
    keep = ["suburb_key"] + [c for c in drive.columns if c.startswith(("min_", "roadkm_"))]
    drive = drive[keep].assign(drive_note=drive.get("note"))
    return drive if prof is None else prof.merge(drive, on="suburb_key", how="left")


def drive_text(row, hub):
    """' · 18 min drive' when OSRM gave a time for this hub, else ''."""
    v = row.get(f"min_{hub}") if hasattr(row, "get") else None
    return f" · {int(v)} min drive" if v is not None and pd.notna(v) else ""


def load_stations(path=STATIONS_FILE):
    return pd.read_csv(path)[["name", "lat", "lon"]] if os.path.exists(path) else None


def load_shapes(path=SHAPES_FILE):
    """suburb_key -> list of outer rings ([[lon, lat], ...]) for suburbs with an OSM outline; {} when none."""
    if not os.path.exists(path):
        return {}
    with open(path, encoding="utf-8") as f:
        fc = json.load(f)
    out = {}
    for ft in fc.get("features", []):
        g = ft.get("geometry") or {}
        if ft.get("properties", {}).get("status") != "ok":
            continue
        rings = [g["coordinates"][0]] if g.get("type") == "Polygon" else \
            [p[0] for p in g["coordinates"]] if g.get("type") == "MultiPolygon" else []
        if rings:
            out[ft["properties"]["suburb_key"]] = rings
    return out


# Hub label -> the word that names its Gautrain station in data/gautrain_stations.csv.
HUB_STATION = {"Sandton": "sandton", "Rosebank": "rosebank", "Johannesburg CBD (Park)": "park", "Midrand": "midrand",
               "Centurion": "centurion", "Pretoria CBD": "pretoria", "Hatfield": "hatfield"}


def hub_station(stations, hub):
    """The (name, lat, lon) of a work hub's Gautrain station, or None."""
    if stations is None or hub not in HUB_STATION:
        return None
    hit = stations[stations["name"].str.lower().str.contains(HUB_STATION[hub])]
    return None if hit.empty else tuple(hit.iloc[0][["name", "lat", "lon"]])


def attach(areas, profile):
    """Suburb summary plus profile columns (NaN where a suburb has not been profiled yet)."""
    if profile is None or areas is None:
        return areas
    cols = [c for c in profile.columns if c not in ("rule", "computed_at")]
    return areas.merge(profile[cols], on="suburb_key", how="left")


def hub_col(hub):
    return None if hub in (None, REMOTE) else f"km_{hub}"


def relative(areas, col, value):
    """'more than most' / 'about average' / 'fewer than most' against the profiled suburbs."""
    vals = areas[col].dropna()
    if pd.isna(value) or len(vals) < 5:
        return ""
    share = (vals < value).mean()
    return "more than most" if share >= 0.66 else "fewer than most" if share <= 0.33 else "about average"


def best_for(areas, hub=None):
    """Suburbs with homes in budget, closest to the buyer's work hub first (or most homes in budget)."""
    fit = areas[areas["within_budget"] > 0].copy()
    col = hub_col(hub)
    if col and col in fit:
        return fit.sort_values([col, "within_budget"], ascending=[True, False], na_position="last")
    return fit.sort_values(["within_budget", "listings"], ascending=False)
