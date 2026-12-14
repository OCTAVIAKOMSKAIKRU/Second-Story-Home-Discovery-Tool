"""Diagnose the scraper against live, robots-allowed area pages. Records structure; never commits page HTML.

Runs on manual maintenance runs. Every request goes through scraper/fetch.py, so it is paced, honest and checks
robots.txt first (the old version requested /for-sale/advanced-search directly, which robots.txt disallows;
found 14 Dec 2026). Nothing here is guessed: the first page is a suburb area page taken from a real listing URL
in data/listing_history.csv, and the town page is a link read from that page.

Prints for each page: outcome and HTTP status, tile count, tile classes, how many prices fall in the filter,
pagination links, and links to other area pages (towns, suburbs) with their ids. Full HTML goes to diag/,
which the workflow uploads as a short-lived artifact (not committed).
  DIAG_URLS   space-separated area URLs to check instead of the automatic ones
"""
import os
import re
import sys
from collections import Counter
from urllib.parse import urljoin, urlsplit

import pandas as pd
from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from scraper.fetch import OK, FetchConfig, PoliteFetcher  # noqa: E402
from scraper.scraper import Property24Scraper  # noqa: E402

SITE = "https://www.property24.com"
PRICE_FILTER = "sp=pf%3d300000%26pt%3d700000"     # same R300k-R700k band as run_scrape.PRICE_BAND
AREA = re.compile(r"^/for-sale/(?:[a-z0-9-]+/)?[a-z0-9-]+/gauteng/\d+$")   # suburb/town/gauteng/id or town/gauteng/id


def suburb_page_from_history(path="data/listing_history.csv"):
    urls = pd.read_csv(path)["URL"].dropna()
    areas = urls.str.extract(r"^(https://www\.property24\.com/for-sale/[^/]+/[^/]+/gauteng/\d+)/\d+")[0].dropna()
    return areas.value_counts().index[0]          # the suburb we have seen most listings in


def with_filter(url):
    return url + ("&" if "?" in url else "?") + PRICE_FILTER


def describe(url, result):
    print(f"== {url}\n   outcome {result.outcome}, HTTP {result.status}, attempts {result.attempts}, {result.note}")
    if result.outcome != OK:
        return []
    soup = BeautifulSoup(result.text, "html.parser")
    tiles = soup.select(".js_resultTile")
    classes = Counter(c for t in tiles for el in t.find_all(class_=True) for c in el["class"])
    print(f"   {len(tiles)} .js_resultTile; classes: " + ", ".join(f"{c}({n})" for c, n in classes.most_common(25)))
    parser = Property24Scraper.__new__(Property24Scraper)
    rows = [r for r in (parser.parse_listing(t) for t in tiles) if r]
    prices = [r["Price"] for r in rows if r["Price"]]
    in_band = sum(285_000 <= p <= 735_000 for p in prices)
    print(f"   parsed {len(rows)}/{len(tiles)}; prices in R300k-R700k (+-5%): {in_band}/{len(prices)}; "
          f"suburbs: {Counter(r['Suburb'] for r in rows).most_common(6)}")
    hrefs = {urlsplit(urljoin(SITE, a["href"])).path + ("?" + urlsplit(a["href"]).query if urlsplit(a["href"]).query else "")
             for a in soup.find_all("a", href=True)}
    paging = sorted(h for h in hrefs if re.search(r"/p\d+(\?|$)|[?&]Page=\d+", h))[:10]
    areas = sorted(h for h in hrefs if AREA.match(h.split("?")[0]))
    print(f"   pagination links: {paging or 'none found'}")
    print(f"   area links ({len(areas)}): {areas[:40]}")
    counts = [el.get_text(" ", strip=True) for el in soup.find_all(class_=re.compile("resultsCount|totalResults|p24_results", re.I))][:3]
    print(f"   result-count text: {counts or 'none found'}")
    return areas


def main():
    os.makedirs("diag", exist_ok=True)
    fetcher = PoliteFetcher(FetchConfig.from_env())
    planned = os.environ.get("DIAG_URLS", "").split()
    if not planned:
        planned = [with_filter(suburb_page_from_history())]
    seen = []
    for i, url in enumerate(planned):
        r = fetcher.get(url)
        areas = describe(url, r)
        if r.text:
            with open(f"diag/area{i + 1}.html", "w", encoding="utf-8") as f:
                f.write(r.text)
        seen.append(r.outcome)
        if i == 0 and not os.environ.get("DIAG_URLS"):
            towns = [a for a in areas if a.count("/") == 4]   # /for-sale/<town>/gauteng/<id>
            if towns:
                planned.append(with_filter(SITE + towns[0].split("?")[0]))
    print(f"diagnostic done: {len(planned)} page(s), outcomes {seen}, {fetcher.requests} request(s) incl. robots.txt")


if __name__ == "__main__":
    main()
