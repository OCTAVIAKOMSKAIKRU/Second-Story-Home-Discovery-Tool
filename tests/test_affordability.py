import math

import pytest

from logic import assumptions as A
from logic.affordability import Buyer, assess, first_home_finance_band, max_price, monthly_repayment, principal_for_repayment, transfer_duty, verdict


def test_repayment_matches_textbook_value():
    # R1,000,000 at 12% over 20 years: the standard published figure is R11,010.86.
    assert monthly_repayment(1_000_000, 12, 20) == pytest.approx(11_010.86, abs=0.01)


def test_repayment_zero_rate_and_zero_principal():
    assert monthly_repayment(240_000, 0, 20) == pytest.approx(1_000)
    assert monthly_repayment(0, 10, 20) == 0


def test_principal_is_inverse_of_repayment():
    for p in (300_000, 650_000, 2_000_000):
        assert principal_for_repayment(monthly_repayment(p, 10.5, 20), 10.5, 20) == pytest.approx(p, rel=1e-9)


@pytest.mark.parametrize("price,duty", [
    (700_000, 0), (1_210_000, 0), (1_300_000, 2_700), (1_663_800, 13_614), (2_000_000, 13_614 + 0.06 * 336_200),
])
def test_transfer_duty_brackets(price, duty):
    assert transfer_duty(price) == pytest.approx(duty)


def test_verdict_bands():
    assert verdict(None) == "unknown"
    assert verdict(A.COMFORTABLE_SHARE) == "comfortable"
    assert verdict(A.MAX_SHARE) == "stretch"
    assert verdict(A.MAX_SHARE + 0.0001) == "over"


def test_assess_unknown_price_is_not_zero():
    b = Buyer(gross_income=25_000)
    assert assess(None, b)["verdict"] == "unknown"
    assert assess(0, b)["price_known"] is False          # POA must never look free
    assert assess(9_869_001_979_000, b)["price_known"] is False  # concatenated-price bug


def test_assess_figures_are_consistent():
    b = Buyer(gross_income=30_000, deposit=50_000, monthly_extras=1_500, rate_pct=11, term_years=20)
    r = assess(600_000, b)
    assert r["loan"] == 550_000
    assert r["monthly_total"] == pytest.approx(r["repayment"] + 1_500, abs=0.01)
    assert r["share"] == pytest.approx(r["monthly_total"] / 30_000, abs=1e-4)
    assert r["income_needed"] == pytest.approx(r["monthly_total"] / A.MAX_SHARE, abs=0.05)
    assert r["upfront_cash"] == 50_000  # no duty under the threshold


def test_deposit_gap_brings_share_to_the_limit():
    b = Buyer(gross_income=15_000, deposit=0, monthly_extras=1_000)
    r = assess(700_000, b)
    assert r["verdict"] == "over" and r["deposit_gap"] > 0
    fixed = assess(700_000, Buyer(gross_income=15_000, deposit=r["deposit_gap"], monthly_extras=1_000))
    assert fixed["share"] == pytest.approx(A.MAX_SHARE, abs=1e-4)


def test_max_price_sits_exactly_on_the_limit():
    b = Buyer(gross_income=25_000, deposit=30_000, monthly_extras=1_200)
    assert assess(max_price(b), b)["share"] == pytest.approx(A.MAX_SHARE, abs=1e-4)
    assert not math.isnan(max_price(b))


def test_first_home_finance_band_edges():
    assert not first_home_finance_band(3_500)
    assert first_home_finance_band(3_501) and first_home_finance_band(22_000)
    assert not first_home_finance_band(22_001)
