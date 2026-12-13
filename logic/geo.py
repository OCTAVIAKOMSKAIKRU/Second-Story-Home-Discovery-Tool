"""Distance and neighbourhood helpers on suburb centres."""
from math import asin, cos, radians, sin, sqrt

EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat1, lon1, lat2, lon2):
    p1, p2 = radians(lat1), radians(lat2)
    dp, dl = p2 - p1, radians(lon2 - lon1)
    a = sin(dp / 2) ** 2 + cos(p1) * cos(p2) * sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * asin(sqrt(a))


def neighbours(suburbs, key, radius_km):
    """Suburbs (a DataFrame with suburb_key, lat, lon) within radius_km of `key`, nearest first, excluding it."""
    centre = suburbs.loc[suburbs["suburb_key"] == key]
    if centre.empty or centre[["lat", "lon"]].isna().any(axis=None):
        return suburbs.iloc[0:0].assign(distance_km=[])
    lat, lon = float(centre["lat"].iloc[0]), float(centre["lon"].iloc[0])
    out = suburbs[(suburbs["suburb_key"] != key) & suburbs["lat"].notna()].copy()
    out["distance_km"] = [round(haversine_km(lat, lon, a, b), 2) for a, b in zip(out["lat"], out["lon"])]
    return out[out["distance_km"] <= radius_km].sort_values("distance_km")
