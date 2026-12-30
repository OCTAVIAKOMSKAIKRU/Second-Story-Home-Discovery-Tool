import logging
import re

import pandas as pd
from bs4 import BeautifulSoup

from scraper import raw_store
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


def microdata_price(content):
    """The schema.org offer price a tile carries in its content attribute; a range arrives as two amounts joined
    (450000450000), keep the first. 0 when there is none."""
    raw = re.sub(r"\D", "", content or "")
    if not raw:
        return 0
    return int(raw[: len(raw) // 2]) if len(raw) >= 10 else int(raw)


# Cross-check: the price the page shows a person against the schema.org price it gives machines. They are two
# separate renderings of one value, so they disagree only when the layout or the parser has changed. They agreed on
# all 35 regular tiles of a live sale page and a live rental page on 30 Dec 2026. Development tiles (a price range)
# are left out.
CROSSCHECK_MIN_TILES = 10
CROSSCHECK_MAX_MISMATCH = 0.2


def crosscheck(tiles):
    """{'checked': n, 'mismatched': m, 'no_microdata': k, 'examples': [...]} over the regular tiles of a page."""
    out = {"checked": 0, "mismatched": 0, "no_microdata": 0, "examples": []}
    for item in tiles:
        if "p24_development" in (item.get("class") or []):
            continue
        el = item.select_one(".p24_price, .p24_priceRange")
        shown = parse_price(el.get_text(" ", strip=False)) if el is not None else 0
        md_el = item.select_one("[itemprop=price]")
        md = microdata_price(md_el.get("content")) if md_el is not None else 0
        if not md:
            out["no_microdata"] += bool(shown)
            continue
        if not shown:
            continue
        out["checked"] += 1
        if md != shown:
            out["mismatched"] += 1
            if len(out["examples"]) < 3:
                out["examples"].append({"shown": shown, "microdata": md})
    return out


def add_crosscheck(total, part):
    for k in ("checked", "mismatched", "no_microdata"):
        total[k] = total.get(k, 0) + part[k]
    total["examples"] = (total.get("examples", []) + part["examples"])[:3]
    return total


def crosscheck_problems(cc):
    """Gate problems from a run's cross-check: too many shown prices disagree with the page's own structured data."""
    checked, bad = (cc or {}).get("checked", 0), (cc or {}).get("mismatched", 0)
    if checked >= CROSSCHECK_MIN_TILES and bad / checked > CROSSCHECK_MAX_MISMATCH:
        return [f"crosscheck: {bad} of {checked} shown prices differ from the page's schema.org price "
                f"(e.g. {cc.get('examples', [])[:2]}): the layout or the parser may have changed"]
    return []



class Property24Scraper:
    def __init__(self, base_url, start_page=1, end_page=1, fetcher=None, page_urls=None):
        self.base_url = base_url
        # page_urls: a fixed list of addresses (e.g. area pages); page n is page_urls[n - 1].
        # Without it, page n is the base_url search with &Page=n.
        self.page_urls = list(page_urls or [])
        self.start_page = start_page
        self.end_page = end_page
        # An honest, identifying User-Agent, set in scraper/fetch.py. A random browser string disguises the bot,
        # which conflicts with sourcing data we can defend (docs/DATA_SOURCING.md). If a site refuses, we ask.
        self.fetcher = fetcher or PoliteFetcher()
        self.session = self.fetcher.session
        self.headers = self.fetcher.headers

    def page_url(self, page):
        if self.page_urls:
            return self.page_urls[page - 1]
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
                    price = microdata_price(raw)
                else:
                    price = parse_price(price_elem.get_text(" ", strip=False))

            # --- 4. AGENT: not collected. Agent names are personal information (POPIA) and no feature
            # uses them; buyers contact the agent on the listing page (docs/DATA_SOURCING.md).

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
                "URL": url,
                "Listing_Status": status,
                "Price_Reduced": reduced,
            }
        except Exception:
            return None

    def scrape(self, pages=None, ledger=None, raw_dir=None):
        """Fetch and parse the given pages (default start_page..end_page) politely.

        Stops early, keeping what it has, when robots.txt disallows a planned page, when
        max_consecutive_refusals pages in a row fail (the site is saying no: we stop asking), or when the
        run budget is spent. Every planned page gets exactly one outcome in the ledger.

        raw_dir: when given (with a ledger), each fetched page is also saved there, redacted, before it is parsed
        (scraper/raw_store.py). Saving never stops the run."""
        pages = list(pages or range(self.start_page, self.end_page + 1))
        cfg = self.fetcher.config
        listings, records, in_a_row, stop = [], [], 0, ""
        checks = {"checked": 0, "mismatched": 0, "no_microdata": 0, "examples": []}
        for page in pages:
            if stop or self.fetcher.over_budget():
                stop = stop or f"run budget of {cfg.budget_s:.0f} s spent"
                records.append(PageRecord(page, NOT_ATTEMPTED, note=stop, url=self.page_url(page)))
                continue
            r = self.fetch_page(page)
            rec = PageRecord(page, r.outcome, r.status, r.attempts, round(r.waited_s, 1), note=r.note, url=r.url)
            records.append(rec)
            if r.outcome == DISALLOWED:
                stop = f"robots.txt disallows this page ({r.note})"
                continue
            if r.outcome in (REFUSED, ERROR):
                in_a_row += 1
                if in_a_row >= cfg.max_consecutive_refusals:
                    stop = f"{in_a_row} pages refused in a row: stopped asking"
                continue
            in_a_row = 0
            if raw_dir and ledger is not None:
                try:
                    raw_store.save(raw_dir, ledger.run_id, page, r.url, r.text)
                except Exception as e:   # a copy we could not keep must never cost the run itself
                    log.warning("raw capture of page %s failed: %s", page, e)
            tiles = BeautifulSoup(r.text, "html.parser").select(".js_resultTile")
            rec.tiles = len(tiles)
            add_crosscheck(checks, crosscheck(tiles))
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
            ledger.crosscheck = checks
        if stop:
            log.warning("stopped early: %s", stop)
        return pd.DataFrame(listings)
