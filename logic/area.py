"""What is around a suburb: commute distances and everyday services (built by scripts/area_profile.py).

Figures are observations from OpenStreetMap, never scores we invent: straight-line distances to
Gautrain stations at the main job hubs, and counts of mapped places within 2 km. Comparisons are
against the other suburbs in the data ('more than most'), not against a national standard.
"""
import os

import pandas as pd

AREA_FILE = "data/area_profile.csv"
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


def load_profile(path=AREA_FILE):
    return pd.read_csv(path) if os.path.exists(path) else None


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
