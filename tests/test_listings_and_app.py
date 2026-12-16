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


def _cached_functions(path):
    import ast
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and any("cache_data" in ast.unparse(d) for d in node.decorator_list):
            yield node


def test_cached_loaders_hash_their_file_stamp():
    # st.cache_data skips arguments whose names start with "_", so a stamp passed
    # as "_stamp" never changes the cache key and the app serves stale data.
    from pathlib import Path
    found = {f.name: [a.arg for a in f.args.args] for f in _cached_functions(Path(__file__).parent.parent / "app.py")}
    assert {"_load", "_profile", "_stations", "_shapes"} <= found.keys()
    for name, params in found.items():
        assert not any(p.startswith("_") for p in params), f"{name}{tuple(params)}: underscore args aren't hashed"


def test_stamped_cache_refreshes_when_the_file_changes(tmp_path):
    import os
    import streamlit as st
    data = tmp_path / "listings.csv"
    data.write_text("old")

    @st.cache_data(show_spinner=False)
    def read(stamp):
        return data.read_text()

    def stamp():
        return (os.path.getmtime(data),)

    try:
        assert read(stamp()) == "old"
        data.write_text("new")
        os.utime(data, (stamp()[0] + 60, stamp()[0] + 60))  # a later mtime, as the nightly rewrite gives
        assert read(stamp()) == "new"
    finally:
        read.clear()
