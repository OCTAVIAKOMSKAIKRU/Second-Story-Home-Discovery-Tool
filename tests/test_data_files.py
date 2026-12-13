"""Data checks (scripts/check_data.py): the committed data must pass, and each rule must catch what it is for."""
import os
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import check_data as cd  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
STATIONS = [dict(name=f"S{i}", lat=-26.0 - i / 100, lon=28.0) for i in range(10)]


def test_committed_data_passes():
    assert cd.problems(os.path.join(ROOT, "data")) == []


def _write(tmp_path, **files):
    for name, rows in files.items():
        pd.DataFrame(rows).to_csv(tmp_path / f"{name}.csv", index=False)
    return str(tmp_path)


def test_conflict_markers_are_caught(tmp_path):
    (tmp_path / "area_profile.csv").write_text("suburb_key,gautrain_km\n<<<<<<< HEAD\na,1\n=======\na,2\n>>>>>>> abc\n")
    assert "merge conflict markers" in cd.problems(str(tmp_path))[0]


def test_partial_station_set_is_caught(tmp_path):
    d = _write(tmp_path, gautrain_stations=STATIONS[:1])
    assert any("1 stations, expected 10" in p for p in cd.problems(d))


def test_duplicate_keys_are_caught(tmp_path):
    d = _write(tmp_path, suburb_geocodes=[dict(suburb_key="a", lat=-26, lon=28, status="ok")] * 2)
    assert any("duplicated suburb_key" in p for p in cd.problems(d))


@pytest.mark.parametrize("lat,lon", [(28.0, -26.0), (-33.9, 18.4)])  # swapped; Cape Town
def test_coordinates_outside_gauteng_are_caught(tmp_path, lat, lon):
    d = _write(tmp_path, suburb_geocodes=[dict(suburb_key="a", lat=lat, lon=lon, status="ok")])
    assert any("outside Gauteng" in p for p in cd.problems(d))


def test_bad_and_future_timestamps_are_caught(tmp_path):
    d = _write(tmp_path, area_profile=[dict(suburb_key="a", computed_at="yesterday"),
                                       dict(suburb_key="b", computed_at="2099-01-01T00:00:00Z")])
    found = " ".join(cd.problems(d))
    assert "not timestamps" in found and "in the future" in found


def test_stale_distance_is_caught(tmp_path):
    d = _write(tmp_path, gautrain_stations=STATIONS,
               suburb_geocodes=[dict(suburb_key="a", lat=-26.0, lon=28.0, status="ok")],
               area_profile=[dict(suburb_key="a", gautrain_km=12.0)])  # really 0 km from S0
    assert any("stale or measured to a partial station set" in p for p in cd.problems(d))


def test_override_without_source_is_caught(tmp_path):
    d = _write(tmp_path, suburb_overrides=[dict(suburb_key="a", lat=-26.1, lon=27.9, source=None, checked_by=None)])
    assert any("no source or checker" in p for p in cd.problems(d))


def test_cli_exit_code(tmp_path):
    assert cd.main([_write(tmp_path, gautrain_stations=STATIONS)]) == 0
    assert cd.main([_write(tmp_path, gautrain_stations=STATIONS[:3])]) == 1


def _shapes(tmp_path, features):
    import json
    (tmp_path / "suburb_shapes.geojson").write_text(json.dumps({"type": "FeatureCollection", "features": features}))


def _feature(key, ring, status="ok", when="2026-12-13T00:00:00Z"):
    return {"type": "Feature", "properties": {"suburb_key": key, "status": status, "fetched_at": when},
            "geometry": {"type": "Polygon", "coordinates": [ring]} if ring else None}


SQUARE = [[27.99, -26.11], [28.01, -26.11], [28.01, -26.09], [27.99, -26.09], [27.99, -26.11]]


def test_shapes_good_file_passes(tmp_path):
    _write(tmp_path, suburb_geocodes=[dict(suburb_key="a", lat=-26.10, lon=28.00, status="ok")])
    _shapes(tmp_path, [_feature("a", SQUARE), _feature("b", None, status="none")])
    assert cd.problems(str(tmp_path)) == []


@pytest.mark.parametrize("features,expected", [
    ([_feature("a", SQUARE), _feature("a", SQUARE)], "duplicated suburb_key"),
    ([_feature("a", [[y, x] for x, y in SQUARE])], "leaves Gauteng"),
    ([_feature("a", [[x + 0.5, y] for x, y in SQUARE])], "nowhere near"),
    ([_feature("a", None)], "has no polygon"),
    ([_feature("a", SQUARE, when="soon")], "bad fetched_at"),
])
def test_shapes_problems_are_caught(tmp_path, features, expected):
    _write(tmp_path, suburb_geocodes=[dict(suburb_key="a", lat=-26.10, lon=28.00, status="ok")])
    _shapes(tmp_path, features)
    assert any(expected in p for p in cd.problems(str(tmp_path)))


def test_drive_time_problems_are_caught(tmp_path):
    d = _write(tmp_path,
               area_profile=[dict(suburb_key="a", **{"km_Sandton": 20.0})],
               drive_times=[dict(suburb_key="a", computed_at="2026-12-13T00:00:00Z", min_Sandton=900, roadkm_Sandton=12.0)])
    found = " ".join(cd.problems(d))
    assert "outside 1-300 minutes" in found and "shorter than the straight line" in found


def test_good_drive_times_pass(tmp_path):
    d = _write(tmp_path,
               area_profile=[dict(suburb_key="a", **{"km_Sandton": 20.0})],
               drive_times=[dict(suburb_key="a", computed_at="2026-12-13T00:00:00Z", min_Sandton=31, roadkm_Sandton=26.4)])
    assert cd.problems(d) == []
