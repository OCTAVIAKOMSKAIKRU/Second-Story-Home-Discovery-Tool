import pandas as pd
import os
from scraper.scraper import Property24Scraper

DATA_DIR = "data"
RAW_DATA = os.path.join(DATA_DIR, "property24_listings.csv")
SUMMARY_DATA = os.path.join(DATA_DIR, "market_summary.csv")

def generate_insights(df):
    """Aggregates data to show market health by city."""
    return df.groupby('City').agg({
        'Price': 'mean',
        'Yield_Pct': 'mean',
        'Power_Resilient': lambda x: (x == 'Yes').mean() * 100
    }).round(2).reset_index()

def main():
    os.makedirs(DATA_DIR, exist_ok=True)
    
    # Target: First-time buyer bracket R700k - R1.5m
    scraper = Property24Scraper(
        base_url="https://www.property24.com/for-sale/advanced-search/results?sp=pf%3d700000%26pt%3d1500000",
        start_page=1, 
        end_page=3
    )
    
    print("🚀 Running Phase 2 Pipeline...")
    df = scraper.scrape()
    
    if not df.empty:
        df.to_csv(RAW_DATA, index=False)
        summary = generate_insights(df)
        summary.to_csv(SUMMARY_DATA, index=False)
        print("✅ Data and Market Summary saved.")

if __name__ == "__main__":
    main()