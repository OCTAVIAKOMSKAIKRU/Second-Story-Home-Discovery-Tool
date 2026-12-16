"""Bond and affordability arithmetic. Pure functions: no Streamlit, no I/O, fully unit-tested."""
from dataclasses import dataclass

from logic import assumptions as A


@dataclass(frozen=True)
class Buyer:
    gross_income: float          # gross monthly income, rand
    deposit: float = 0.0         # cash put down, rand
    monthly_extras: float = 0.0  # levies, rates, insurance the listing data does not carry
    rate_pct: float = A.DEFAULT_PRIME_RATE_PCT
    term_years: int = A.DEFAULT_TERM_YEARS
    current_rent: float = 0.0    # what the household pays in rent now, rand a month; 0 when not given


def monthly_repayment(principal, rate_pct, years):
    """Standard amortising bond repayment."""
    if principal <= 0:
        return 0.0
    n = years * 12
    r = rate_pct / 100 / 12
    if r == 0:
        return principal / n
    return principal * r / (1 - (1 + r) ** -n)


def principal_for_repayment(repayment, rate_pct, years):
    """Inverse of monthly_repayment: the largest loan a given monthly repayment services."""
    if repayment <= 0:
        return 0.0
    n = years * 12
    r = rate_pct / 100 / 12
    if r == 0:
        return repayment * n
    return repayment * (1 - (1 + r) ** -n) / r


def transfer_duty(price):
    duty = 0.0
    for threshold, base, rate in A.TRANSFER_DUTY_BRACKETS:
        if price > threshold:
            duty = base + rate * (price - threshold)
    return round(duty, 2)


def max_price(buyer):
    """The highest price the buyer stays within MAX_SHARE of income at, deposit included."""
    budget = A.MAX_SHARE * buyer.gross_income - buyer.monthly_extras
    return principal_for_repayment(budget, buyer.rate_pct, buyer.term_years) + buyer.deposit


def verdict(share):
    if share is None:
        return "unknown"
    if share <= A.COMFORTABLE_SHARE:
        return "comfortable"
    if share <= A.MAX_SHARE:
        return "stretch"
    return "over"


def assess(price, buyer):
    """Everything the app says about one price for one buyer. price None means unknown (POA)."""
    if price is None or not (A.MIN_VALID_PRICE <= price <= A.MAX_VALID_PRICE):
        return dict(price_known=False, verdict="unknown")
    loan = max(0.0, price - buyer.deposit)
    repay = monthly_repayment(loan, buyer.rate_pct, buyer.term_years)
    total = repay + buyer.monthly_extras
    share = total / buyer.gross_income if buyer.gross_income > 0 else None
    max_principal = principal_for_repayment(A.MAX_SHARE * buyer.gross_income - buyer.monthly_extras,
                                            buyer.rate_pct, buyer.term_years) if buyer.gross_income > 0 else 0.0
    duty = transfer_duty(price)
    return dict(
        price_known=True,
        loan=round(loan, 2),
        repayment=round(repay, 2),
        monthly_total=round(total, 2),
        share=None if share is None else round(share, 4),
        verdict=verdict(share),
        income_needed=round(total / A.MAX_SHARE, 2),
        deposit_gap=round(max(0.0, loan - max_principal), 2),   # extra deposit that brings it within MAX_SHARE
        transfer_duty=duty,
        upfront_cash=round(min(buyer.deposit, price) + duty, 2),  # excludes attorney and bond registration fees
        total_interest=round(repay * buyer.term_years * 12 - loan, 2),
    )


def first_home_finance_band(gross_income):
    """True when household income falls in the First Home Finance band (eligibility has other conditions)."""
    return A.FHF_MIN_INCOME <= gross_income <= A.FHF_MAX_INCOME


def rent_benchmark(price, province):
    """Phase 1 benchmark: an assumption, shown labelled, never used to rank."""
    return round(price * A.RENT_BENCHMARK_MONTHLY.get(province, A.RENT_BENCHMARK_DEFAULT), 2)
