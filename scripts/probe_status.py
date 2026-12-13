"""One-off probe: how does the portal mark a listing as removed, sold or under offer?

Fetches the first search page and a handful of listing pages (old and new) at a low
rate and prints only structure: HTTP status, final URL, and short text around
status words. No HTML is saved or committed.
"""
import os
import re
import sys
import time

import pandas as pd
from bs4 import BeautifulSoup

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from run_scrape import BASE_URL  # noqa: E402
from scraper.scraper import Property24Scraper  # noqa: E402

WORDS = re.compile(r"no longer available|under offer|offer pending|sold|reduced|new listing|on show|withdrawn", re.I)
s = Property24Scraper(base_url=BASE_URL)


def get(url):
    time.sleep(4)
    r = s.session.get(url, headers=s.headers, timeout=20, allow_redirects=True)
    hops = " -> ".join(f"{h.status_code}:{h.headers.get('Location', '')[:80]}" for h in r.history)
    return r, hops


r, hops = get(f"{BASE_URL}&Page=1")
soup = BeautifulSoup(r.text, "html.parser")
tiles = soup.select(".js_resultTile")
print(f"== search: HTTP {r.status_code}, {len(tiles)} tiles, redirects [{hops}]")
for t in tiles:
    hits = sorted({m.group(0).lower() for m in WORDS.finditer(t.get_text(" ", strip=True))})
    cls = sorted({c for el in t.find_all(class_=True) for c in el["class"]
                  if re.search(r"offer|sold|status|badge|banner|flag|label", c, re.I)})
    if hits or cls:
        print("   tile", (t.select_one("a") or {}).get("href", "")[:70], "| words:", hits, "| classes:", cls)

new = ["https://www.property24.com" + (t.select_one("a") or {}).get("href", "").split("?")[0] for t in tiles[:3]]
old = pd.read_csv("data/property24_listings.csv")["URL"].str.split("?").str[0].drop_duplicates().head(4).tolist()
for label, url in [("new", u) for u in new] + [("old", u) for u in old]:
    try:
        r, hops = get(url)
    except Exception as exc:  # network or block
        print(f"== {label} {url[:90]} ERROR {exc}")
        continue
    soup = BeautifulSoup(r.text, "html.parser")
    title = (soup.title.get_text(strip=True) if soup.title else "")[:90]
    print(f"== {label} HTTP {r.status_code} final={r.url[:100]} redirects=[{hops}] title={title!r}")
    seen = set()
    for el in soup.find_all(string=WORDS):
        txt = " ".join(el.strip().split())[:110]
        parent = el.parent
        cls = ".".join(parent.get("class", [])) if parent else ""
        key = (txt.lower(), cls)
        if txt and key not in seen and len(seen) < 8:
            seen.add(key)
            print(f"     <{parent.name if parent else '?'} class={cls[:60]}> {txt}")
