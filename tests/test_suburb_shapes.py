"""Suburb outline fetcher (scripts/suburb_shapes.py), with a fake Nominatim: no network."""
import json
import os
import sys
from datetime import datetime, timezone

import pandas as pd

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import suburb_shapes as ss  # noqa: E402

SQUARE = [[27.85, -26.12], [27.87, -26.12], [27.87, -26.10], [27.85, -26.10], [27.85, -26.12]]


def result(name, ring=SQUARE, kind="Polygon", lat=-26.11, lon=27.86):
    geom = {"type": kind, "coordinates": [ring] if kind == "Polygon" else ring}
    return dict(name=name, geojson=geom, lat=str(lat), lon=str(lon), osm_type="relation", osm_id=1)


def test_pick_accepts_the_named_outline_around_the_point():
    assert ss.pick([result("Wilropark")], ["Wilro Park", "Wilropark"], -26.11, 27.86)


def test_pick_refuses_wrong_name_point_far_away_and_metro_sized():
    assert ss.pick([result("Roodepoort")], ["Wilro Park"], -26.11, 27.86) is None
    assert ss.pick([result("Wilro Park", lat=-25.7, lon=28.2)], ["Wilro Park"], -25.0, 28.9) is None
    big = [[27.5, -26.4], [28.3, -26.4], [28.3, -25.9], [27.5, -25.9], [27.5, -26.4]]
    assert ss.pick([result("Wilro Park", ring=big)], ["Wilro Park"], -26.11, 27.86) is None
    assert ss.pick([dict(result("Wilro Park"), geojson={"type": "Point", "coordinates": [27.86, -26.11]})],
                   ["Wilro Park"], -26.11, 27.86) is None


def test_inside():
    assert ss.inside(27.86, -26.11, SQUARE) and not ss.inside(27.90, -26.11, SQUARE)


class Resp:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


def _setup(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    pd.DataFrame([dict(suburb_key="wilro", suburb="Wilro Park", town="Roodepoort", province="Gauteng", lat=-26.11, lon=27.86,
                       status="ok", precision="suburb"),
                  dict(suburb_key="north", suburb="Krugersdorp North", town="Krugersdorp", province="Gauteng", lat=-26.09,
                       lon=27.77, status="ok", precision="parent area")]).to_csv(ss.GEOCODES, index=False)


def test_main_fetches_once_skips_parent_areas_and_keeps_errors_for_retry(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    asked = []

    def get(url, params, **kw):
        asked.append(params["q"])
        return Resp([result("Wilropark")] if params["q"].startswith("Wilropark") else [])
    ss.main(get=get, sleep=lambda s: None)
    fc = json.load(open(ss.SHAPES))
    keys = {f["properties"]["suburb_key"]: f for f in fc["features"]}
    assert set(keys) == {"wilro"}  # the parent-area suburb never borrows an outline
    assert keys["wilro"]["properties"]["status"] == "ok" and keys["wilro"]["geometry"]["type"] == "Polygon"
    assert not any(q.startswith("Krugersdorp") for q in asked)

    asked.clear()
    ss.main(get=get, sleep=lambda s: None)
    assert asked == []  # cached

    def broken(url, params, **kw):
        raise TimeoutError("read timed out")
    os.remove(ss.SHAPES)
    ss.main(get=broken, sleep=lambda s: None)
    f = json.load(open(ss.SHAPES))["features"][0]
    assert f["properties"]["status"] == "error" and f["geometry"] is None
    assert ss.due(f, datetime.now(timezone.utc))


def test_no_outline_is_retried_after_30_days():
    f = {"properties": {"status": "none", "rule": ss.RULE, "fetched_at": "2026-11-01T00:00:00Z"}}
    assert ss.due(f, datetime(2026, 12, 13, tzinfo=timezone.utc))
    assert not ss.due(f, datetime(2026, 11, 10, tzinfo=timezone.utc))


def test_one_request_per_second(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch)
    waits = []
    ss.main(get=lambda url, params, **kw: Resp([]), sleep=waits.append)
    assert waits and all(w >= 1.0 for w in waits)


def test_why_not_names_the_reason():
    point = dict(result("Fleurhof"), geojson={"type": "Point", "coordinates": [27.86, -26.11]})
    big = [[27.5, -26.4], [28.3, -26.4], [28.3, -25.9], [27.5, -25.9], [27.5, -26.4]]
    assert ss.why_not([], ["Fleurhof"], -26.11, 27.86) == "no results"
    assert "only a point" in ss.why_not([point], ["Fleurhof"], -26.11, 27.86)
    assert "other name" in ss.why_not([result("Florida")], ["Fleurhof"], -26.11, 27.86)
    assert "too large" in ss.why_not([result("Fleurhof", ring=big)], ["Fleurhof"], -26.11, 27.86)
