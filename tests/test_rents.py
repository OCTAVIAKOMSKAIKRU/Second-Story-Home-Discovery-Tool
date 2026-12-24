"""Local rent beside the cost of buying (logic/rents.py) and its collector (scripts/collect_rents.py).

All rents here are SYNTHETIC, made up for the tests. No network: the fake site and clock from the ingestion tests."""
import json

import pandas as pd
import pytest

from logic import rents as R
from logic.affordability import Buyer
from logic.listings import with_affordability
from scripts import collect_rents as C
from scraper.fetch import OK
from tests.test_polite_ingestion import NOW, SITE, FakeSite, Resp, fetcher

KEY = "fleurhof|roodepoort|gauteng"


def advert(i, beds, rent, seen="2026-12-10T20:00:00Z", key=KEY):
    return dict(listing_id=f"/to-rent/x/{i}", suburb_key=key, suburb="Fleurhof", town="Roodepoort",
                title=f"{beds} Bedroom Apartment", bedrooms=beds, rent=rent, first_seen=seen, last_seen=seen)


def table(rows, now=NOW):
    return R.medians(pd.DataFrame(rows), now=now)


# --- medians and matching -------------------------------------------------------------------------------
def test_size_bands():
    assert [R.size_band(b) for b in (0, 1, 1.5, 2, 2.5, 3, 5)] == ["1", "1", "2", "2", "2", "3", "3"]
    assert R.size_band(None) is None and R.size_band(float("nan")) is None


def test_medians_by_band_and_all_sizes():
    t = table([advert(1, 2, 5000), advert(2, 2, 6000), advert(3, 2, 7000), advert(4, 3, 9000)]).set_index("band")
    assert t.loc["2", ["n", "median"]].tolist() == [3, 6000]
    assert t.loc["3", "n"] == 1
    assert t.loc[R.ALL, ["n", "median"]].tolist() == [4, 6500]


def test_old_and_implausible_adverts_are_left_out():
    rows = [advert(1, 2, 5000), advert(2, 2, 500), advert(3, 2, 250_000),
            advert(4, 2, 6000, seen="2026-08-01T00:00:00Z")]          # 135 days before NOW
    t = table(rows).set_index("band")
    assert t.loc["2", ["n", "median"]].tolist() == [1, 5000]


def test_only_homes_count_and_studios_are_one_bed():
    assert R.is_home("2 Bedroom Apartment") and R.is_home("Studio Apartment in Ferndale") and R.is_home("3 Bedroom House")
    assert not any(map(R.is_home, ["Commercial Property", "Industrial Property", "Room in shared House", "Vacant Land", None]))
    assert R.bedrooms_of(0, "Studio Apartment") == 1 and R.bedrooms_of(0.0, "House") is None and R.bedrooms_of(2, "x") == 2
    rows = [advert(1, 2, 5000), advert(2, 2, 6000), advert(3, 2, 7000),
            dict(advert(4, 0, 40_000), title="Commercial Property"), dict(advert(5, 0, 4500), title="Studio Apartment")]
    t = table(rows).set_index("band")
    assert t.loc[R.ALL, "n"] == 4 and t.loc["1", ["n", "median"]].tolist() == [1, 4500], "commercial is never a home"


def test_local_rent_falls_back_to_all_sizes_then_to_nothing():
    t = table([advert(1, 2, 5000), advert(2, 2, 6000), advert(3, 2, 7000), advert(4, 3, 9000)])
    assert R.local_rent(KEY, 2, t) == (6000, 3, "2")
    assert R.local_rent(KEY, 3, t) == (6500, 4, R.ALL), "one 3-bed advert is too few: use every size"
    assert R.local_rent(KEY, None, t) == (6500, 4, R.ALL)
    assert R.local_rent("elsewhere|x|gauteng", 2, t) is None
    assert R.local_rent(KEY, 2, table([advert(1, 2, 5000), advert(2, 2, 6000)])) is None, "two adverts are an anecdote"
    assert R.local_rent(KEY, 2, R.medians(pd.DataFrame())) is None


def test_listings_carry_buy_minus_rent_and_my_rent():
    t = table([advert(i, 2, 6000 + 100 * i) for i in range(3)])       # 2-bed median 6 100
    df = pd.DataFrame(dict(price=[450_000.0, None], province=["Gauteng"] * 2, suburb_key=[KEY, KEY], bedrooms=[2.0, 2.0]))
    out = with_affordability(df, Buyer(gross_income=30_000, deposit=0, current_rent=7000), t).sort_index()
    known = out.iloc[0]
    assert known["rent_local"] == 6100 and known["rent_n"] == 3 and known["rent_band"] == "2"
    assert known["buy_minus_rent"] == pytest.approx(known["monthly_total"] - 6100, abs=0.01)
    assert known["buy_minus_my_rent"] == pytest.approx(known["monthly_total"] - 7000, abs=0.01)
    assert pd.isna(out.iloc[1]["buy_minus_rent"]), "no price, no comparison"
    no_rent = with_affordability(df, Buyer(gross_income=30_000), None)
    assert no_rent["rent_local"].isna().all() and no_rent["buy_minus_my_rent"].isna().all()


# --- collector ----------------------------------------------------------------------------------------
def rent_tiles(ids, rent=5500, beds=2, dev=False):
    one = ('<div class="js_resultTile"><a href="/to-rent/fleurhof/roodepoort/gauteng/1645/{i}">x</a>'
           '<span class="p24_title">{b} Bedroom Apartment</span><span class="p24_price" content="{p}">R</span>'
           '<span title="Bedrooms"><span>{b}</span></span></div>')
    html = "".join(one.format(i=i, p=rent, b=beds) for i in ids)
    if dev:
        html += ('<div class="js_resultTile"><a href="/to-rent/fleurhof/roodepoort/gauteng/1645/77">x</a>'
                 '<span class="p24_title">Commercial Property</span><span class="p24_price" content="35000">R</span></div>')
        html += ('<div class="js_resultTile"><a href="/new-developments-to-rent/fleurhof/roodepoort/gauteng/x/1645/6005">x</a>'
                 '<span class="p24_title">Legacy Hill Development</span><span class="p24_priceRange">From R 4 500 To R 6 500</span></div>')
    return f"<html>{html}</html>"


@pytest.fixture
def areas(tmp_path):
    p = tmp_path / "areas.csv"
    p.write_text("area_path,suburb,town,listings_seen_at_seed\n/for-sale/fleurhof/roodepoort/gauteng/1645,fleurhof,roodepoort,1\n")
    return str(p)


def test_rent_urls_are_the_rental_twin_without_the_sale_filter(areas):
    assert C.rent_urls(areas) == [f"{SITE}/to-rent/fleurhof/roodepoort/gauteng/1645"]


def run(tmp_path, areas, page, robots="User-agent: *\nDisallow: /to-rent/advanced-search\n"):
    url = f"{SITE}/to-rent/fleurhof/roodepoort/gauteng/1645"
    site = FakeSite(robots=Resp(200, robots), pages={url: [page]})
    f, _ = fetcher(site)
    rent_file, ledger = str(tmp_path / "rents.csv"), str(tmp_path / "runs.jsonl")
    code = C.main(fetcher=f, env={"RENT_PAGES": "1"}, ledger_path=ledger, areas_path=areas, rent_file=rent_file)
    return code, rent_file, [json.loads(x) for x in open(ledger)], site


def test_collect_saves_adverts_and_a_balanced_ledger(tmp_path, areas):
    code, rent_file, runs, site = run(tmp_path, areas, Resp(200, rent_tiles([1, 2, 3], dev=True)))
    assert code == 0
    saved = pd.read_csv(rent_file)
    assert list(saved.columns) == R.COLUMNS and len(saved) == 3, "development and commercial tiles are skipped"
    assert set(saved["suburb_key"]) == {KEY} and set(saved["rent"]) == {5500} and set(saved["bedrooms"]) == {2}
    rec = runs[-1]
    assert rec["source"] == "property24-rents" and rec["outcome"] == "saved" and rec["balanced"]
    assert (rec["tiles_seen"], rec["rows_parsed"], rec["rows_parse_failed"], rec["rows_new"]) == (5, 3, 2, 3)
    assert not any("agent" in c.lower() for c in saved.columns)
    assert all("Second" in (h or {}).get("User-Agent", "Second") for _, h in site.calls)


def test_collect_updates_rent_but_keeps_first_seen(tmp_path, areas):
    run(tmp_path, areas, Resp(200, rent_tiles([1, 2])))
    first = pd.read_csv(tmp_path / "rents.csv").set_index("listing_id")["first_seen"]
    code, rent_file, runs, _ = run(tmp_path, areas, Resp(200, rent_tiles([2, 3], rent=6000)))
    saved = pd.read_csv(rent_file).set_index("listing_id")
    assert code == 0 and len(saved) == 3
    two = f"{SITE}/to-rent/fleurhof/roodepoort/gauteng/1645/2"
    assert saved.loc[two, "rent"] == 6000 and saved.loc[two, "first_seen"] == first[two]
    assert (runs[-1]["rows_new"], runs[-1]["rows_updated"]) == (1, 1)


def test_refused_or_robots_disallowed_saves_nothing(tmp_path, areas):
    code, rent_file, runs, _ = run(tmp_path, areas, Resp(503, "busy"))
    assert code == 1 and runs[-1]["outcome"] == "rejected" and not (tmp_path / "rents.csv").exists()
    code, _, runs, site = run(tmp_path, areas, Resp(200, rent_tiles([1])), robots="User-agent: *\nDisallow: /to-rent/\n")
    assert code == 1 and runs[-1]["pages"][0]["outcome"] == "disallowed"
    assert all(u.endswith("robots.txt") for u, _ in site.calls), "a disallowed page is never asked for"


def test_a_broken_parser_is_rejected(tmp_path, areas):
    junk = "<html>" + '<div class="js_resultTile"><a href="/to-rent/fleurhof/roodepoort/gauteng/1645/9">x</a></div>' * 4 + "</html>"
    code, _, runs, _ = run(tmp_path, areas, Resp(200, junk))
    assert code == 1 and any("carry a price" in p for p in runs[-1]["gate_problems"])
    assert OK == runs[-1]["pages"][0]["outcome"]


def test_a_mostly_commercial_page_is_saved_not_rejected(tmp_path, areas):
    # 17 Dec 2026: a page with more commercial adverts than homes is a real page, not a broken parser.
    office = ('<div class="js_resultTile"><a href="/to-rent/fleurhof/roodepoort/gauteng/1645/5{i}">x</a>'
              '<span class="p24_title">Commercial Property</span><span class="p24_price" content="40000">R</span></div>')
    page = rent_tiles([1, 2]).replace("</html>", "".join(office.format(i=i) for i in range(5)) + "</html>")
    code, rent_file, runs, _ = run(tmp_path, areas, Resp(200, page))
    assert code == 0 and runs[-1]["outcome"] == "saved" and runs[-1]["balanced"]
    assert (runs[-1]["tiles_seen"], runs[-1]["rows_parsed"], runs[-1]["rows_parse_failed"]) == (7, 2, 5)
    assert len(pd.read_csv(rent_file)) == 2


def test_every_tile_gets_one_reason_and_only_unread_tiles_count_as_lost(tmp_path, areas, caplog):
    # 24 Dec 2026: runs kept 38-71% of tiles with no way to tell skipped adverts from a parser losing them.
    tile = ('<div class="js_resultTile"><a href="{href}">x</a><span class="p24_title">{title}</span>'
            '<span class="p24_price" content="{p}">R</span></div>')
    base = "/to-rent/fleurhof/roodepoort/gauteng/1645/"
    page = rent_tiles([1, 2], dev=True).replace("</html>", "".join([
        tile.format(href=base + "1", title="2 Bedroom Apartment", p=5500),             # the same advert again
        tile.format(href=base + "60", title="Room", p=3000),                           # a room, not a home
        tile.format(href=base + "61", title="3 Bedroom House", p=650),                 # rent too low to be a home
        '<div class="js_resultTile"><a href="' + base + '62">x</a><span class="p24_title">2 Bedroom Apartment</span>'
        '<span class="p24_price">POA</span></div>',                                    # no price
        '<div class="js_resultTile"><span class="p24_title">no link</span></div>',     # parser returns nothing
    ]) + "</html>")
    with caplog.at_level("INFO", logger="scrape"):
        code, rent_file, runs, _ = run(tmp_path, areas, Resp(200, page))
    assert code == 0 and len(pd.read_csv(rent_file)) == 2
    rec = runs[-1]
    assert rec["balanced"] and (rec["tiles_seen"], rec["rows_parsed"], rec["rows_unique"], rec["rows_duplicate"],
                                rec["rows_parse_failed"]) == (9, 3, 2, 1, 6)
    line = next(r.getMessage() for r in caplog.records if r.getMessage().startswith("rents tiles:"))
    assert line == ("rents tiles: 9 tiles: 2 kept; skipped on purpose: 1 not_rental, 2 not_home, 1 rent_out_of_range, "
                    "1 duplicate; not read: 1 no_price, 1 unparsed")
    assert any("Commercial Property (1)" in r.getMessage() and "Room (1)" in r.getMessage() for r in caplog.records)


def test_reasons_follow_the_rule_order():
    df = pd.DataFrame({"URL": [f"{SITE}/to-rent/a/b/gauteng/1/1", f"{SITE}/new-developments-to-rent/x/1",
                               f"{SITE}/to-rent/nowhere/1", f"{SITE}/to-rent/a/b/gauteng/1/1"],
                       "Title": ["2 Bedroom Apartment", "Development", "2 Bedroom Flat", "2 Bedroom Apartment"],
                       "Price": [5000, 0, 5000, 5000]})
    assert C.reasons(df).tolist() == ["kept", "no_price", "no_location", "duplicate"]
    assert C.breakdown(C.reasons(df), 5) == {"tiles": 5, "kept": 1, "no_price": 1, "no_location": 1, "duplicate": 1,
                                             "unparsed": 1}
