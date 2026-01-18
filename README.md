Second Story: Home Discovery Tool 🇿🇦
This project transforms raw property listing data into actionable "decision intelligence" for South Africa's Gen Z and young professionals. It addresses the "anxiety triangle" of relocation: Affordability, Lifestyle, and Risk.

🚀 Phase 1: The "Data Engine" (Completed)
We have successfully stabilized the backend scraper and calculation logic to ensure data accuracy and relevance.

Key Improvements Implemented:
Robust Data Extraction:

Fixed the scraper to correctly parse both Standard and Promo/Pro listing tiles, ensuring we capture suburbs, bedrooms, and bathrooms that were previously returning as None or Unknown.

Implemented fallback logic to extract suburbs directly from listing titles (e.g., "2 Bedroom Apartment in Ferndale") when CSS selectors fail.

Added regex cleaning to handle developer pricing strings (e.g., converting 500000550000 to 500000).

Fixed the 1.5 vs 15 bathroom data error by updating regex to capture decimals.

Dynamic "Pain Point" Metrics:

Est. Monthly Rent: Automatically calculated using 2026 market benchmarks (0.95% of price for Gauteng, 0.75% for Cape Town).

Gross Yield: Computed dynamically to show investment potential immediately ((Rent * 12) / Price).

Power Resilience Scanner: Scans listing titles for keywords like "Solar," "Inverter," and "Backup" to flag load-shedding-proof homes.

No Transfer Duty: Identifies and flags properties that save first-time buyers upfront costs.

Regional Intelligence:

Implemented dynamic city detection (Johannesburg, Cape Town, Durban) based on suburb text to ensure yield calculations use the correct regional multiplier.

🗺️ Phase 2: The "Discovery Hub" (In Progress)
Phase 2 shifts focus from Data Collection to Visual Intelligence. We are building an interactive experience that allows users to explore "Neighborhood Vibe" and make safer decisions.

Core Features:
Interactive Map Overlay (Free Tier):

Geocoding: Convert scraped "Suburb, City" text into Latitude/Longitude coordinates using OpenStreetMap (Nominatim).

Visual Markers: Plot properties on a map with color-coding (e.g., Green for High Yield > 10%, Blue for Standard).

Hover Insights: Tooltips displaying Price, Rent, and Yield directly on the map.
