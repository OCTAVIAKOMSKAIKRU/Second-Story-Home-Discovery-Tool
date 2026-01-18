import streamlit as st
import pandas as pd
import os
from scraper.scraper import Property24Scraper
from utils.map_utils import create_map

st.set_page_config(page_title="Second Story Home Discovery", layout="wide")
st.title("🇿🇦 Second Story: Home Discovery Tool")

DATA_FILE = "data/property24_listings.csv"
os.makedirs("data", exist_ok=True)

# 1. LOAD / SCRAPE DATA
if os.path.exists(DATA_FILE) and os.path.getsize(DATA_FILE) > 0:
    st.info("Using existing data. Delete CSV to refresh.")
    df = pd.read_csv(DATA_FILE)
else:
    with st.spinner("⏳ Scraping Phase 2 Data..."):
        scraper = Property24Scraper(
            # Using your Gauteng URL as base
            base_url="https://www.property24.com/for-sale/advanced-search/results?sp=cid%3d767%2c3%2c7%2c8%2c5%26pf%3d300000%26pt%3d700000&PropertyCategory=House%2cApartmentOrFlat",
            start_page=1, end_page=5
        )
        df = scraper.scrape()
        if not df.empty:
            df.to_csv(DATA_FILE, index=False)
            st.success(f"✅ Scraped {len(df)} listings successfully.")
        else:
            st.error("❌ No data found.")
            st.stop()

# 2. PHASE 2 CALCULATIONS (Rent & Yield)
if not df.empty:
    def get_rent_and_yield(row):
        price = row['Price']
        city = row['City']
        
        # 2026 BENCHMARKS
        # JHB/Gauteng: Higher yield (approx 11.4% annual / 0.95% monthly)
        # Cape Town: Lower yield (approx 9% annual / 0.75% monthly)
        if city == "Johannesburg":
            factor = 0.0095
        elif city == "Cape Town":
            factor = 0.0075
        else:
            factor = 0.0085 # Durban/Other
            
        rent = round(float(price * factor))
        yield_val = round((rent * 12 / price) * 100, 2) if price > 0 else 0
        return pd.Series([rent, yield_val])

    df[['Est_Monthly_Rent', 'Yield_Pct']] = df.apply(get_rent_and_yield, axis=1)

    # 3. FILTERS
    st.sidebar.header("Discovery Filters")
    suburbs = sorted(df['Suburb'].dropna().unique())
    sel_suburbs = st.sidebar.multiselect("Suburb:", suburbs)
    sel_resilient = st.sidebar.checkbox("Show Power Resilient Only")
    
    df_filt = df.copy()
    if sel_suburbs: df_filt = df_filt[df_filt['Suburb'].isin(sel_suburbs)]
    if sel_resilient: df_filt = df_filt[df_filt['Power_Resilient'] == "Yes"]

    # 4. DISPLAY ACTIONABLE DATA
    st.subheader(f"📊 {len(df_filt)} Listings")
    
    # Columns focused on user pain points
    show_cols = ['Title', 'Price', 'Suburb', 'City', 'Bedrooms', 'Bathrooms','Parking', 
                 'Est_Monthly_Rent', 'Yield_Pct', 'Power_Resilient', 'No_Transfer_Duty', 'Agent','URL' ]
    
    st.dataframe(df_filt[[c for c in show_cols if c in df_filt.columns]])

    # 5. MAP
    if st.button("Show Map") and not df_filt.empty:
        m = create_map(df_filt)
        st.components.v1.html(m._repr_html_(), height=600)