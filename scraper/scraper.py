import time, random, re, requests
from bs4 import BeautifulSoup
import pandas as pd
from fake_useragent import UserAgent
from utils.yield_calc import calculate_gross_yield

class Property24Scraper:
    def __init__(self, base_url, start_page=1, end_page=2):
        self.base_url = base_url
        self.start_page = start_page
        self.end_page = end_page
        self.session = requests.Session()
        self.headers = {'User-Agent': UserAgent().random}

    def parse_listing(self, item):
        try:
            # Basic Data Extraction
            title_elem = item.select_one(".p24_title")
            price_elem = item.select_one(".p24_price")
            suburb_elem = item.select_one(".p24_location")
            
            price = int(re.sub(r"[^\d]", "", price_elem.text)) if price_elem else 0
            suburb = suburb_elem.text.strip() if suburb_elem else "Unknown"
            
            # Identify City for Yield Benchmarking
            city = "Cape Town" if "western-cape" in self.base_url.lower() else "Johannesburg"

            # 2026 Resilience Check: Scanning for backup power keywords
            description = item.select_one(".p24_description").text.lower() if item.select_one(".p24_description") else ""
            resilient = any(word in description for word in ["solar", "inverter", "backup", "lithium", "off-grid"])

            # Phase 2 Dynamic Yield Calculation
            yield_val = calculate_gross_yield(price, city)

            return {
                "Title": title_elem.text.strip() if title_elem else "Property",
                "Price": price,
                "Suburb": suburb,
                "City": city,
                "Yield_Pct": yield_val,
                "Power_Resilient": "Yes" if resilient else "No",
                "URL": "https://www.property24.com" + item.select_one("a")['href'],
                "Last_Updated": time.strftime("%Y-%m-%d")
            }
        except Exception as e:
            return None

    def scrape(self):
        all_listings = []
        for page in range(self.start_page, self.end_page + 1):
            url = f"{self.base_url}&Page={page}"
            resp = self.session.get(url, headers=self.headers)
            soup = BeautifulSoup(resp.text, 'html.parser')
            for item in soup.select(".js_resultTile"):
                listing = self.parse_listing(item)
                if listing: all_listings.append(listing)
        return pd.DataFrame(all_listings)