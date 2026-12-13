"""Snapshot validation gates, shared by the scheduled scrape and the app's loader."""
from logic import assumptions as A

REQUIRED_COLUMNS = [
    "Title", "Price", "Suburb", "City", "Bedrooms", "Bathrooms", "Parking",
    "Power_Resilient", "No_Transfer_Duty", "Agent", "URL",
]
MIN_ROWS = 20                 # fewer listings than this means the page layout or access broke
MAX_BAD_PRICE_SHARE = 0.25    # share of rows with an unusable price we tolerate
MAX_UNKNOWN_SUBURB_SHARE = 0.25


def validate(df):
    """Return a list of gate failures; empty means the snapshot is safe to save."""
    if df.empty:
        return ["scrape returned 0 rows: site unreachable, blocked, or page layout changed"]
    missing = [c for c in REQUIRED_COLUMNS if c not in df.columns]
    if missing:
        return [f"missing columns: {missing}"]
    problems = []
    if len(df) < MIN_ROWS:
        problems.append(f"only {len(df)} rows (minimum {MIN_ROWS})")
    bad_price = (~df["Price"].between(A.MIN_VALID_PRICE, A.MAX_VALID_PRICE)).mean()
    unknown_suburb = (df["Suburb"] == "Unknown").mean()
    if bad_price > MAX_BAD_PRICE_SHARE:
        problems.append(f"{bad_price:.0%} of rows have no usable price (POA or outside R{A.MIN_VALID_PRICE:,}-R{A.MAX_VALID_PRICE:,})")
    if unknown_suburb > MAX_UNKNOWN_SUBURB_SHARE:
        problems.append(f"{unknown_suburb:.0%} of rows have suburb 'Unknown'")
    return problems
