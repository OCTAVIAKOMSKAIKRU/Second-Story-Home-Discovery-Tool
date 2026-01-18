# Second Story: Home Discovery Tool 🇿🇦

**Turning property listings into decision intelligence for South Africa's Next Gen.**

This project moves beyond standard property search by addressing the "anxiety triangle" of relocation: **Affordability**, **Lifestyle**, and **Risk** (Load-shedding/Safety).

---

## 🚀 Phase 1: The "Data Engine" (Completed)

We have successfully stabilized the backend scraper and calculation logic to ensure data accuracy and relevance.

### **Key Improvements Implemented**

#### **1. Robust Data Extraction**

* **Universal Tile Parsing:** Fixed the scraper to correctly parse both **Standard** and **Promo/Pro** listing tiles, solving the issue where suburbs and features returned as `None` or `Unknown`.
* **Smart Fallbacks:** Implemented logic to extract suburbs directly from listing titles (e.g., "2 Bedroom Apartment in **Ferndale**") when CSS selectors fail.
* **Clean Pricing:** Added regex cleaning to handle complex developer pricing strings (e.g., converting `500000550000` to a usable `500000`).
* **Data Integrity:** Fixed the "1.5 Bathrooms" bug where decimals were being read as integers (e.g., `15`).

#### **2. Dynamic "Pain Point" Metrics**

* **📉 Est. Monthly Rent:** Automatically calculated using 2026 market benchmarks (0.95% of price for Gauteng, 0.75% for Cape Town).
* **📈 Gross Yield:** Computed dynamically to show investment potential immediately (`(Rent * 12) / Price`).
* **🔦 Power Resilience Scanner:** Scans listing titles for keywords like "Solar," "Inverter," and "Backup" to flag load-shedding-proof homes.
* **💰 No Transfer Duty:** Identifies and flags properties that save first-time buyers significant upfront costs.

#### **3. Regional Intelligence**

* **Dynamic City Detection:** Automatically categorizes listings into **Johannesburg**, **Cape Town**, or **Durban** based on suburb text to ensure yield calculations use the correct regional multiplier.

---

## 🗺️ Phase 2: The "Discovery Hub" (In Progress)

Phase 2 shifts focus from **Data Collection** to **Visual Intelligence**. We are building an interactive experience that allows users to explore "Neighborhood Vibe" and make safer decisions.

### **Core Features Roadmap**

#### **1. Interactive Map Overlay (Free Tier)**

* **Geocoding:** Convert scraped "Suburb, City" text into Latitude/Longitude coordinates using OpenStreetMap (Nominatim).
* **Visual Markers:** Plot properties on a map with color-coding to highlight opportunities:
* 🟢 **Green:** High Yield (>10%)
* 🔵 **Blue:** Standard Listing


* **Hover Insights:** Tooltips displaying Price, Rent, and Yield directly on the map.

#### **2. Advanced "Neighborhood Vibe" (Future API Integration)**

* **Commute Calculators:** (Requires Google Maps API) Calculate drive times to major hubs like Sandton, CBD, or Century City during peak traffic.
* **Lifestyle POIs:** (Requires Places API) Show proximity to essential Gen Z amenities like **Gautrain stations**, **coffee shops**, and **coworking spaces**.

#### **3. Smart Filtering & UX**

* **"Safe Move" Indicators:** Filter listings specifically for security features (24h guards, boomed areas).
* **Affordability Score:** A CMS-driven detail page that compares the estimated bond repayment vs. the potential rental income.

---

### **How to Run (Phase 1)**

1. **Install Dependencies:**
```bash
pip install streamlit pandas beautifulsoup4 requests fake_useragent folium geopy

```


2. **Run the Dashboard:**
```bash
streamlit run app.py

```


*This will trigger the scraper, generate the dataset, and launch the interactive dashboard.*
