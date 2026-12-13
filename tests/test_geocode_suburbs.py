"""Geocoder matching rules (scripts/geocode_suburbs.py), with a fake Nominatim: no network."""
import os
import sys
from types import SimpleNamespace

import pandas as pd
import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))
import geocode_suburbs as gs  # noqa: E402

JHB = "City of Johannesburg Metropolitan Municipality, Gauteng, South Africa"


def hit(name, kind, address, lat=-26.1, lon=27.9):
    return SimpleNamespace(raw={"name": name, "addresstype": kind}, address=f"{name}, {address}", latitude=lat, longitude=lon)


def row(suburb, town):
    return SimpleNamespace(suburb=suburb, town=town, province="Gauteng")


def fake(answers):
    """geocode() stand-in: answers maps a query's first part to its results; every call is recorded."""
    calls = []

    def geocode(q, **kw):
        calls.append(q)
        return answers.get(q.split(",")[0], [])
    geocode.calls = calls
    return geocode


def test_compound_name_matches_one_word_osm_name():
    g = fake({"Wilropark": [hit("Wilropark", "suburb", f"Roodepoort, {JHB}")]})
    h, precision, _ = gs.locate(row("Wilro Park", "Roodepoort"), g)
    assert h.raw["name"] == "Wilropark" and precision == "suburb"


def test_result_named_after_the_town_is_refused():
    g = fake({"Ruimsig": [hit("Roodepoort", "suburb", JHB)]})
    assert gs.locate(row("Ruimsig", "Roodepoort"), g)[0] is None


def test_portal_town_across_council_line_accepted_when_near_its_suburbs():
    # Listed under Krugersdorp (Mogale City) but filed under Johannesburg in OSM.
    g = fake({"Tshepisong": [hit("Tshepisong", "suburb", JHB, lat=-26.17, lon=27.80)]})
    assert gs.locate(row("Tshepisong", "Krugersdorp"), g)[0] is None              # no nearby evidence: refused
    assert gs.locate(row("Tshepisong", "Krugersdorp"), g, near=(-26.10, 27.77))[0]  # ~8 km away: accepted
    assert gs.locate(row("Tshepisong", "Krugersdorp"), g, near=(-25.75, 28.20))[0] is None  # Pretoria: refused


def test_estate_may_match_residential_area_but_suburb_may_not():
    g = fake({"Summerfields Estate": [hit("Summerfields Estate", "residential", "Centurion, City of Tshwane")],
              "Ruimsig": [hit("Ruimsig", "residential", f"Roodepoort, {JHB}")]})
    assert gs.locate(row("Summerfields Estate", "Centurion"), g)[0]
    assert gs.locate(row("Ruimsig", "Roodepoort"), g)[0] is None


def test_direction_suffix_falls_back_to_parent_and_says_so():
    g = fake({"Krugersdorp": [hit("Krugersdorp", "town", "Mogale City Local Municipality, Gauteng")]})
    h, precision, _ = gs.locate(row("Krugersdorp North", "Krugersdorp"), g)
    assert h and precision == "parent area"
    assert g.calls[0].startswith("Krugersdorp North")  # the exact name is always tried first


def test_lookup_error_is_recorded_as_error_and_retried(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    url = "https://www.property24.com/for-sale/{}/roodepoort/gauteng/1/{}"
    pd.DataFrame({"URL": [url.format("wilro-park", 1), url.format("fleurhof", 2)]}).to_csv("data/listing_history.csv", index=False)
    pd.DataFrame([dict(suburb_key="fleurhof|roodepoort|gauteng", suburb="Fleurhof", town="Roodepoort", province="Gauteng",
                       lat=-26.2, lon=27.9, match="Fleurhof", osm_type="suburb", rule="place-v3", status="ok",
                       geocoded_at="2026-12-13T00:00:00Z")]).to_csv("data/suburb_geocodes.csv", index=False)

    def broken(q, **kw):
        raise TimeoutError("read timed out")
    gs.main(geocode=broken)
    out = pd.read_csv("data/suburb_geocodes.csv").set_index("suburb_key")
    assert out.loc["wilro-park|roodepoort|gauteng", "status"] == "error"
    assert out.loc["fleurhof|roodepoort|gauteng", "status"] == "ok"          # earlier v3 result kept
    assert out.loc["fleurhof|roodepoort|gauteng", "precision"] == "suburb"   # old rows labelled

    good = fake({"Wilropark": [hit("Wilropark", "suburb", f"Roodepoort, {JHB}")]})
    gs.main(geocode=good)
    out = pd.read_csv("data/suburb_geocodes.csv").set_index("suburb_key")
    assert out.loc["wilro-park|roodepoort|gauteng", "status"] == "ok"
    assert good.calls and all(q.startswith(("Wilro Park", "Wilropark")) for q in good.calls)  # Fleurhof not asked again


@pytest.mark.parametrize("name,expected", [("Wilro Park", ["Wilro Park", "Wilropark"]),
                                           ("Honeypark", ["Honeypark", "Honey park"]),
                                           ("Ruimsig", ["Ruimsig"]), ("Allens Nek Ah", ["Allens Nek"])])
def test_variants(name, expected):
    assert gs.variants(name) == expected


def _setup(tmp_path, monkeypatch, overrides):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data").mkdir()
    url = "https://www.property24.com/for-sale/{}/roodepoort/gauteng/1/{}"
    pd.DataFrame({"URL": [url.format("ruimsig", 1)]}).to_csv("data/listing_history.csv", index=False)
    pd.DataFrame(overrides, columns=gs.OVERRIDE_COLUMNS).to_csv(gs.OVERRIDES, index=False)


def test_checked_point_is_used_without_asking_nominatim(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [["ruimsig|roodepoort|gauteng", "Ruimsig", "-26.08", "27.87", "Google Maps", "Kamo", "2026-12-13"]])
    g = fake({})
    gs.main(geocode=g)
    out = pd.read_csv("data/suburb_geocodes.csv").set_index("suburb_key").loc["ruimsig|roodepoort|gauteng"]
    assert (out["status"], out["precision"], out["lat"]) == ("ok", "checked", -26.08)
    assert "Kamo" in out["match"] and g.calls == []


@pytest.mark.parametrize("lat,lon,source,who", [("27.87", "-26.08", "Google Maps", "Kamo"),   # swapped
                                                 ("-26.08", "27.87", "", "Kamo"),             # no source
                                                 ("-26.08", "27.87", "Google Maps", ""),      # nobody checked
                                                 ("abc", "27.87", "Google Maps", "Kamo")])
def test_bad_checked_point_is_ignored(tmp_path, monkeypatch, lat, lon, source, who):
    _setup(tmp_path, monkeypatch, [["ruimsig|roodepoort|gauteng", "Ruimsig", lat, lon, source, who, ""]])
    gs.main(geocode=fake({}))
    out = pd.read_csv("data/suburb_geocodes.csv").set_index("suburb_key").loc["ruimsig|roodepoort|gauteng"]
    assert out["status"] == "not_found"


def test_removed_checked_point_is_looked_up_again(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [["ruimsig|roodepoort|gauteng", "Ruimsig", "-26.08", "27.87", "Google Maps", "Kamo", ""]])
    gs.main(geocode=fake({}))
    pd.DataFrame(columns=gs.OVERRIDE_COLUMNS).to_csv(gs.OVERRIDES, index=False)
    g = fake({})
    gs.main(geocode=g)
    assert g.calls and pd.read_csv("data/suburb_geocodes.csv")["status"].tolist() == ["not_found"]


def test_unfilled_rows_change_nothing(tmp_path, monkeypatch):
    _setup(tmp_path, monkeypatch, [["ruimsig|roodepoort|gauteng", "Ruimsig", "", "", "", "", ""]])
    assert gs.overrides() == {}


def test_parent_area_suburb_is_labelled_approximate(tmp_path):
    from logic.listings import load, location_note, suburbs
    from logic.affordability import Buyer
    url = "https://www.property24.com/for-sale/{}/krugersdorp/gauteng/1/{}"
    pd.DataFrame({"URL": [url.format("krugersdorp-north", 1), url.format("breaunanda", 2)], "Title": ["a", "b"],
                  "Price": [600000, 650000], "Bedrooms": [2, 2], "Suburb": ["x", "y"]}).to_csv(tmp_path / "l.csv", index=False)
    pd.DataFrame([dict(suburb_key="krugersdorp-north|krugersdorp|gauteng", lat=-26.09, lon=27.77, status="ok",
                       precision="parent area", match="Krugersdorp, Mogale City, Gauteng"),
                  dict(suburb_key="breaunanda|krugersdorp|gauteng", lat=-26.11, lon=27.84, status="ok",
                       precision="suburb", match="Breaunanda, Mogale City")]).to_csv(tmp_path / "g.csv", index=False)
    df = load(listings_file=tmp_path / "l.csv", geocodes_file=tmp_path / "g.csv", history_file=tmp_path / "none.csv")
    areas = suburbs(df, Buyer(gross_income=40000, deposit=50000)).set_index("suburb_key")
    north = areas.loc["krugersdorp-north|krugersdorp|gauteng"]
    assert north["placed_at"] == "Krugersdorp" and "placed at Krugersdorp" in location_note(north)
    assert location_note(areas.loc["breaunanda|krugersdorp|gauteng"]) == ""
