from streamlit.testing.v1 import AppTest

from logic.affordability import Buyer, max_price
from logic.listings import load, suburbs, with_affordability


def test_snapshot_loads_with_locations():
    df = load()
    assert len(df) > 0 and df["listing_id"].is_unique
    assert df["suburb_key"].notna().all()


def test_ranking_puts_cheapest_fitting_homes_first():
    b = Buyer(gross_income=25_000, deposit=30_000, monthly_extras=1_200)
    r = with_affordability(load(), b)
    known = r[r["verdict"] != "unknown"]
    assert known["verdict"].iloc[0] == "comfortable"
    assert r["verdict"].iloc[-1] in ("unknown", "over")
    s = suburbs(load(), b)
    assert (s["within_budget"] <= s["priced"]).all()
    assert s["within_budget"].sum() == (r["price"] <= max_price(b)).sum()


def test_app_boots_and_budget_flow_works():
    at = AppTest.from_file("../app.py", default_timeout=60).run()
    assert not at.exception
    at.number_input[0].set_value(25_000)
    at.button[0].click().run()  # the form's submit button
    assert not at.exception
    assert at.session_state["buyer"].gross_income == 25_000


def test_old_streamlit_gets_a_clear_message(monkeypatch):
    import streamlit
    monkeypatch.setattr(streamlit, "__version__", "1.40.0")
    at = AppTest.from_file("../app.py", default_timeout=60).run()
    assert not at.exception
    assert "needs Streamlit 1.68" in at.error[0].value and "conda activate homes" in at.error[0].value
