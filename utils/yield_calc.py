def estimate_monthly_rent(price, city):
    """Benchmarks based on 2026 South African rental market."""
    if city == "Johannesburg":
        return round(price * 0.0095, 2) # Higher yields (~11.4%)
    elif city == "Cape Town":
        return round(price * 0.0075, 2) # Lower yields, higher capital growth (~9%)
    else:
        return round(price * 0.0085, 2) # Durban/Other (~10%)

def calculate_gross_yield(price, estimated_rent):
    """Calculates the percentage return on the purchase."""
    if price > 0:
        return round(((estimated_rent * 12) / price) * 100, 2) if price > 0 else 0.0

# Example:
# price = 400000; monthly_rent = 2000  -> yield = 6.00%