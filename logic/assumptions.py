"""Every number the app assumes rather than observes lives here, with where it came from.

The UI shows these to the user and lets them edit the rate. Values marked VERIFY
must be checked against the source before any public launch.
"""
# Prime lending rate, % a year. VERIFY against the SARB / your bank before launch:
# this is a placeholder default the user can edit, not a live rate.
DEFAULT_PRIME_RATE_PCT = 10.5
DEFAULT_TERM_YEARS = 20

# Affordability bands as a share of gross monthly income. 30% is the common South African
# bank guideline for a bond repayment; banks apply their own credit checks on top of it.
COMFORTABLE_SHARE = 0.25
MAX_SHARE = 0.30

# SARS transfer duty table for natural persons, 2025/26 (VERIFY on sars.gov.za each tax year).
# (threshold, base_duty, marginal_rate): duty = base + rate * (price - threshold)
TRANSFER_DUTY_BRACKETS = [
    (0, 0, 0.0),
    (1_210_000, 0, 0.03),
    (1_663_800, 13_614, 0.06),
    (2_329_300, 53_544, 0.08),
    (2_994_800, 106_784, 0.11),
    (13_310_000, 1_241_456, 0.13),
]
TRANSFER_DUTY_SOURCE = "SARS transfer duty table 2025/26 (verify each tax year)"

# Gross rental benchmark, monthly rent as a share of price. Carried over from Phase 1 and
# NOT verified against rental data: shown as an assumption, never used to rank or colour.
RENT_BENCHMARK_MONTHLY = {"Gauteng": 0.0095, "Western Cape": 0.0075}
RENT_BENCHMARK_DEFAULT = 0.0085

# A listing price outside this range is treated as unknown (POA, or a mis-parsed string).
MIN_VALID_PRICE = 50_000
MAX_VALID_PRICE = 50_000_000
