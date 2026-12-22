"""The Dataform SQL (warehouse/) must apply the same rules as the app. These tests fail when the two drift."""
import csv
import json
import re

from logic import assumptions as A
from logic import availability as AV
from logic import rents as R
from logic.location import PROVINCES, parse_location

JS = "warehouse/includes/homes.js"


def rules():
    text = open(JS).read()
    body = text.split("// RULES-JSON-START")[1].split("// RULES-JSON-END")[0]
    return json.loads(body.split("=", 1)[1].strip().rstrip(";"))


def test_numbers_match_the_app():
    r = rules()
    assert (r["MIN_VALID_PRICE"], r["MAX_VALID_PRICE"]) == (A.MIN_VALID_PRICE, A.MAX_VALID_PRICE)
    assert (r["MIN_RENT"], r["MAX_RENT"]) == (R.MIN_RENT, R.MAX_RENT)
    assert (r["MIN_SAMPLE"], r["MAX_AGE_DAYS"]) == (R.MIN_SAMPLE, R.MAX_AGE_DAYS)
    assert (r["FRESH_DAYS"], r["RECENT_DAYS"]) == (AV.FRESH_DAYS, AV.RECENT_DAYS)
    assert r["LEGACY_LAST_SEEN"] == AV.LEGACY_LAST_SEEN


def test_patterns_match_the_app():
    r = rules()
    assert r["HOME"] == R.HOME.pattern and r["NOT_HOME"] == R.NOT_HOME.pattern and r["STUDIO"] == R.STUDIO.pattern
    assert r["PROVINCES"] == list(PROVINCES)


def test_suburb_key_pattern_agrees_with_parse_location_on_every_real_url():
    # Python re and BigQuery RE2 agree on this pattern (no look-around or back-references).
    prov = "|".join(rules()["PROVINCES"])
    pat = re.compile(r"/([^/]+/[^/]+/(?:%s))(?:/|$)" % prov)
    with open("data/listing_history.csv") as f:
        urls = [row["URL"] for row in csv.DictReader(f)]
    assert urls
    for url in urls:
        path = re.match(r"^https?://[^/]+(/[^?#]*)", url)
        m = pat.search(path.group(1)) if path else None
        sql_key = m.group(1).replace("/", "|") if m else None
        loc = parse_location(url)
        assert sql_key == (loc["suburb_key"] if loc else None), url


def test_load_schemas_match_the_files_column_for_column():
    for data, schema in (("data/listing_history.csv", "schemas/listing_history.bq.json"),
                         ("data/rent_listings.csv", "schemas/rent_listings.bq.json")):
        with open(data) as f:
            header = next(csv.reader(f))
        assert header == [c["name"] for c in json.load(open(schema))], data
