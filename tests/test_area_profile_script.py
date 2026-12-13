"""scripts/area_profile.py without the network: busy or bot-protected servers, partial rows, fallbacks."""
import importlib.util
import json
import math
import os

import pandas as pd
import pytest
import requests

_spec = importlib.util.spec_from_file_location(
    "area_profile", os.path.join(os.path.dirname(__file__), "..", "scripts", "area_profile.py"))
ap = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(ap)


@pytest.fixture(autouse=True)
def _fresh_endpoints():
    ap._blocked.clear()
    yield
    ap._blocked.clear()


class Resp:
    def __init__(self, status=200, body=None, text="", ctype="application/json"):
        self.status_code, self._body, self.text, self.headers = status, body, text, {"Content-Type": ctype}
        self.ok = status < 400

    def json(self):
        if self._body is None:
            raise ValueError("not json")
        return self._body

    encoding = "utf-8"

    def iter_content(self, chunk_size=1):
        yield (json.dumps(self._body) if self._body is not None else self.text).encode()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def raise_for_status(self):
        if not self.ok:
            raise requests.HTTPError(str(self.status_code))


def test_html_answer_is_logged_and_next_endpoint_used(monkeypatch, capsys):
    answers = iter([Resp(200, None, "<html>Checking your browser</html>", "text/html"),
                    Resp(200, {"elements": [{"type": "count", "tags": {"total": "3"}}]})])
    monkeypatch.setattr(ap, "OVERPASS", ["https://a", "https://b"])
    monkeypatch.setattr(ap.requests, "post", lambda *a, **k: next(answers))
    assert ap.overpass("q", sleep=lambda s: None) == [{"type": "count", "tags": {"total": "3"}}]
    assert "Checking your browser" in capsys.readouterr().out
    assert ap._blocked == {"https://a"}  # a bot page will not change within a run: skip it from now on


def test_busy_endpoint_is_retried_not_blocked(monkeypatch):
    answers = iter([Resp(502, None, "<html>502</html>", "text/html"), Resp(200, {"elements": []})])
    monkeypatch.setattr(ap, "OVERPASS", ["https://a"])
    monkeypatch.setattr(ap.requests, "post", lambda *a, **k: next(answers))
    assert ap.overpass("q", rounds=2, sleep=lambda s: None) == []
    assert not ap._blocked


def test_timeout_remark_is_not_treated_as_an_empty_result(monkeypatch):
    remark = Resp(200, {"elements": [], "remark": "runtime error: Query timed out in \"query\" at line 1 after 61 seconds."})
    monkeypatch.setattr(ap, "OVERPASS", ["https://a"])
    monkeypatch.setattr(ap.requests, "post", lambda *a, **k: remark)
    with pytest.raises(ap.OverpassError):
        ap.overpass("q", rounds=2, sleep=lambda s: None)


def test_read_timeout_on_every_endpoint_raises(monkeypatch):
    def boom(*a, **k):
        raise requests.ReadTimeout("slow")
    monkeypatch.setattr(ap, "OVERPASS", ["https://a", "https://b"])
    monkeypatch.setattr(ap.requests, "post", boom)
    with pytest.raises(ap.OverpassError, match="ReadTimeout"):
        ap.overpass("q", sleep=lambda s: None)


def test_nominatim_fallback_keeps_only_gauteng_stations(monkeypatch):
    station = {"lat": "-26.1076", "lon": "28.0567", "category": "railway", "type": "station", "osm_type": "node", "osm_id": 1}
    wrong_type = {"lat": "-26.1", "lon": "28.0", "category": "highway", "type": "bus_stop"}
    outside = {"lat": "-33.9", "lon": "18.4", "category": "railway", "type": "station"}
    monkeypatch.setattr(ap, "GAUTRAIN", ["Sandton", "Nowhere", "Cape"])
    hits = {"Sandton": [wrong_type, station], "Nowhere": [], "Cape": [outside]}
    get = lambda url, params, **k: Resp(200, hits[params["q"].split(" Gautrain")[0]])
    rows = ap.stations_from_nominatim(get=get, sleep=lambda s: None)
    assert [(r["name"], r["lat"]) for r in rows] == [("Sandton", -26.1076)]


def test_failed_counts_keep_distances_and_stay_pending():
    st_df = pd.DataFrame([dict(name="Sandton", lat=-26.1076, lon=28.0567)])
    hubs = {"Sandton": st_df}
    g = pd.Series(dict(suburb_key="x", lat=-26.15, lon=28.0))

    def fail(lat, lon):
        raise ap.OverpassError("busy")
    row, ok = ap.profile_row(g, st_df, hubs, fail)
    assert not ok and row["gautrain_km"] > 0 and row["km_Sandton"] == row["gautrain_km"]
    assert all(math.isnan(row[k]) for k in ap.GROUPS)
    # A row without counts is not 'done', so the next run retries it.
    assert not ap.complete(pd.DataFrame([row])).iloc[0]
    full = dict(row, **{k: 1 for k in ap.GROUPS})
    assert ap.complete(pd.DataFrame([full])).iloc[0]


def test_counts_stop_when_the_time_budget_is_spent(monkeypatch, tmp_path):
    """A server that answers now and then never trips the failure streak; the time budget still ends counts."""
    (tmp_path / "data").mkdir()
    pd.DataFrame([dict(suburb_key=f"s{i}", lat=-26.1 - i / 100, lon=28.0, status="ok") for i in range(4)]).to_csv(
        tmp_path / "data" / "suburb_geocodes.csv", index=False)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ap, "stations", lambda: pd.DataFrame([dict(name="Sandton", lat=-26.1076, lon=28.0567)]))
    calls = []
    monkeypatch.setattr(ap, "counts", lambda lat, lon: calls.append(1) or {k: 1 for k in ap.GROUPS})
    clock = iter(range(0, 10_000, 600))  # each check is 10 minutes later
    monkeypatch.setattr(ap.time, "monotonic", lambda: next(clock))
    assert ap.main() == 0
    out = pd.read_csv("data/area_profile.csv")
    assert len(out) == 4 and out["gautrain_km"].notna().all()
    assert 0 < len(calls) < 4 and ap.complete(out).sum() == len(calls)


def test_a_trickling_answer_is_cut_off_at_the_deadline(monkeypatch):
    """Bytes that keep arriving defeat requests' read timeout; the total deadline still ends the call."""
    class Trickle(Resp):
        def iter_content(self, chunk_size=1):
            while True:
                yield b" "
    clock = iter(range(0, 10_000, 10))
    monkeypatch.setattr(ap.time, "monotonic", lambda: next(clock))
    monkeypatch.setattr(ap, "OVERPASS", ["https://a"])
    monkeypatch.setattr(ap.requests, "post", lambda *a, **k: Trickle(200, None))
    with pytest.raises(ap.OverpassError, match="Timeout"):
        ap.overpass("q", rounds=1, sleep=lambda s: None)
    assert not ap._blocked  # slow, not blocked: tried again next time
