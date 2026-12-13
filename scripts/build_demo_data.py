"""Write demo/data.js: a frozen, labelled snapshot for the standalone demo (demo/index.html).

Only listings seen for sale within RECENT_DAYS go in, with no links and no agent names: the demo
is a walkthrough, and a frozen copy must never send anyone to a listing that has since gone.
Assumptions come from logic/assumptions.py so the demo and the app quote the same numbers.
"""
import json
import os
import sys
from datetime import datetime, timezone

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from logic import assumptions as A  # noqa: E402
from logic.area import AREA_FILE, HUBS, SERVICES, load_profile, load_shapes  # noqa: E402
from logic.availability import RECENT_DAYS, shown_by_default  # noqa: E402
from logic.listings import load  # noqa: E402

OUT = "demo/data.js"
STATIONS = "data/gautrain_stations.csv"


def _f(v, nd=0):
    return None if v is None or pd.isna(v) else round(float(v), nd) if nd else int(round(float(v)))


def main():
    df = load()
    df = df[shown_by_default(df)]
    seen_at = df["last_seen_at"].max()
    listings = [dict(
        id=f"h{i}", title=str(r["Title"]), suburb=r["suburb"], town=r["town"], key=r["suburb_key"],
        price=_f(r["price"]), beds=_f(r["bedrooms"]), baths=_f(r["Bathrooms"]) or None, parking=_f(r["Parking"]) or None,
        reduced=r["Price_Reduced"] == "Yes", move=r.get("price_move", "") or "", seen=f'{r["last_seen_at"].day} {r["last_seen_at"]:%b %Y}',
    ) for i, (_, r) in enumerate(df.iterrows())]

    sub = df.groupby("suburb_key").agg(suburb=("suburb", "first"), town=("town", "first"),
                                        lat=("lat", "first"), lon=("lon", "first"),
                                        placed_at=("placed_at", "first")).reset_index()
    if os.path.exists(AREA_FILE):
        prof = load_profile()  # area profile with drive times joined on
        sub = sub.merge(prof, on="suburb_key", how="left")
    shapes = load_shapes()  # OSM outlines (scripts/suburb_shapes.py); suburbs without one keep just a column
    suburbs = []
    for _, r in sub.iterrows():
        s = dict(key=r["suburb_key"], suburb=r["suburb"], town=r["town"], lat=_f(r["lat"], 5), lon=_f(r["lon"], 5))
        if r["suburb_key"] in shapes and not r["placed_at"]:
            s["shape"] = [[[round(x, 4), round(y, 4)] for x, y in ring] for ring in shapes[r["suburb_key"]]]  # ~10 m
        if r["placed_at"] and pd.notna(r["lat"]):
            s["approx"] = r["placed_at"]  # OSM lacks the suburb; it stands on the area it belongs to
        if "gautrain_km" in r and pd.notna(r.get("gautrain_km")):
            s["gautrain"] = dict(name=r["nearest_gautrain"], km=_f(r["gautrain_km"], 1))
            s["hubs"] = {h: _f(r.get(f"km_{h}"), 1) for h in HUBS}
            s["services"] = {k: _f(r.get(k)) for k in SERVICES}
        if any(pd.notna(r.get(f"min_{h}")) for h in HUBS):  # OSRM drive times, free-flow (scripts/drive_times.py)
            s["drive"] = {h: _f(r.get(f"min_{h}")) for h in HUBS}
        suburbs.append(s)

    stations = pd.read_csv(STATIONS)[["name", "lat", "lon"]].round(5).to_dict("records") if os.path.exists(STATIONS) else []
    data = dict(
        built_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        snapshot=dict(seen=f"{seen_at.day} {seen_at:%b %Y}" if pd.notna(seen_at) else None, listings=len(listings),
                      note=f"Listings seen for sale on Property24 within {RECENT_DAYS} days of the snapshot date. "
                           "Frozen for this demo, so links and agents are left out: the live app checks availability nightly."),
        assumptions=dict(rate=A.DEFAULT_PRIME_RATE_PCT, rateSource=A.PRIME_RATE_SOURCE, term=A.DEFAULT_TERM_YEARS,
                         comfortable=A.COMFORTABLE_SHARE, maxShare=A.MAX_SHARE, duty=A.TRANSFER_DUTY_BRACKETS,
                         dutySource=A.TRANSFER_DUTY_SOURCE, minPrice=A.MIN_VALID_PRICE, maxPrice=A.MAX_VALID_PRICE,
                         fhf=[A.FHF_MIN_INCOME, A.FHF_MAX_INCOME], fhfSource=A.FHF_SOURCE),
        services=SERVICES, hubs=HUBS, stations=stations, listings=listings, suburbs=suburbs,
    )
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w", encoding="utf-8") as f:
        f.write("/* Built by scripts/build_demo_data.py. Do not edit by hand. */\nwindow.SS_DATA = ")
        json.dump(data, f, ensure_ascii=False, separators=(",", ":"))
        f.write(";\n")
    print(f"wrote {OUT}: {len(listings)} listings, {len(suburbs)} suburbs, "
          f"{sum('gautrain' in s for s in suburbs)} with area profile, {len(stations)} stations")


if __name__ == "__main__":
    main()
