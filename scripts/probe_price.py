"""One-off probe: print the price markup of the first search tiles (structure only, nothing saved)."""
import os
import sys

from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from run_scrape import BASE_URL  # noqa: E402
from scraper.scraper import Property24Scraper, parse_price  # noqa: E402

s = Property24Scraper(base_url=BASE_URL)
r = s.session.get(f"{BASE_URL}&Page=1", headers=s.headers, timeout=20)
tiles = BeautifulSoup(r.text, "html.parser").select(".js_resultTile")
print("HTTP", r.status_code, len(tiles), "tiles")
for t in tiles[:5]:
    for el in t.select(".p24_price, .p24_priceRange"):
        print("PRICE_TEXT", repr(el.get_text(" ", strip=False))[:300], "PARSED", parse_price(el.get_text(" ", strip=False)))
    print("---")
