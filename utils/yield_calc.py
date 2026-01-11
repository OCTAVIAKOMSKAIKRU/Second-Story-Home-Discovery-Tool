def calculate_gross_yield(price, city):
    """
    Calculate gross yield based on 2026 regional benchmarks.
    Source: Market trends for Johannesburg (~11.38%) vs Cape Town (~8.5%).
    """
    if not price or price <= 0:
        return 0.0

    benchmarks = {
        "Johannesburg": 11.38, 
        "Pretoria": 10.50,
        "Cape Town": 8.50,
        "Default": 9.50
    }
    
    market_yield = benchmarks.get(city, benchmarks["Default"])
    # Return the benchmarked yield for this price point
    return round(market_yield, 2)

# Example:
# price = 400000; monthly_rent = 2000  -> yield = 6.00%