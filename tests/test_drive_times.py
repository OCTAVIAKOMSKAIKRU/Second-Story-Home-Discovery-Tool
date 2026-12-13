"""Drive-time table (scripts/drive_times.py) against a fake OSRM: no network, no Docker."""
import os
import sys
from urllib.parse import parse_qs, urlsplit

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import drive_times as dt  # noqa: E402
from logic import area as AR  # noqa: E402

STATIONS = [("Sandton", -26.1076, 28.0567), ("Rosebank", -26.1452, 28.0436), ("Park", -26.1952, 28.0425),
            ("Midrand", -25.9965, 28.1371), ("Centurion", -25.8513, 28.1897), ("Pretoria", -25.7581, 28.1897),
            ("Hatfield", -25.7477, 28.2381), ("Marlboro", -26.0846, 28.1108), ("Rhodesfield", -26.1270, 28.2245),
            ("OR Tambo", -26.1325, 28.2310)]


class Resp:
    def __init__(self, data):
        self.data = data

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


def _setup(tmp_path, monkeypatch, suburbs):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    pd.DataFrame([dict(name=n, lat=a, lon=b) for n, a, b in STATIONS]).to_csv(AR.STATIONS_FILE, index=False)
    pd.DataFrame([dict(suburb_key=k, lat=a, lon=b, status="ok") for k, a, b in suburbs]).to_csv(dt.GEOCODES, index=False)


def fake_osrm(snaps=None, scale=1.3, code="Ok", hole=None):
    """Durations: 1 min per road km; road km = straight line x scale. hole=(i, j) makes one route null."""
    calls = []

    def get(url, timeout):
        calls.append(url)
        q = parse_qs(urlsplit(url).query)
        coords = [tuple(map(float, c.split(","))) for c in urlsplit(url).path.split("/")[-1].split(";")]
        src = [int(x) for x in q["sources"][0].split(";")]
        dst = [int(x) for x in q["destinations"][0].split(";")]
        dist = [[dt.haversine_km(coords[i][1], coords[i][0], coords[j][1], coords[j][0]) * scale * 1000 for j in dst] for i in src]
        dur = [[d / 1000 * 60 for d in r] for r in dist]
        if hole:
            dur[hole[0]][hole[1]] = dist[hole[0]][hole[1]] = None
        return Resp(dict(code=code, durations=dur, distances=dist,
                         sources=[dict(distance=(snaps or {}).get(i, 20)) for i in src]))
    get.calls = calls
    return get


def test_times_written_for_every_suburb_and_hub(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [("a", -26.10, 27.95), ("b", -25.86, 28.15)])
    get = fake_osrm()
    assert dt.main(get=get) == 0
    out = pd.read_csv(dt.OUT).set_index("suburb_key")
    assert len(get.calls) == 1  # one table request for the whole matrix
    assert set(f"min_{h}" for h in AR.HUBS) <= set(out.columns)
    assert out.loc["a", "min_Sandton"] > 0 and out.loc["a", "roadkm_Sandton"] > 0
    assert out.loc["b", "min_Centurion"] < out.loc["b", "min_Sandton"]  # Centurion suburb is nearer Centurion
    assert out["note"].isna().all()


def test_off_road_point_gets_no_time(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [("a", -26.10, 27.95), ("b", -25.86, 28.15)])
    dt.main(get=fake_osrm(snaps={1: 4000}))
    out = pd.read_csv(dt.OUT).set_index("suburb_key")
    assert out.loc["b", [f"min_{h}" for h in AR.HUBS]].isna().all() and "from a road" in out.loc["b", "note"]
    assert out.loc["a", "min_Sandton"] > 0


def test_impossible_or_missing_route_blanks_only_that_hub(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [("a", -26.10, 27.95)])
    dt.main(get=fake_osrm(scale=0.5))  # road shorter than the straight line: impossible
    assert pd.read_csv(dt.OUT)[[f"min_{h}" for h in AR.HUBS]].isna().all(axis=None)
    dt.main(get=fake_osrm(hole=(0, 0)))  # no route to the first hub only
    out = pd.read_csv(dt.OUT).iloc[0]
    assert pd.isna(out[f"min_{AR.HUBS[0]}"]) and out[f"min_{AR.HUBS[1]}"] > 0 and AR.HUBS[0] in out["note"]


def test_osrm_error_raises_and_leaves_file(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [("a", -26.10, 27.95)])
    with pytest.raises(RuntimeError, match="NoTable"):
        dt.main(get=fake_osrm(code="NoTable"))
    assert not os.path.exists(dt.OUT)


def test_profile_joins_drive_times_and_labels_them(tmp_path):
    pd.DataFrame([dict(suburb_key="a", gautrain_km=3.0)]).to_csv(tmp_path / "p.csv", index=False)
    pd.DataFrame([dict(suburb_key="a", computed_at="2026-12-13T00:00:00Z", min_Sandton=27, roadkm_Sandton=21.5,
                       note=None)]).to_csv(tmp_path / "d.csv", index=False)
    row = AR.load_profile(tmp_path / "p.csv", tmp_path / "d.csv").iloc[0]
    assert AR.drive_text(row, "Sandton") == " · 27 min drive"
    assert AR.drive_text(row, "Hatfield") == ""  # no column: nothing claimed
    assert AR.load_profile(tmp_path / "p.csv", tmp_path / "none.csv").columns.tolist() == ["suburb_key", "gautrain_km"]
