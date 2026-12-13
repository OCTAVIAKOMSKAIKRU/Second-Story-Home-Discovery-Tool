"""Diagnose the scraper against the live page: records page structure, never commits page HTML.

Prints, per page, the HTTP status and tile count, and for the first tiles the
class names present and the text of any location-like element. Full HTML goes to
diag/ which the workflow uploads as a short-lived artifact (not committed).
"""
import os
import re
import sys
from collections import Counter

from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from run_scrape import BASE_URL  # noqa: E402
from scraper.scraper import Property24Scraper  # noqa: E402

os.makedirs("diag", exist_ok=True)
s = Property24Scraper(base_url=BASE_URL)
for page in (1, 2):
    resp = s.session.get(f"{BASE_URL}&Page={page}", headers=s.headers, timeout=15)
    html = resp.text
    with open(f"diag/page{page}.html", "w", encoding="utf-8") as f:
        f.write(html)
    soup = BeautifulSoup(html, "html.parser")
    tiles = soup.select(".js_resultTile")
    print(f"== page {page}: HTTP {resp.status_code}, {len(html)} bytes, {len(tiles)} .js_resultTile")
    classes = Counter(c for t in tiles for el in t.find_all(class_=True) for c in el["class"])
    print("   classes in tiles:", ", ".join(f"{c}({n})" for c, n in classes.most_common(45)))
    for t in tiles[:4]:
        loc = [el.get_text(" ", strip=True) for el in t.find_all(class_=re.compile("location|suburb|address", re.I))]
        title = t.select_one(".p24_title, .p24_description")
        print("   tile:", "| title:", title.get_text(" ", strip=True)[:60] if title else None,
              "| location-like:", loc[:3], "| href:", (t.select_one("a") or {}).get("href", "")[:90])
    other = Counter(c for el in soup.find_all(class_=re.compile("tile|listing|result", re.I)) for c in el["class"])
    print("   page-wide tile/listing/result classes:", ", ".join(f"{c}({n})" for c, n in other.most_common(20)))
