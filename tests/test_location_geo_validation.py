import pandas as pd
import pytest
from bs4 import BeautifulSoup

from logic.geo import haversine_km, neighbours
from logic.location import parse_location
from logic.validation import validate
from scraper.scraper import Property24Scraper


def test_parse_location_from_listing_url():
    loc = parse_location("https://www.property24.com/for-sale/wilro-park/roodepoort/gauteng/800/117359872?plId=1")
    assert loc == dict(suburb="Wilro Park", town="Roodepoort", province="Gauteng", suburb_key="wilro-park|roodepoort|gauteng")


@pytest.mark.parametrize("url", [None, "", "https://www.property24.com/new-developments/xyz/", 12])
def test_parse_location_without_province_is_none(url):
    assert parse_location(url) is None


def test_haversine_known_distance():
    # Johannesburg CBD to Pretoria CBD is roughly 54 km as the crow flies.
    assert haversine_km(-26.2041, 28.0473, -25.7479, 28.2293) == pytest.approx(54, abs=2)


def test_neighbours_sorted_and_bounded():
    s = pd.DataFrame(dict(suburb_key=["a", "b", "c", "d"], lat=[-26.0, -26.01, -26.1, None], lon=[28.0, 28.0, 28.0, 28.0]))
    out = neighbours(s, "a", 5)
    assert out["suburb_key"].tolist() == ["b"]
    assert neighbours(s, "d", 5).empty  # no coordinates: no neighbours, no crash


def _tile(href, title, price="565000"):
    html = (f'<div class="js_resultTile"><a href="{href}">x</a><span class="p24_description">{title}</span>'
            f'<span class="p24_price" content="{price}">R</span><span title="Bathrooms"><span>1.5</span></span></div>')
    return BeautifulSoup(html, "html.parser").select_one(".js_resultTile")


def test_scraper_reads_suburb_from_url_then_title():
    p = Property24Scraper.__new__(Property24Scraper)
    a = p.parse_listing(_tile("/for-sale/little-falls/roodepoort/gauteng/736/1", "2 Bedroom Apartment in Little Falls"))
    assert (a["Suburb"], a["City"], a["Bathrooms"]) == ("Little Falls", "Roodepoort", 1.5)
    b = p.parse_listing(_tile("/new-developments/x/1", "1 Bedroom Apartment in Rembrandt Park 82 Caron Street"))
    assert b["Suburb"] == "Rembrandt Park"


def test_scraper_splits_concatenated_price():
    p = Property24Scraper.__new__(Property24Scraper)
    assert p.parse_listing(_tile("/for-sale/a/b/gauteng/1/2", "x", price="500000550000"))["Price"] == 500000


def _snapshot(n=30, **over):
    df = pd.DataFrame(dict(Title="t", Price=500_000, Suburb="S", City="C", Bedrooms=2.0, Bathrooms=1.0, Parking=1.0,
                           Power_Resilient="No", No_Transfer_Duty="No", Agent="A", URL="u"), index=range(n))
    for k, v in over.items():
        df[k] = v
    return df


def test_validation_gates():
    assert validate(_snapshot()) == []
    assert "0 rows" in validate(pd.DataFrame())[0]
    assert "only 10 rows" in validate(_snapshot(10))[0]
    assert "no usable price" in validate(_snapshot(Price=0))[0]
    assert "Unknown" in validate(_snapshot(Suburb="Unknown"))[0]


def test_validation_catches_prices_outside_the_search_band():
    import pandas as pd
    from logic.validation import validate
    base = dict(Title="t", Suburb="Fleurhof", City="Roodepoort", Bedrooms=2, Bathrooms=1, Parking=1,
                Power_Resilient="No", No_Transfer_Duty="No", Agent="a", URL="https://www.property24.com/x")
    good = pd.DataFrame([{**base, "Price": 450_000}] * 25)
    glued = pd.DataFrame([{**base, "Price": 4_500_002}] * 25)   # a digit glued onto R450 000
    assert validate(good, (300_000, 700_000)) == []
    assert any("outside the search filter" in p for p in validate(glued, (300_000, 700_000)))
    assert validate(glued) == []   # without a band the old range check alone lets it through
