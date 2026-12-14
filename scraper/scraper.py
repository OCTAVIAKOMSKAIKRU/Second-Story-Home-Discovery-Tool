import logging
import re

import pandas as pd
from bs4 import BeautifulSoup

from scraper.fetch import DISALLOWED, ERROR, NOT_ATTEMPTED, OK, REFUSED, PoliteFetcher
from scraper.ledger import PageRecord
from logic.availability import tile_status
from logic.location import parse_location

log = logging.getLogger("scrape")
# The first rand amount: "R 699 000" or "R699,000". Stripping every non-digit glued other numbers in the
# element onto the price (R 699 000 + "1" -> 6 990 001, seen 13 Dec 2026), so match the amount itself.
_AMOUNT = re.compile(r"R\s*(\d{1,3}(?:[\s\u00a0,]\d{3})+|\d{4,})")


def parse_price(text):
    """Price in rand from a price element's text; 0 for POA, 'request price' or no amount."""
    t = (text or "").upper()
    if "POA" in t or "REQUEST PRICE" in t:
        return 0
    m = _AMOUNT.search(text or "")
    return int(re.sub(r"\D", "", m.group(1))) if m else 0



def rotated_pages(n_pages, day_number, start=None):
    """Pages 1..n in an order that starts somewhere new each day.

    When only the first page or two get through, a fixed order would only ever see page 1. Starting on
    page (day mod n)+1 means every page is first in line once every n days, so each listing is seen at
    least every n days: inside the 7-day "seen recently" window (logic/availability.RECENT_DAYS) for n <= 7.
    `start` (1-based) overrides the rotation, e.g. to re-run one page by hand."""
    first = (start - 1) if start else day_number % n_pages
    return [(first + i) % n_pages + 1 for i in range(n_pages)]


class Property24Scraper:
    def __init__(self, base_url, start_page=1, end_page=1, fetcher=None):
        self.base_url = base_url
        self.start_page = start_page
        self.end_page = end_page
        # An honest, identifying User-Agent, set in scraper/fetch.py. A random browser string disguises the bot,
        # which conflicts with sourcing data we can defend (docs/DATA_SOURCING.md). If a site refuses, we ask.
        self.fetcher = fetcher or PoliteFetcher()
        self.session = self.fetcher.session
        self.headers = self.fetcher.headers

    def page_url(self, page):
        return f"{self.base_url}&Page={page}"

    def fetch_page(self, page):
        result = self.fetcher.get(self.page_url(page))
        if result.outcome != OK:
            log.warning("page %s not fetched: %s %s", page, result.outcome, result.note)
        return result

    def parse_listing(self, item):
        try:
            # --- 1. TITLE, URL & SUBURB ---
            # Handle standard titles vs Development titles
            title_elem = item.select_one(".p24_title") or item.select_one(".p24_description") or item.select_one("h1")
            title = title_elem.text.strip() if title_elem else "Unknown Listing"
            title = " ".join(title.split()) # Clean up double spaces/newlines
            url = "https://www.property24.com" + item.select_one("a")['href']

            # .p24_location no longer exists (checked 2026-12-13). The URL path carries the
            # portal's own suburb/town/province; the title ("... in Ferndale") is the fallback.
            loc = parse_location(url)
            title_suburb = re.search(r"\bin ([A-Z][\w' -]+?)(?:\s+\d|$)", title)
            suburb = loc["suburb"] if loc else (title_suburb.group(1).strip() if title_suburb else "Unknown")

            # --- 2. FEATURES (Bedrooms, Bathrooms, Parking) ---
            def get_feature_value(title_attr):
                feature_container = item.find("span", attrs={"title": re.compile(title_attr, re.I)})
                if feature_container:
                    val_span = feature_container.find("span")
                    if val_span:
                        val_text = val_span.get_text(strip=True)
                        # Fixed regex to capture 1.5 and single digits
                        clean_val = re.findall(r"\d+\.\d+|\d+", val_text)
                        return float(clean_val[0]) if clean_val else 0.0
                return 0.0

            beds = get_feature_value("Bedrooms")
            baths = get_feature_value("Bathrooms")
            parking = get_feature_value("Parking|Garage")

            # --- 3. PRICE ---
            price_elem = item.select_one(".p24_price, .p24_priceRange")
            price = 0
            if price_elem is not None:
                raw = re.sub(r"\D", "", price_elem.get("content") or "")
                if raw:
                    # Microdata amount; a range arrives as two amounts joined (450000450000), keep the first.
                    price = int(raw[: len(raw) // 2]) if len(raw) >= 10 else int(raw)
                else:
                    price = parse_price(price_elem.get_text(" ", strip=False))

            # --- 4. AGENCY / AGENT ---
            agent_name = "N/A"
            agent_elem = item.select_one(".p24_brandingAgentName")
            if agent_elem:
                agent_name = agent_elem.text.strip()
            else:
                # Check for Agency Logo Alt text or Meta name
                agency_img = item.select_one(".p24_branding img")
                if agency_img and agency_img.get("alt"):
                    agent_name = agency_img.get("alt").strip()
                else:
                    meta_agency = item.select_one('meta[itemprop="name"]')
                    if meta_agency:
                        agent_name = meta_agency.get("content").strip()

            # --- 5. RESILIENCE & CITY ---
            listing_text = item.get_text(" ", strip=True).lower()
            full_loc = (suburb + " " + title).lower()
            
            if loc:
                city = loc["town"]
            elif any(x in full_loc for x in ["cape town", "western cape", "sea point"]):
                city = "Cape Town"
            else:
                city = "Johannesburg"

            resilient = "Yes" if any(w in listing_text for w in ["solar", "inverter", "backup", "battery"]) else "No"
            duty_free = "Yes" if item.select_one(".p24_noTransferDutyBadge") else "No"
            # Status guardrail: the tile's own words and badges (probe 2026-12-13 found p24_reducedBanner;
            # sold / under-offer wording is matched generically in case the portal shows it).
            classes = [c for el in item.find_all(class_=True) for c in el["class"]]
            status = tile_status(item.get_text(" ", strip=True), classes)
            reduced = "Yes" if item.select_one(".p24_reducedBanner") else "No"

            return {
                "Title": title,
                "Price": price,
                "Suburb": suburb,
                "City": city,
                "Bedrooms": beds,
                "Bathrooms": baths,
                "Parking": parking,
                "Power_Resilient": resilient,
                "No_Transfer_Duty": duty_free,
                "Agent": agent_name,
                "URL": url,
                "Listing_Status": status,
                "Price_Reduced": reduced,
            }
        except Exception:
            return None

    def scrape(self, pages=None, ledger=None):
        """Fetch and parse the given pages (default start_page..end_page) politely.

        Stops early, keeping what it has, when robots.txt disallows the search, when
        max_consecutive_refusals pages in a row fail (the site is saying no: we stop asking), or when the
        run budget is spent. Every planned page gets exactly one outcome in the ledger."""
        pages = list(pages or range(self.start_page, self.end_page + 1))
        cfg = self.fetcher.config
        listings, records, in_a_row, stop = [], [], 0, ""
        for page in pages:
            if stop or self.fetcher.over_budget():
                stop = stop or f"run budget of {cfg.budget_s:.0f} s spent"
                records.append(PageRecord(page, NOT_ATTEMPTED, note=stop))
                continue
            r = self.fetch_page(page)
            rec = PageRecord(page, r.outcome, r.status, r.attempts, round(r.waited_s, 1), note=r.note)
            records.append(rec)
            if r.outcome == DISALLOWED:
                stop = f"robots.txt disallows the search ({r.note})"
                continue
            if r.outcome in (REFUSED, ERROR):
                in_a_row += 1
                if in_a_row >= cfg.max_consecutive_refusals:
                    stop = f"{in_a_row} pages refused in a row: stopped asking"
                continue
            in_a_row = 0
            tiles = BeautifulSoup(r.text, "html.parser").select(".js_resultTile")
            rec.tiles = len(tiles)
            for item in tiles:
                listing = self.parse_listing(item)
                if listing:
                    listings.append(listing)
        if ledger is not None:
            ledger.pages = records
            ledger.stop_reason = stop
            ledger.tiles_seen = sum(p.tiles for p in records)
            ledger.rows_parsed = len(listings)
            ledger.rows_parse_failed = ledger.tiles_seen - len(listings)
        if stop:
            log.warning("stopped early: %s", stop)
        return pd.DataFrame(listings)
